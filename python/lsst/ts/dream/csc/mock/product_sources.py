# This file is part of ts_dream.
#
# Developed for the Vera C. Rubin Observatory Telescope and Site Systems.
# This product includes software developed by the LSST Project
# (https://www.lsst.org).
# See the COPYRIGHT file at the top-level directory of this distribution
# for details of code ownership.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

__all__ = [
    "DEFAULT_CADENCE",
    "FailureParameters",
    "ProductSource",
    "RandomProducts",
    "ReplayProducts",
    "make_product_source",
]

import abc
import copy
import dataclasses
import hashlib
import json
import math
import pathlib
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import numpy as np

from lsst.ts import salobj

from ..config_schema import CONFIG_SCHEMA
from . import random_sky, schedule
from .cloud_map import make_cloud_map

# How long simulated files stay available for download after they are
# announced.
CONTENT_LIFETIME = timedelta(hours=1)

# Seconds between cloud maps: one per block of frames, as DREAM does.
DEFAULT_CADENCE = schedule.CLOUD_BLOCK * schedule.FRAME_PERIOD

# Fills in the schema's defaults for simulation_mode_parameters, which the CSC
# does not do when it reads its configuration.
SIMULATION_VALIDATOR = salobj.DefaultingValidator(CONFIG_SCHEMA["properties"]["simulation_mode_parameters"])


class ProductSource(abc.ABC):
    """Data products for the mock DREAM to announce and serve.

    Each call to `poll` returns the products that became available since the
    previous call. The first call starts the clock and returns nothing, so
    products from before the simulation started are never announced.

    Attributes
    ----------
    start_time : `datetime.datetime` | `None`
        UTC time of the first poll, or `None` before it.
    """

    def __init__(self) -> None:
        self.start_time: datetime | None = None
        self.last_poll: datetime | None = None

    def poll(self, now: datetime) -> list[dict[str, Any]]:
        """Get the products that became available since the last poll.

        Parameters
        ----------
        now : `datetime.datetime`
            The current UTC time.

        Returns
        -------
        products : `list` [`dict`]
            The products, as DREAM describes them in its response to
            ``getNewDataProducts``.
        """
        last_poll, self.last_poll = self.last_poll, now
        if last_poll is None:
            self.start_time = now
            return []
        return self.due(last_poll, now)

    @abc.abstractmethod
    def due(self, begin: datetime, end: datetime) -> list[dict[str, Any]]:
        """Get the products that become available during an interval.

        Parameters
        ----------
        begin : `datetime.datetime`
            UTC start of the interval, exclusive.
        end : `datetime.datetime`
            UTC end of the interval, inclusive.

        Returns
        -------
        products : `list` [`dict`]
            The products, as DREAM describes them in its response to
            ``getNewDataProducts``.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def content(self, filename: str) -> bytes | None:
        """Get the contents of an announced file.

        Parameters
        ----------
        filename : `str`
            The ``filename`` of an announced product.

        Returns
        -------
        content : `bytes` | `None`
            The contents of the file, or `None` if there is no such file.
        """
        raise NotImplementedError


def describe(
    kind: str,
    product_type: str,
    seq: list[int],
    server: str,
    filename: str,
    start: datetime,
    end: datetime,
    content: bytes,
) -> dict[str, Any]:
    """Describe a product the way DREAM does in ``getNewDataProducts``."""
    return {
        "kind": kind,
        "type": product_type,
        "seq": list(seq),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "server": server,
        "size": len(content),
        "filename": filename,
        "sha256": hashlib.sha256(content).hexdigest(),
    }


@dataclass(frozen=True)
class FailureParameters:
    """How often, and how badly, simulated cloud maps go wrong.

    There are no defaults here: they are in the configuration schema, and
    `make_product_source` takes them from there.

    Attributes
    ----------
    camera_dropouts : `float`
        Average number of times a night that a cloud map is missing one
        camera.
    dropout_fraction : `float`
        Fraction of cloud maps never published.
    late_fraction : `float`
        Fraction of cloud maps published late.
    late_seconds : `float`
        How late those maps are, in seconds.
    stale_fraction : `float`
        Fraction of cloud maps whose timestamps are too old.
    stale_seconds : `float`
        How old those timestamps are, in seconds.
    nan_fraction : `float`
        Fraction of cloud maps that are all NaN.
    """

    camera_dropouts: float
    dropout_fraction: float
    late_fraction: float
    late_seconds: float
    stale_fraction: float
    stale_seconds: float
    nan_fraction: float


@dataclass(frozen=True)
class Failures:
    """What goes wrong with one cloud map."""

    dropped: bool
    late: bool
    stale: bool
    all_nan: bool


class RandomProducts(ProductSource):
    """Products on DREAM's real schedule, with a random sky.

    The schedule is that of `schedule.announcements`. A raw frame contains a
    JSON description of itself. A cloud map has DREAM's layout and shows a
    `random_sky.CloudField` that starts with the night's first map and
    evolves from one map to the next.

    About ``camera_dropouts`` times a night, a map is missing one of the
    cameras; see `camera_dropout_plan`.

    The map index of the field is the number of the map's first frame, so the
    maps depend only on the seed, the parameters and the cadence, not on when
    the source started.

    Parameters
    ----------
    seed : `int`
        Seed for the simulated sky.
    sky : `random_sky.SkyParameters`
        Parameters of the sky.
    failures : `FailureParameters`
        How often, and how badly, cloud maps go wrong.
    cadence : `float`
        Seconds between cloud maps. Maps are made at the end of a block of
        frames: the first of each night, then the first at or after each
        ``cadence`` from it. Defaults to `DEFAULT_CADENCE`, a map for every
        block.
    roof_open : `bool`
        Whether the dome opens at night. If not, there are no science frames
        or cloud maps. Defaults to `True`.
    """

    def __init__(
        self,
        seed: int,
        sky: random_sky.SkyParameters,
        failures: FailureParameters,
        cadence: float = DEFAULT_CADENCE,
        roof_open: bool = True,
    ) -> None:
        super().__init__()
        self.seed = seed
        self.sky = sky
        self.failures = failures
        self.cadence = cadence
        self.roof_open = roof_open
        self.lock = threading.Lock()
        # Contents of each announced file, and when it was announced.
        self.files: dict[str, tuple[datetime, bytes]] = {}
        # Science frames of each night, by day-obs.
        self.nights: dict[str, range | None] = {}
        # Cameras missing from each map of a night, by day-obs.
        self.dropout_plans: dict[str, dict[int, set[str]]] = {}
        # The field of the latest night, at its latest map.
        self.cloud_field: random_sky.CloudField | None = None

    def due(self, begin: datetime, end: datetime) -> list[dict[str, Any]]:
        late_seconds = self.failures.late_seconds if self.failures.late_fraction > 0 else 0
        announced = schedule.announcements(begin - timedelta(seconds=late_seconds), end, self.roof_open)

        products = []
        files: dict[str, tuple[datetime, bytes]] = {}
        for announcement in announced:
            if announcement.kind != "image" or not begin < announcement.time <= end:
                continue
            content = self.make_raw(announcement)
            files[announcement.filename] = (announcement.time, content)
            products.append(
                describe(
                    announcement.kind,
                    announcement.type,
                    announcement.seq,
                    announcement.server,
                    announcement.filename,
                    announcement.start,
                    announcement.end,
                    content,
                )
            )

        blocks = {a.seq[0]: a for a in announced if a.kind == "cloud"}
        for block, announcement in sorted(blocks.items()):
            if not self.is_published(block, announcement.end):
                continue
            failures = self.map_failures(block)
            time = announcement.time
            if failures.late:
                time += timedelta(seconds=self.failures.late_seconds)
            if failures.dropped or not begin < time <= end:
                continue
            start, block_end = announcement.start, announcement.end
            if failures.stale:
                start -= timedelta(seconds=self.failures.stale_seconds)
                block_end -= timedelta(seconds=self.failures.stale_seconds)
            contents = self.make_cloud_map(announcement, failures, time, start, block_end)
            for filename, content in zip(schedule.cloud_filenames(start, block_end), contents):
                files[filename] = (time, content)
                products.append(
                    describe("cloud", "sys", announcement.seq, "B", filename, start, block_end, content)
                )

        with self.lock:
            self.files.update(files)
            oldest = end - CONTENT_LIFETIME
            for filename in [name for name, (time, _) in self.files.items() if time < oldest]:
                del self.files[filename]
        return sorted(products, key=lambda p: (p["end"], p["filename"]))

    def content(self, filename: str) -> bytes | None:
        with self.lock:
            entry = self.files.get(filename)
        return None if entry is None else entry[1]

    def night_frames(self, time: datetime) -> range | None:
        """Find the science frames of the night in progress at a time."""
        night = schedule.day_obs(time)
        if night not in self.nights:
            self.nights[night] = schedule.night_science_frames(time, self.roof_open)
        return self.nights[night]

    def first_block(self, time: datetime) -> int | None:
        """Find the first cloud block of the night in progress at a time."""
        frames = self.night_frames(time)
        return None if frames is None else frames.start // schedule.CLOUD_BLOCK * schedule.CLOUD_BLOCK

    def camera_dropout_plan(self, time: datetime) -> dict[int, set[str]]:
        """Decide which maps of a night lose a camera.

        The number of dropouts in a night is drawn from a Poisson
        distribution with a mean of the ``camera_dropouts`` parameter. Each
        removes one camera, chosen at random, from one of the night's maps,
        chosen at random.

        Parameters
        ----------
        time : `datetime.datetime`
            A UTC time during the night.

        Returns
        -------
        plan : `dict` [`int`, `set` [`str`]]
            Cameras missing from each map that loses any, by the map's first
            frame.
        """
        night = schedule.day_obs(time)
        if night not in self.dropout_plans:
            plan: dict[int, set[str]] = {}
            frames = self.night_frames(time)
            first_block = self.first_block(time)
            if frames is not None and first_block is not None:
                maps = [
                    block
                    for block in range(first_block, frames.stop, schedule.CLOUD_BLOCK)
                    if self.map_number(block, first_block) is not None
                ]
                rng = np.random.default_rng([self.seed, first_block, 2])
                for _ in range(rng.poisson(self.failures.camera_dropouts)):
                    block = maps[rng.integers(len(maps))]
                    camera = schedule.CAMERAS[rng.integers(len(schedule.CAMERAS))]
                    plan.setdefault(block, set()).add(camera)
            self.dropout_plans[night] = plan
        return self.dropout_plans[night]

    def map_number(self, block: int, first_block: int) -> int | None:
        """Count the maps of a night up to a block.

        Returns
        -------
        number : `int` | `None`
            How many maps the night has had before ``block``, or `None` if
            there is no map for ``block``.
        """
        n = (block - first_block) // schedule.CLOUD_BLOCK
        block_seconds = schedule.CLOUD_BLOCK * schedule.FRAME_PERIOD
        # Cadence steps up to the end of block n, counted from the end of the
        # first block; the tolerance keeps a cadence of exactly one block
        # from losing blocks to rounding.
        steps = math.floor(n * block_seconds / self.cadence + 1e-9)
        previous_steps = math.floor((n - 1) * block_seconds / self.cadence + 1e-9)
        if n > 0 and steps == previous_steps:
            return None
        return steps

    def is_published(self, block: int, end: datetime) -> bool:
        """Decide whether a block of science frames, ending at ``end``, has
        a cloud map."""
        first_block = self.first_block(end)
        return first_block is not None and self.map_number(block, first_block) is not None

    def map_failures(self, block: int) -> Failures:
        """Decide what goes wrong with the cloud map for a block."""
        draws = np.random.default_rng([self.seed, block, 1]).random(4)
        return Failures(
            dropped=bool(draws[0] < self.failures.dropout_fraction),
            late=bool(draws[1] < self.failures.late_fraction),
            stale=bool(draws[2] < self.failures.stale_fraction),
            all_nan=bool(draws[3] < self.failures.nan_fraction),
        )

    def field_at(self, block: int, end: datetime) -> random_sky.CloudField:
        """Evolve the night's cloud field to the map for a block of frames
        ending at ``end``."""
        first_block = self.first_block(end)
        assert first_block is not None
        cloud_field = self.cloud_field
        if cloud_field is None or not first_block <= cloud_field.map_index <= block:
            cloud_field = random_sky.CloudField(self.seed, self.sky, first_block)
        block_seconds = schedule.CLOUD_BLOCK * schedule.FRAME_PERIOD
        for later in range(cloud_field.map_index + schedule.CLOUD_BLOCK, block + 1, schedule.CLOUD_BLOCK):
            if self.map_number(later, first_block) is not None:
                seconds = (later - cloud_field.map_index) / schedule.CLOUD_BLOCK * block_seconds
                cloud_field.step(later, seconds)
        self.cloud_field = cloud_field
        return cloud_field

    def make_raw(self, announcement: schedule.Announcement) -> bytes:
        """Make the contents of a raw frame: a description of the frame."""
        description = {
            "kind": announcement.kind,
            "type": announcement.type,
            "seq": announcement.seq,
            "start": announcement.start.isoformat(),
            "end": announcement.end.isoformat(),
            "server": announcement.server,
            "filename": announcement.filename,
        }
        return (json.dumps(description) + "\n").encode()

    def make_cloud_map(
        self,
        announcement: schedule.Announcement,
        failures: Failures,
        time: datetime,
        start: datetime,
        end: datetime,
    ) -> list[bytes]:
        """Make the contents of a cloud map's files.

        Parameters
        ----------
        announcement : `schedule.Announcement`
            When DREAM would announce the map, and for which frames.
        failures : `Failures`
            What goes wrong with the map.
        time : `datetime.datetime`
            UTC time the map is announced.
        start, end : `datetime.datetime`
            UTC start and end of the frames, as the map gives them.

        Returns
        -------
        contents : `list` [`bytes`]
            Contents of each file, in the order of `schedule.CLOUD_SUFFIXES`.
        """
        block = announcement.seq[0]
        true_middle = announcement.start + (announcement.end - announcement.start) / 2
        cloud_field = self.field_at(block, announcement.end)
        dropped_cameras = self.camera_dropout_plan(announcement.end).get(block, set())
        clouds, visible = random_sky.sky_map(cloud_field.extinction(), true_middle, dropped_cameras)
        if failures.all_nan:
            clouds = np.full_like(clouds, np.nan)
        middle = start + (end - start) / 2
        hdf5, fits_gz = make_cloud_map(block, middle, (time - middle).total_seconds(), clouds, visible)
        by_suffix = {".hdf5": hdf5, ".fits.gz": fits_gz}
        return [by_suffix[suffix] for suffix in schedule.CLOUD_SUFFIXES]


class ReplayProducts(ProductSource):
    """Cloud map files from a directory, published in turn.

    Files are grouped by name without suffix, so a map's .fits.gz and .hdf5
    files go out together, and the groups are published in sorted order,
    starting over after the last. A group is published every ``cadence``
    seconds from the first poll, at night only. Each file is announced as a
    cloud map from server B, as if DREAM had made it at that time.

    Parameters
    ----------
    directory : `str` | `pathlib.Path`
        Directory that holds the files. Hidden files and subdirectories are
        ignored.
    cadence : `float`
        Seconds between publications. Defaults to `DEFAULT_CADENCE`.

    Raises
    ------
    FileNotFoundError
        If ``directory`` does not exist.
    ValueError
        If ``directory`` has no files.
    """

    def __init__(self, directory: str | pathlib.Path, cadence: float = DEFAULT_CADENCE) -> None:
        super().__init__()
        self.directory = pathlib.Path(directory)
        self.cadence = cadence
        if not self.directory.is_dir():
            raise FileNotFoundError(f"Cloud map directory {self.directory} not found")
        groups: dict[str, list[pathlib.Path]] = {}
        for path in self.directory.iterdir():
            if path.is_file() and not path.name.startswith("."):
                groups.setdefault(self.stem(path.name), []).append(path)
        if not groups:
            raise ValueError(f"No cloud map files in {self.directory}")
        self.groups = [sorted(groups[stem]) for stem in sorted(groups)]
        # Number of groups published so far.
        self.published = 0
        # Path of each announced file, by its DREAM filename.
        self.paths: dict[str, pathlib.Path] = {}

    @staticmethod
    def stem(name: str) -> str:
        """Remove a cloud map suffix, or else the last suffix, from a name."""
        for suffix in schedule.CLOUD_SUFFIXES:
            if name.endswith(suffix):
                return name[: -len(suffix)]
        return pathlib.Path(name).stem

    def due(self, begin: datetime, end: datetime) -> list[dict[str, Any]]:
        assert self.start_time is not None
        first = math.floor((begin - self.start_time).total_seconds() / self.cadence) + 1
        last = math.floor((end - self.start_time).total_seconds() / self.cadence)
        products = []
        for step in range(first, last + 1):
            time = self.start_time + timedelta(seconds=step * self.cadence)
            if not schedule.is_night(time):
                continue
            group = self.groups[self.published % len(self.groups)]
            self.published += 1
            block_end = time - timedelta(seconds=schedule.CLOUD_DEADLINE)
            start = block_end - timedelta(seconds=schedule.CLOUD_BLOCK * schedule.FRAME_PERIOD)
            first_frame = schedule.frame_at(start)
            seq = list(range(first_frame, first_frame + schedule.CLOUD_SEQS))
            for path in group:
                filename = f"{schedule.CLOUD_DIR}/{schedule.day_obs(start)}/{path.name}"
                self.paths[filename] = path
                products.append(
                    describe("cloud", "sys", seq, "B", filename, start, block_end, path.read_bytes())
                )
        return products

    def content(self, filename: str) -> bytes | None:
        path = self.paths.get(filename)
        return None if path is None else path.read_bytes()


def make_product_source(config: SimpleNamespace) -> ProductSource | None:
    """Make the product source that a CSC configuration asks for.

    Parameters
    ----------
    config : `types.SimpleNamespace`
        CSC configuration. The CSC does not fill in schema defaults, so a
        missing ``simulated_data_products`` means off. The defaults of
        ``simulation_mode_parameters`` come from the schema.

    Returns
    -------
    source : `ProductSource` | `None`
        The source, or `None` if ``simulated_data_products`` is off.

    Raises
    ------
    ValueError
        If the mode or the preset is unknown, or replay mode finds no files.
    FileNotFoundError
        If replay mode's directory does not exist.
    jsonschema.ValidationError
        If ``simulation_mode_parameters`` does not match the schema.
    """
    mode = getattr(config, "simulated_data_products", "off")
    if mode in ("off", False):  # YAML reads an unquoted off as false.
        return None
    simulation_parameters = SIMULATION_VALIDATOR.validate(
        copy.deepcopy(getattr(config, "simulation_mode_parameters", None))
    )
    cadence = simulation_parameters.get("cadence", DEFAULT_CADENCE)
    if mode == "random":
        random_config = simulation_parameters["random"]
        return RandomProducts(
            seed=random_config["seed"],
            sky=random_sky.sky_parameters(random_config),
            failures=FailureParameters(
                **{field.name: random_config[field.name] for field in dataclasses.fields(FailureParameters)}
            ),
            cadence=cadence,
        )
    if mode == "replay":
        return ReplayProducts(config.cloudmaps_dir, cadence)
    raise ValueError(f"Unknown simulated_data_products {mode!r}")

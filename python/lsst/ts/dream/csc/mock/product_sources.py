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

__all__ = ["ProductSource", "AutoProducts", "FileProducts", "make_product_source"]

import abc
import hashlib
import json
import pathlib
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from . import schedule
from .cloud_map import make_cloud_map

# How long simulated files stay available for download after they are
# announced.
CONTENT_LIFETIME = timedelta(hours=1)


class ProductSource(abc.ABC):
    """Data products for the mock DREAM to announce and serve.

    Each call to `poll` returns the products that became available since the
    previous call. The first call starts the clock and returns nothing, so
    products from before the simulation started are never announced.
    """

    def __init__(self) -> None:
        self._last_poll: datetime | None = None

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
        last_poll, self._last_poll = self._last_poll, now
        if last_poll is None:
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


def _describe(
    kind: str,
    type_: str,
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
        "type": type_,
        "seq": list(seq),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "server": server,
        "size": len(content),
        "filename": filename,
        "sha256": hashlib.sha256(content).hexdigest(),
    }


class AutoProducts(ProductSource):
    """Products on DREAM's real schedule, with simulated contents.

    The schedule is that of `schedule.announcements`. A raw frame contains
    a JSON description of itself. A cloud map has DREAM's layout, with the
    same extinction everywhere.

    Parameters
    ----------
    seed : `int`
        Seed for the simulated sky. For now the extinction in every cloud
        map tile is ``seed`` magnitudes.
    roof_open : `bool`
        Whether the dome opens at night. If not, there are no science frames
        or cloud maps. Defaults to `True`.
    """

    def __init__(self, seed: int, roof_open: bool = True) -> None:
        super().__init__()
        self.seed = seed
        self.roof_open = roof_open
        self._lock = threading.Lock()
        # Contents of each announced file, and when it was announced.
        self._files: dict[str, tuple[datetime, bytes]] = {}

    def due(self, begin: datetime, end: datetime) -> list[dict[str, Any]]:
        products = []
        files: dict[str, tuple[datetime, bytes]] = {}
        cloud_maps: dict[int, dict[str, bytes]] = {}
        for announcement in schedule.announcements(begin, end, self.roof_open):
            if announcement.kind == "cloud":
                block = announcement.seq[0]
                if block not in cloud_maps:
                    cloud_maps[block] = self._make_cloud_map(announcement)
                suffix = next(s for s in cloud_maps[block] if announcement.filename.endswith(s))
                content = cloud_maps[block][suffix]
            else:
                content = self._make_raw(announcement)
            files[announcement.filename] = (announcement.time, content)
            products.append(
                _describe(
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

        with self._lock:
            self._files.update(files)
            oldest = end - CONTENT_LIFETIME
            for filename in [name for name, (time, _) in self._files.items() if time < oldest]:
                del self._files[filename]
        return products

    def content(self, filename: str) -> bytes | None:
        with self._lock:
            entry = self._files.get(filename)
        return None if entry is None else entry[1]

    def _make_raw(self, announcement: schedule.Announcement) -> bytes:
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

    def _make_cloud_map(self, announcement: schedule.Announcement) -> dict[str, bytes]:
        """Make the contents of a cloud map's files, by suffix."""
        middle = announcement.start + (announcement.end - announcement.start) / 2
        hdf5, fits_gz = make_cloud_map(
            lstmin=announcement.seq[0],
            middle=middle,
            delay=(announcement.time - middle).total_seconds(),
            value=float(self.seed),
        )
        return {".hdf5": hdf5, ".fits.gz": fits_gz}


def _parse_utc(value: datetime | str) -> datetime:
    """Read a time from configuration; a time without a zone is UTC."""
    time = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return time if time.tzinfo is not None else time.replace(tzinfo=timezone.utc)


class FileProducts(ProductSource):
    """Cloud map files from a directory, each announced at a given time.

    Each file is announced as a cloud map from server B, as if DREAM had
    finished it at the given time.

    Parameters
    ----------
    directory : `str` | `pathlib.Path`
        Directory that holds the files.
    entries : `list` [`list`]
        Pairs of time and filename, relative to ``directory``. The time is a
        `datetime.datetime` or an ISO 8601 string; a time without a zone is
        UTC.

    Raises
    ------
    FileNotFoundError
        If a file is not in ``directory``.
    """

    def __init__(self, directory: str | pathlib.Path, entries: list[list[Any]]) -> None:
        super().__init__()
        self.directory = pathlib.Path(directory)
        self.entries = sorted(((_parse_utc(time), name) for time, name in entries), key=lambda e: e[0])
        for _, name in self.entries:
            if not (self.directory / name).is_file():
                raise FileNotFoundError(f"Cloud map {name} not found in {self.directory}")
        # Path of each announced file, by its DREAM filename.
        self._paths: dict[str, pathlib.Path] = {}

    def due(self, begin: datetime, end: datetime) -> list[dict[str, Any]]:
        products = []
        for time, name in self.entries:
            if not begin < time <= end:
                continue
            path = self.directory / name
            block_end = time - timedelta(seconds=schedule.CLOUD_DEADLINE)
            start = block_end - timedelta(seconds=schedule.CLOUD_BLOCK * schedule.FRAME_PERIOD)
            first = schedule.frame_at(start)
            filename = f"{schedule.CLOUD_DIR}/{schedule.day_obs(start)}/{path.name}"
            self._paths[filename] = path
            seq = list(range(first, first + schedule.CLOUD_SEQS))
            products.append(
                _describe("cloud", "sys", seq, "B", filename, start, block_end, path.read_bytes())
            )
        return products

    def content(self, filename: str) -> bytes | None:
        path = self._paths.get(filename)
        return None if path is None else path.read_bytes()


def make_product_source(config: SimpleNamespace) -> ProductSource | None:
    """Make the product source that a CSC configuration asks for.

    Parameters
    ----------
    config : `types.SimpleNamespace`
        CSC configuration. The CSC does not fill in schema defaults, so a
        missing ``simulated_data_products`` means off, and a missing
        ``simulated_data_seed`` means 0.

    Returns
    -------
    source : `ProductSource` | `None`
        The source, or `None` if ``simulated_data_products`` is off.
    """
    mode = getattr(config, "simulated_data_products", "off")
    if mode in ("off", False):  # YAML reads an unquoted off as false.
        return None
    if mode == "auto":
        return AutoProducts(seed=getattr(config, "simulated_data_seed", 0))
    if mode == "files":
        return FileProducts(config.cloudmaps_dir, config.cloudmaps)
    raise ValueError(f"Unknown simulated_data_products {mode!r}")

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

import hashlib
import io
import json
import pathlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import h5py
import numpy as np
from astropy.time import Time

from lsst.ts.dream.csc.mock import (
    DEFAULT_CADENCE,
    FailureParameters,
    ProductSource,
    RandomProducts,
    ReplayProducts,
    make_product_source,
    random_sky,
    schedule,
)
from lsst.ts.dream.csc.model import DataProduct


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def check_product(test: unittest.TestCase, source: ProductSource, product: dict[str, Any]) -> bytes:
    """Check that a product is served, and that its size and hash
    match what is served."""
    content = source.content(product["filename"])
    test.assertIsNotNone(content, product["filename"])
    test.assertEqual(product["size"], len(content))
    test.assertEqual(product["sha256"], hashlib.sha256(content).hexdigest())
    DataProduct.from_dict(dict(product))
    return content


def poll_between(source: ProductSource, begin: str, end: str, step: float = 10) -> list[dict[str, Any]]:
    """Poll a source every ``step`` seconds from ``begin`` to ``end``."""
    t, stop = utc(begin), utc(end)
    source.poll(t)
    products = []
    while t < stop:
        t = min(t + timedelta(seconds=step), stop)
        products += source.poll(t)
    return products


def random_products(cadence: float | None = None, **settings: Any) -> RandomProducts:
    """Make the source that a CSC configured with these ``random`` settings
    makes, with the schema's defaults for the rest."""
    simulation_mode_parameters: dict[str, Any] = dict(random=settings)
    if cadence is not None:
        simulation_mode_parameters["cadence"] = cadence
    source = make_product_source(
        SimpleNamespace(
            simulated_data_products="random",
            simulation_mode_parameters=simulation_mode_parameters,
        )
    )
    assert isinstance(source, RandomProducts)
    return source


def map_middle(cloud_map: h5py.File) -> datetime:
    """The middle of a cloud map's frames, from its Julian date."""
    return Time(cloud_map.attrs["jd"], format="jd", scale="utc").to_datetime(timezone=timezone.utc)


def cloud_maps(source: ProductSource, products: list[dict[str, Any]]) -> list[h5py.File]:
    """Open the HDF5 file of each cloud map."""
    return [
        h5py.File(io.BytesIO(source.content(p["filename"])), "r")
        for p in products
        if p["filename"].endswith(".hdf5")
    ]


class RandomProductsTestCase(unittest.TestCase):
    def test_first_poll_is_empty(self) -> None:
        self.assertEqual(random_products(seed=3).poll(utc("2026-12-15T00:40:00")), [])

    def test_night_products(self) -> None:
        source = random_products(seed=3)
        products = poll_between(source, "2026-12-15T00:32:00", "2026-12-15T00:32:30", step=30)
        kinds = {(p["kind"], p["type"]) for p in products}
        self.assertEqual(kinds, {("image", "science"), ("cloud", "sys")})
        for product in products:
            content = check_product(self, source, product)
            if product["kind"] == "image":
                self.assertLess(len(content), 1024)
                self.assertEqual(json.loads(content)["filename"], product["filename"])
        (cloud_map,) = cloud_maps(source, products)
        visible = cloud_map["mask_visible"][()]
        clouds = cloud_map["clouds"][()]
        middle = map_middle(cloud_map)
        np.testing.assert_array_equal(visible, random_sky.visible_tiles(middle))
        self.assertTrue(np.isnan(clouds[~visible]).all())
        self.assertGreaterEqual(np.nanmin(clouds[visible]), 0)
        self.assertEqual(cloud_map.attrs["LSTMIN"], 68987760)

    def test_polls_do_not_repeat(self) -> None:
        source = random_products(seed=3)
        seen = [p["filename"] for p in poll_between(source, "2026-12-15T00:32:00", "2026-12-15T00:34:00")]
        self.assertTrue(seen)
        self.assertEqual(len(seen), len(set(seen)))

    def test_same_seed_same_products(self) -> None:
        results = []
        for seed in (7, 7, 8):
            source = random_products(seed=seed)
            products = poll_between(source, "2026-12-15T00:32:00", "2026-12-15T00:33:00", step=60)
            results.append((products, [source.content(p["filename"]) for p in products]))
        self.assertEqual(results[0], results[1])
        self.assertNotEqual(results[0], results[2])

    def test_restart_gives_same_map(self) -> None:
        # A map comes out the same whether the source ran all night or
        # started just before it.
        running = random_products(seed=7)
        poll_between(running, "2026-12-15T00:32:00", "2026-12-15T00:40:00", step=60)
        restarted = random_products(seed=7)
        restarted.poll(utc("2026-12-15T00:40:00"))
        running_products = running.poll(utc("2026-12-15T00:41:00"))
        restarted_products = restarted.poll(utc("2026-12-15T00:41:00"))
        self.assertEqual(running_products, restarted_products)
        self.assertTrue([p for p in running_products if p["kind"] == "cloud"])

    def test_maps_evolve(self) -> None:
        source = random_products(seed=7, preset="overcast")
        products = poll_between(source, "2026-12-15T00:32:00", "2026-12-15T00:34:00", step=120)
        first, second = [f["clouds"][()] for f in cloud_maps(source, products)][:2]
        both = np.isfinite(first) & np.isfinite(second)
        self.assertGreater((first[both] > 0).mean(), 0.5)
        self.assertFalse(np.array_equal(first[both], second[both]))
        self.assertGreater(np.corrcoef(first[both], second[both])[0, 1], 0.9)

    def test_default_cadence_is_every_block(self) -> None:
        source = random_products(seed=3)
        products = poll_between(source, "2026-12-15T00:32:00", "2026-12-15T00:42:00", step=60)
        blocks = sorted({p["seq"][0] for p in products if p["kind"] == "cloud"})
        self.assertEqual(blocks, list(range(blocks[0], blocks[-1] + 1, schedule.CLOUD_BLOCK)))
        self.assertGreater(len(blocks), 15)

    def test_cadence(self) -> None:
        source = random_products(seed=3, cadence=300)
        products = poll_between(source, "2026-12-15T00:32:00", "2026-12-15T01:02:00", step=60)
        clouds = [p for p in products if p["kind"] == "cloud" and p["filename"].endswith(".hdf5")]
        self.assertEqual(clouds[0]["seq"][0], 68987760)
        # Each map is at the first block end at or after a multiple of the
        # cadence from the first map.
        ends = [datetime.fromisoformat(p["end"]) for p in clouds]
        since_first = [(end - ends[0]).total_seconds() for end in ends]
        self.assertEqual(len(clouds), 6)
        for k, seconds in enumerate(since_first):
            self.assertGreaterEqual(seconds, 300 * k - 0.1)
            self.assertLess(seconds, 300 * k + DEFAULT_CADENCE - 0.1)

    def failure_products(self, **failures: float) -> list[dict[str, Any]]:
        source = random_products(seed=3, **failures)
        self.source = source
        return poll_between(source, "2026-12-15T00:32:00", "2026-12-15T00:42:00", step=60)

    def test_dropout(self) -> None:
        products = self.failure_products(dropout_fraction=1)
        self.assertEqual([p for p in products if p["kind"] == "cloud"], [])
        self.assertTrue([p for p in products if p["kind"] == "image"])
        some = self.failure_products(dropout_fraction=0.5)
        count = len([p for p in some if p["kind"] == "cloud"]) // 2
        self.assertTrue(3 < count < 15, count)

    def test_late(self) -> None:
        source = random_products(seed=3, late_fraction=1, late_seconds=60)
        source.poll(utc("2026-12-15T00:32:00"))
        self.assertEqual([p for p in source.poll(utc("2026-12-15T00:33:20")) if p["kind"] == "cloud"], [])
        late = [p for p in source.poll(utc("2026-12-15T00:33:22")) if p["kind"] == "cloud"]
        self.assertEqual({p["seq"][0] for p in late}, {68987760})
        (cloud_map,) = cloud_maps(source, late)
        self.assertAlmostEqual(cloud_map.attrs["DELAY"], 56 + 60, delta=1)

    def test_stale(self) -> None:
        products = self.failure_products(stale_fraction=1, stale_seconds=600)
        names = {p["filename"] for p in products if p["kind"] == "cloud"}
        # Without the failure, the first map is named 00:31:25, from frames
        # that started at 00:31:09.
        self.assertIn("/data/products/20261214/DREAM_clouds_2026-12-15T00:21:25_sys.hdf5", names)
        first = min((p for p in products if p["kind"] == "cloud"), key=lambda p: p["start"])
        self.assertEqual(datetime.fromisoformat(first["start"]).strftime("%H:%M:%S"), "00:21:09")
        (cloud_map, *_) = cloud_maps(self.source, products)
        middle = map_middle(cloud_map)
        self.assertEqual(middle.strftime("%H:%M:%S"), "00:21:25")

    def test_all_nan(self) -> None:
        products = self.failure_products(nan_fraction=1)
        maps = cloud_maps(self.source, products)
        self.assertTrue(maps)
        for cloud_map in maps:
            self.assertTrue(np.isnan(cloud_map["clouds"][()]).all())

    def test_camera_dropouts_per_night(self) -> None:
        night = utc("2026-12-15T04:00:00")
        frames = schedule.night_science_frames(night)
        assert frames is not None
        counts = []
        for seed in range(200):
            plan = random_products(seed=seed).camera_dropout_plan(night)
            counts.append(sum(len(cameras) for cameras in plan.values()))
            for block, cameras in plan.items():
                self.assertIn(block, frames)
                self.assertEqual(block % schedule.CLOUD_BLOCK, 0)
                self.assertLessEqual(cameras, set(schedule.CAMERAS))
        self.assertAlmostEqual(np.mean(counts), 2, delta=0.3)
        self.assertGreater(len(set(counts)), 3)

    def test_camera_dropout_plan_is_reproducible(self) -> None:
        night = utc("2026-12-15T04:00:00")
        self.assertEqual(
            random_products(seed=11).camera_dropout_plan(night),
            random_products(seed=11).camera_dropout_plan(night),
        )
        self.assertEqual(random_products(seed=11, camera_dropouts=0).camera_dropout_plan(night), {})

    def test_camera_dropout_in_map(self) -> None:
        # With so many dropouts, every map loses some camera.
        source = random_products(seed=3, camera_dropouts=20000)
        products = poll_between(source, "2026-12-15T00:32:00", "2026-12-15T00:33:00", step=60)
        (cloud_map, *_) = cloud_maps(source, products)
        clouds, visible = cloud_map["clouds"][()], cloud_map["mask_visible"][()]
        self.assertGreater((visible & np.isnan(clouds)).sum(), 200)
        self.assertTrue((cloud_map["nobs"][()][visible & np.isnan(clouds)] == 0).all())

        source = random_products(seed=3, camera_dropouts=0)
        products = poll_between(source, "2026-12-15T00:32:00", "2026-12-15T00:33:00", step=60)
        (cloud_map, *_) = cloud_maps(source, products)
        self.assertFalse(np.isnan(cloud_map["clouds"][()][cloud_map["mask_visible"][()]]).any())

    def test_unknown_file(self) -> None:
        self.assertIsNone(random_products(seed=3).content("/tmpdata/raw/nothing.fits"))


class ReplayProductsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tempdir.name)
        for name in ("b.hdf5", "a.fits.gz", "c.hdf5", "a.hdf5", "b.fits.gz", ".hidden"):
            (self.dir / name).write_bytes(name.encode() * 10)
        (self.dir / "subdir").mkdir()

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def names(self, products: list[dict[str, Any]]) -> list[str]:
        return [p["filename"].rsplit("/", 1)[1] for p in products]

    def test_sorted_pairs_looping(self) -> None:
        source = ReplayProducts(self.dir, cadence=60)
        source.poll(utc("2026-12-15T04:00:00"))
        self.assertEqual(source.poll(utc("2026-12-15T04:00:59")), [])
        expected = [["a.fits.gz", "a.hdf5"], ["b.fits.gz", "b.hdf5"], ["c.hdf5"], ["a.fits.gz", "a.hdf5"]]
        for minute, names in enumerate(expected, start=1):
            products = source.poll(utc(f"2026-12-15T04:0{minute}:00"))
            self.assertEqual(self.names(products), names)
            for product in products:
                self.assertEqual((product["kind"], product["type"], product["server"]), ("cloud", "sys", "B"))
                self.assertEqual(
                    check_product(self, source, product),
                    (self.dir / product["filename"].rsplit("/", 1)[1]).read_bytes(),
                )

    def test_polling_in_pieces(self) -> None:
        whole = ReplayProducts(self.dir, cadence=60)
        whole.poll(utc("2026-12-15T04:00:00"))
        pieces = ReplayProducts(self.dir, cadence=60)
        self.assertEqual(
            whole.poll(utc("2026-12-15T04:10:00")),
            poll_between(pieces, "2026-12-15T04:00:00", "2026-12-15T04:10:00", step=7),
        )

    def test_metadata(self) -> None:
        source = ReplayProducts(self.dir, cadence=60)
        source.poll(utc("2026-12-15T04:00:00"))
        product = source.poll(utc("2026-12-15T04:01:00"))[0]
        end = datetime.fromisoformat(product["end"])
        self.assertEqual(end, utc("2026-12-15T04:01:00") - timedelta(seconds=schedule.CLOUD_DEADLINE))
        self.assertEqual(product["filename"], "/data/products/20261214/a.fits.gz")
        self.assertEqual(len(product["seq"]), schedule.CLOUD_SEQS)

    def test_night_only(self) -> None:
        source = ReplayProducts(self.dir, cadence=60)
        self.assertEqual(poll_between(source, "2026-12-15T16:00:00", "2026-12-15T16:10:00"), [])
        # Publication starts with the first file when night falls.
        products = poll_between(source, "2026-12-15T16:10:00", "2026-12-16T01:00:00", step=600)
        self.assertEqual(self.names(products)[:2], ["a.fits.gz", "a.hdf5"])
        first = utc(products[0]["end"]) + timedelta(seconds=schedule.CLOUD_DEADLINE)
        self.assertTrue(schedule.is_night(first))
        self.assertFalse(schedule.is_night(first - timedelta(seconds=60)))

    def test_no_files(self) -> None:
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaises(ValueError):
                ReplayProducts(empty, cadence=60)

    def test_missing_directory(self) -> None:
        with self.assertRaises(FileNotFoundError):
            ReplayProducts(self.dir / "missing", cadence=60)


class MakeProductSourceTestCase(unittest.TestCase):
    def config(self, **kwargs: Any) -> SimpleNamespace:
        values: dict[str, Any] = dict(simulated_data_products="off")
        values.update(kwargs)
        return SimpleNamespace(**values)

    def test_off(self) -> None:
        self.assertIsNone(make_product_source(self.config()))
        self.assertIsNone(make_product_source(SimpleNamespace()))
        # YAML reads an unquoted off as false.
        self.assertIsNone(make_product_source(self.config(simulated_data_products=False)))

    def test_random(self) -> None:
        source = make_product_source(
            self.config(
                simulated_data_products="random",
                simulation_mode_parameters=dict(cadence=60, random=dict(seed=5, preset="overcast")),
            )
        )
        assert isinstance(source, RandomProducts)
        self.assertEqual((source.seed, source.cadence), (5, 60))
        self.assertEqual(source.sky, random_sky.PRESETS["overcast"])

    def test_random_defaults(self) -> None:
        source = make_product_source(self.config(simulated_data_products="random"))
        assert isinstance(source, RandomProducts)
        self.assertEqual((source.seed, source.cadence), (0, DEFAULT_CADENCE))
        self.assertEqual(source.sky, random_sky.SkyParameters())
        self.assertEqual(
            source.failures,
            FailureParameters(
                camera_dropouts=2,
                dropout_fraction=0,
                late_fraction=0,
                late_seconds=0,
                stale_fraction=0,
                stale_seconds=0,
                nan_fraction=0,
            ),
        )

    def test_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            (pathlib.Path(tempdir) / "a.hdf5").write_bytes(b"a")
            source = make_product_source(
                self.config(
                    simulated_data_products="replay",
                    cloudmaps_dir=tempdir,
                    simulation_mode_parameters=dict(cadence=60),
                )
            )
        assert isinstance(source, ReplayProducts)
        self.assertEqual(source.cadence, 60)

    def test_unknown_mode(self) -> None:
        with self.assertRaises(ValueError):
            make_product_source(self.config(simulated_data_products="auto"))

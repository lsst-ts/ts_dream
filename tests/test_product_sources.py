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

from lsst.ts.dream.csc.mock import AutoProducts, FileProducts, ProductSource, make_product_source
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


class AutoProductsTestCase(unittest.TestCase):
    def test_first_poll_is_empty(self) -> None:
        source = AutoProducts(seed=3)
        self.assertEqual(source.poll(utc("2026-12-15T00:40:00")), [])

    def test_night_products(self) -> None:
        source = AutoProducts(seed=3)
        source.poll(utc("2026-12-15T00:32:00"))
        products = source.poll(utc("2026-12-15T00:32:30"))
        kinds = {(p["kind"], p["type"]) for p in products}
        self.assertEqual(kinds, {("image", "science"), ("cloud", "sys")})
        for product in products:
            content = check_product(self, source, product)
            if product["kind"] == "image":
                self.assertLess(len(content), 1024)
                self.assertEqual(json.loads(content)["filename"], product["filename"])
            elif product["filename"].endswith(".hdf5"):
                with h5py.File(io.BytesIO(content), "r") as f:
                    self.assertEqual(f["clouds"][0], 3)

    def test_polls_do_not_repeat(self) -> None:
        source = AutoProducts(seed=3)
        t = utc("2026-12-15T00:32:00")
        source.poll(t)
        seen: list[str] = []
        for _ in range(12):
            t += timedelta(seconds=10)
            seen += [p["filename"] for p in source.poll(t)]
        self.assertTrue(seen)
        self.assertEqual(len(seen), len(set(seen)))

    def test_same_seed_same_products(self) -> None:
        results = []
        for _ in range(2):
            source = AutoProducts(seed=7)
            source.poll(utc("2026-12-15T00:32:00"))
            products = source.poll(utc("2026-12-15T00:32:30"))
            results.append((products, [source.content(p["filename"]) for p in products]))
        self.assertEqual(results[0], results[1])

    def test_unknown_file(self) -> None:
        self.assertIsNone(AutoProducts(seed=3).content("/tmpdata/raw/nothing.fits"))


class FileProductsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tempdir.name)
        for name in ("map1.hdf5", "map1.fits.gz", "map2.hdf5"):
            (self.dir / name).write_bytes(name.encode() * 10)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def make_source(self) -> FileProducts:
        return FileProducts(
            self.dir,
            [
                [datetime(2026, 12, 15, 20, 30), "map1.hdf5"],
                ["2026-12-15T20:30:00", "map1.fits.gz"],
                [utc("2026-12-15T20:32:00"), "map2.hdf5"],
            ],
        )

    def test_products_due_on_time(self) -> None:
        source = self.make_source()
        source.poll(utc("2026-12-15T20:29:00"))
        self.assertEqual(source.poll(utc("2026-12-15T20:29:59")), [])
        products = source.poll(utc("2026-12-15T20:30:00"))
        self.assertEqual(
            sorted(p["filename"].rsplit("/", 1)[1] for p in products), ["map1.fits.gz", "map1.hdf5"]
        )
        for product in products:
            self.assertEqual((product["kind"], product["type"], product["server"]), ("cloud", "sys", "B"))
            self.assertEqual(
                check_product(self, source, product),
                (self.dir / product["filename"].rsplit("/", 1)[1]).read_bytes(),
            )
        (product,) = source.poll(utc("2026-12-15T20:35:00"))
        self.assertTrue(product["filename"].endswith("/map2.hdf5"))

    def test_past_entries_are_skipped(self) -> None:
        source = self.make_source()
        source.poll(utc("2026-12-15T20:31:00"))
        products = source.poll(utc("2026-12-15T20:40:00"))
        self.assertEqual([p["filename"].rsplit("/", 1)[1] for p in products], ["map2.hdf5"])

    def test_missing_file(self) -> None:
        with self.assertRaises(FileNotFoundError):
            FileProducts(self.dir, [["2026-12-15T20:30:00", "missing.hdf5"]])


class MakeProductSourceTestCase(unittest.TestCase):
    def config(self, **kwargs: Any) -> SimpleNamespace:
        values = dict(simulated_data_products="off", simulated_data_seed=0, cloudmaps_dir="", cloudmaps=[])
        values.update(kwargs)
        return SimpleNamespace(**values)

    def test_off(self) -> None:
        self.assertIsNone(make_product_source(self.config()))
        self.assertIsNone(make_product_source(SimpleNamespace()))
        # YAML reads an unquoted off as false.
        self.assertIsNone(make_product_source(self.config(simulated_data_products=False)))

    def test_auto(self) -> None:
        self.assertIsInstance(make_product_source(self.config(simulated_data_products="auto")), AutoProducts)

    def test_files(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            (pathlib.Path(tempdir) / "a.hdf5").write_bytes(b"a")
            source = make_product_source(
                self.config(
                    simulated_data_products="files",
                    cloudmaps_dir=tempdir,
                    cloudmaps=[["2026-12-15T20:30:00", "a.hdf5"]],
                )
            )
        self.assertIsInstance(source, FileProducts)

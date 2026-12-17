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

import gzip
import io
import unittest
from datetime import datetime, timezone

import h5py
import numpy as np
from astropy.io import fits
from astropy.time import Time

from lsst.ts.dream.csc.mock import make_cloud_map

# Layout of DREAM_clouds_2026-12-15T00:31:57_sys.hdf5 and .fits.gz, as
# downloaded from dream-b on 2026-12-16.
HDF5_DATASETS = {
    "clouds": "float32",
    "clouds_cleaned": "float32",
    "flags": "int16",
    "mask_visible": "bool",
    "nobs": "int32",
    "nobs_cleaned": "int32",
    "sigma": "float32",
    "sigma_cleaned": "float32",
}
HDF5_ATTRS = {
    "CALTYPE",
    "CLOUDSMAX",
    "CLOUDSMIN",
    "COMBINE",
    "DELAY",
    "GRID",
    "LEVEL",
    "LSTLEN",
    "LSTMAX",
    "LSTMIN",
    "NEPOCHS",
    "NFILES",
    "NOBSMAX",
    "NPIX",
    "NSIDE",
    "NSIGMA",
    "SIGMAMAX",
    "SIGMAMIN",
    "jd",
}
FITS_COLUMNS = [
    ("nobs", "J"),
    ("clouds", "E"),
    ("sigma", "E"),
    ("mask_visible", "L"),
    ("flags", "I"),
    ("nobs_cleaned", "J"),
    ("clouds_cleaned", "E"),
    ("sigma_cleaned", "E"),
]
FITS_KEYWORDS = {
    "JD",
    "INCL_N",
    "INCL_E",
    "INCL_S",
    "INCL_W",
    "INCL_C",
    "NEPOCHS",
    "NFILES",
    "COMBINE",
    "NOBSMAX",
    "CLOUDMIN",
    "CLOUDMAX",
    "SIGMAMIN",
    "SIGMAMAX",
    "CALTYPE",
    "DELAY",
    "NSIGMA",
    "LEVEL",
    "NSIDE",
    "NPIX",
    "SCHEME",
    "LSTMIN",
    "LSTMAX",
    "LSTLEN",
}
NPIX = 12288

MIDDLE = datetime(2026, 12, 15, 0, 31, 57, 107000, tzinfo=timezone.utc)


def example_map() -> tuple[np.ndarray, np.ndarray]:
    """Extinction from 0 to 1 mag in the first half of the tiles, which
    are visible, and NaN in the rest."""
    visible = np.arange(NPIX) < NPIX // 2
    clouds = np.full(NPIX, np.nan, dtype=np.float32)
    clouds[visible] = np.linspace(0, 1, visible.sum())
    return clouds, visible


class CloudMapTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.clouds, self.visible = example_map()
        self.hdf5, self.fits_gz = make_cloud_map(68987765, MIDDLE, 56.1, self.clouds, self.visible)

    def test_hdf5_layout(self) -> None:
        with h5py.File(io.BytesIO(self.hdf5), "r") as f:
            self.assertEqual({name: str(ds.dtype) for name, ds in f.items()}, HDF5_DATASETS)
            for ds in f.values():
                self.assertEqual(ds.shape, (NPIX,))
                self.assertEqual(ds.compression, "gzip")
            self.assertEqual(set(f.attrs), HDF5_ATTRS)
            self.assertEqual(f.attrs["GRID"], "healpix")
            self.assertEqual(f.attrs["CALTYPE"], "sys")
            self.assertEqual((f.attrs["NSIDE"], f.attrs["NPIX"]), (32, NPIX))
            self.assertEqual(
                (f.attrs["LSTMIN"], f.attrs["LSTMAX"], f.attrs["LSTLEN"]), (68987765, 68987769, 5)
            )
            self.assertAlmostEqual(f.attrs["jd"], Time(MIDDLE).jd, places=7)

    def test_hdf5_contents(self) -> None:
        with h5py.File(io.BytesIO(self.hdf5), "r") as f:
            np.testing.assert_array_equal(f["clouds"][()], self.clouds)
            np.testing.assert_array_equal(f["clouds_cleaned"][()], self.clouds)
            np.testing.assert_array_equal(f["mask_visible"][()], self.visible)
            np.testing.assert_array_equal(f["nobs"][()], np.where(self.visible, 100, 0))
            np.testing.assert_array_equal(f["sigma"][()], np.where(self.visible, 0, np.nan))
            self.assertEqual((f.attrs["CLOUDSMIN"], f.attrs["CLOUDSMAX"]), (0, 1))
            self.assertEqual(f.attrs["NOBSMAX"], 100)

    def test_fits_layout(self) -> None:
        self.assertEqual(self.fits_gz[:2], b"\x1f\x8b")
        with fits.open(io.BytesIO(gzip.decompress(self.fits_gz))) as hdus:
            self.assertEqual(len(hdus), 2)
            table = hdus[1]
            self.assertEqual([(c.name, c.format) for c in table.columns], FITS_COLUMNS)
            self.assertEqual(len(table.data), NPIX)
            self.assertTrue(FITS_KEYWORDS <= set(table.header))
            self.assertEqual(table.header["SCHEME"], "NEST")
            self.assertEqual(table.header["INCL_N"], "68987765,68987766,68987767,68987768,68987769")
            self.assertEqual((table.header["CLOUDMIN"], table.header["CLOUDMAX"]), (0, 1))
            np.testing.assert_array_equal(table.data["clouds"], self.clouds)
            np.testing.assert_array_equal(table.data["mask_visible"], self.visible)

    def test_all_nan(self) -> None:
        clouds = np.full(NPIX, np.nan, dtype=np.float32)
        hdf5, fits_gz = make_cloud_map(68987765, MIDDLE, 56.1, clouds, self.visible)
        with h5py.File(io.BytesIO(hdf5), "r") as f:
            self.assertTrue(np.isnan(f["clouds"][()]).all())
            np.testing.assert_array_equal(f["mask_visible"][()], self.visible)
            self.assertEqual(f.attrs["NOBSMAX"], 0)
            self.assertTrue(np.isnan(f.attrs["CLOUDSMIN"]))
        with fits.open(io.BytesIO(gzip.decompress(fits_gz))) as hdus:
            self.assertTrue(np.isnan(hdus[1].data["clouds"]).all())
            # FITS headers cannot hold NaN, so the value is undefined.
            self.assertIsNone(hdus[1].header["CLOUDMIN"])

    def test_reproducible(self) -> None:
        self.assertEqual(
            (self.hdf5, self.fits_gz),
            make_cloud_map(68987765, MIDDLE, 56.1, *example_map()),
        )

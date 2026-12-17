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

__all__ = ["make_cloud_map"]

import gzip
import io
import warnings
from datetime import datetime

import h5py
import numpy as np
from astropy.io import fits
from astropy.time import Time

from .schedule import CAMERAS, CLOUD_BLOCK

LEVEL = 5
NSIDE = 2**LEVEL
NPIX = 12 * NSIDE**2
NFILES = 20
NSIGMA = 2
NOBS = 100  # stars per HEALPix tile


def make_cloud_map(lstmin: int, middle: datetime, delay: float, value: float) -> tuple[bytes, bytes]:
    """Make a cloud map with the same layout as DREAM's.

    The layout is that of the files DREAM published on 2026-12-15: a
    HEALPix map of the extinction in every tile, as an HDF5 file and as a
    gzipped FITS binary table. The extinction is ``value`` everywhere, with
    no uncertainty, and every tile is visible.

    Parameters
    ----------
    lstmin : `int`
        First frame of the block of `CLOUD_BLOCK` frames the map combines.
    middle : `datetime.datetime`
        UTC mid-exposure time of the block.
    delay : `float`
        Seconds from ``middle`` until the map was made.
    value : `float`
        Extinction in every tile, in magnitudes.

    Returns
    -------
    hdf5 : `bytes`
        Contents of the .hdf5 file.
    fits_gz : `bytes`
        Contents of the .fits.gz file.
    """
    jd = float(Time(middle).jd)
    lstmax = lstmin + CLOUD_BLOCK - 1
    columns = {
        "nobs": np.full(NPIX, NOBS, dtype=np.int32),
        "clouds": np.full(NPIX, value, dtype=np.float32),
        "sigma": np.zeros(NPIX, dtype=np.float32),
        "mask_visible": np.ones(NPIX, dtype=bool),
        "flags": np.zeros(NPIX, dtype=np.int16),
        "nobs_cleaned": np.full(NPIX, NOBS, dtype=np.int32),
        "clouds_cleaned": np.full(NPIX, value, dtype=np.float32),
        "sigma_cleaned": np.zeros(NPIX, dtype=np.float32),
    }
    summary = {
        "NEPOCHS": CLOUD_BLOCK,
        "NFILES": NFILES,
        "COMBINE": "weighted",
        "NOBSMAX": np.int32(NOBS),
        "SIGMAMIN": np.float32(0),
        "SIGMAMAX": np.float32(0),
        "CALTYPE": "sys",
        "DELAY": float(delay),
        "NSIGMA": NSIGMA,
        "LEVEL": LEVEL,
        "NSIDE": NSIDE,
        "NPIX": NPIX,
        "LSTMIN": lstmin,
        "LSTMAX": lstmax,
        "LSTLEN": CLOUD_BLOCK,
    }
    return _make_hdf5(columns, summary, jd, value), _make_fits_gz(columns, summary, jd, value, middle, delay)


def _make_hdf5(columns: dict[str, np.ndarray], summary: dict, jd: float, value: float) -> bytes:
    buffer = io.BytesIO()
    with h5py.File(buffer, "w", track_order=False) as f:
        for name in sorted(columns):
            f.create_dataset(name, data=columns[name], compression="gzip", track_times=False)
        f.attrs["GRID"] = "healpix"
        f.attrs["jd"] = jd
        f.attrs["CLOUDSMIN"] = np.float32(value)
        f.attrs["CLOUDSMAX"] = np.float32(value)
        for key, val in summary.items():
            f.attrs[key] = val
    return buffer.getvalue()


def _make_fits_gz(
    columns: dict[str, np.ndarray], summary: dict, jd: float, value: float, middle: datetime, delay: float
) -> bytes:
    units = {"clouds": "mag", "sigma": "mag", "clouds_cleaned": "mag", "sigma_cleaned": "mag"}
    formats = {
        np.dtype(np.int32): "J",
        np.dtype(np.float32): "E",
        np.dtype(bool): "L",
        np.dtype(np.int16): "I",
    }
    table = fits.BinTableHDU.from_columns(
        [
            fits.Column(name=name, format=formats[data.dtype], unit=units.get(name), array=data)
            for name, data in columns.items()
        ]
    )
    header = table.header
    header["JD"] = (jd, "[d] effective mid-exposure Julian Date")
    seqs = ",".join(str(seq) for seq in range(summary["LSTMIN"], summary["LSTMAX"] + 1))
    for camera in CAMERAS:
        header[f"INCL_{camera}"] = (seqs, f"SEQ used from {camera} camera")
    header["NEPOCHS"] = (summary["NEPOCHS"], "number of LSTSEQ epochs combined")
    header["NFILES"] = (summary["NFILES"], "total number of cloud files combined")
    header["COMBINE"] = (summary["COMBINE"], "combination method applied")
    header["NOBSMAX"] = (int(summary["NOBSMAX"]), "maximum nobs value")
    header["CLOUDMIN"] = (value, "[mag] minimum value")
    header["CLOUDMAX"] = (value, "[mag] maximum value")
    header["SIGMAMIN"] = (0.0, "[mag] minimum value of sigma")
    header["SIGMAMAX"] = (0.0, "[mag] maximum value of sigma")
    header["CALTYPE"] = (summary["CALTYPE"], "type of calibration: zps or sys")
    header["DELAY"] = (summary["DELAY"], "[sec] cloudmap creation time since mid-exposure")
    header["NSIGMA"] = (summary["NSIGMA"], "sigma factor used for flags and cleaning")
    header["LEVEL"] = (summary["LEVEL"], "HEALPix level")
    header["NSIDE"] = (summary["NSIDE"], "HEALPix nside = 2**level")
    header["NPIX"] = (summary["NPIX"], "number of HEALPix tiles")
    header["SCHEME"] = ("NEST", "HEALPix scheme")
    header["LSTMIN"] = summary["LSTMIN"]
    header["LSTMAX"] = summary["LSTMAX"]
    header["LSTLEN"] = summary["LSTLEN"]

    buffer = io.BytesIO()
    with warnings.catch_warnings():
        # The INCL_ comments are too long for a card; DREAM's own files have
        # them truncated the same way.
        warnings.simplefilter("ignore", fits.verify.VerifyWarning)
        fits.HDUList([fits.PrimaryHDU(), table]).writeto(buffer)
    return gzip.compress(buffer.getvalue(), compresslevel=9, mtime=int(middle.timestamp() + delay))

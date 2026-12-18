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

# --- Data for the cloud map metadata:

# DREAM's HEALPix grid: at level 5, each of the 12 base tiles is split into
# 32 x 32 tiles, for 12288 tiles about 1.8 deg across.
LEVEL = 5
NSIDE = 2**LEVEL
NPIX = 12 * NSIDE**2
# Fixed values for what the mock does not simulate. NFILES is the number of
# camera files combined into a map; DREAM's map of 2026-06-12T10:49:48 has 14.
NFILES = 20
# The sigma factor DREAM uses for flags and cleaning; 2 in its 2026 maps.
NSIGMA = 2
# Stars in each tile that has an extinction. DREAM's map of
# 2026-06-12T10:49:48 has a median of 14 and a maximum of 71.
NOBS = 100


def make_cloud_map(
    lstmin: int, middle: datetime, delay: float, clouds: np.ndarray, visible: np.ndarray
) -> tuple[bytes, bytes]:
    """Make a cloud map with the same layout as DREAM's.

    The layout is that of the files DREAM published on 2026-12-15: a
    HEALPix map of the extinction in every tile, as an HDF5 file and as a
    gzipped FITS binary table. Tiles with an extinction have `NOBS` stars and
    no uncertainty; the others have no stars and an uncertainty of NaN.

    Parameters
    ----------
    lstmin : `int`
        First frame of the block of `CLOUD_BLOCK` frames the map combines.
    middle : `datetime.datetime`
        UTC mid-exposure time of the block.
    delay : `float`
        Seconds from ``middle`` until the map was made.
    clouds : `numpy.ndarray`
        Extinction in each tile of a NEST-ordered map, in magnitudes, or NaN.
    visible : `numpy.ndarray`
        Whether each tile is visible.

    Returns
    -------
    hdf5 : `bytes`
        Contents of the .hdf5 file.
    fits_gz : `bytes`
        Contents of the .fits.gz file.
    """
    jd = float(Time(middle).jd)
    lstmax = lstmin + CLOUD_BLOCK - 1
    clouds = np.asarray(clouds, dtype=np.float32)
    measured = np.isfinite(clouds)
    nobs = np.where(measured, NOBS, 0).astype(np.int32)
    sigma = np.where(measured, 0, np.nan).astype(np.float32)
    columns = {
        "nobs": nobs,
        "clouds": clouds,
        "sigma": sigma,
        "mask_visible": np.asarray(visible, dtype=bool),
        "flags": np.zeros(NPIX, dtype=np.int16),
        "nobs_cleaned": nobs,
        "clouds_cleaned": clouds,
        "sigma_cleaned": sigma,
    }
    if measured.any():
        cloudsmin, cloudsmax = np.float32(clouds[measured].min()), np.float32(clouds[measured].max())
    else:
        cloudsmin = cloudsmax = np.float32(np.nan)
    summary = {
        "NEPOCHS": CLOUD_BLOCK,
        "NFILES": NFILES,
        "COMBINE": "weighted",
        "NOBSMAX": np.int32(nobs.max()),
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
    return (
        hdf5_bytes(columns, summary, jd, cloudsmin, cloudsmax),
        fits_gz_bytes(columns, summary, jd, cloudsmin, cloudsmax, middle, delay),
    )


def hdf5_bytes(
    columns: dict[str, np.ndarray], summary: dict, jd: float, cloudsmin: np.float32, cloudsmax: np.float32
) -> bytes:
    """Write a cloud map as an HDF5 file."""
    buffer = io.BytesIO()
    with h5py.File(buffer, "w", track_order=False) as f:
        for name in sorted(columns):
            f.create_dataset(name, data=columns[name], compression="gzip", track_times=False)
        f.attrs["GRID"] = "healpix"
        f.attrs["jd"] = jd
        f.attrs["CLOUDSMIN"] = cloudsmin
        f.attrs["CLOUDSMAX"] = cloudsmax
        for key, val in summary.items():
            f.attrs[key] = val
    return buffer.getvalue()


def fits_gz_bytes(
    columns: dict[str, np.ndarray],
    summary: dict,
    jd: float,
    cloudsmin: np.float32,
    cloudsmax: np.float32,
    middle: datetime,
    delay: float,
) -> bytes:
    """Write a cloud map as a gzipped FITS file."""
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
    # FITS headers cannot hold NaN, so an all-NaN map leaves these undefined.
    header["CLOUDMIN"] = (None if np.isnan(cloudsmin) else float(cloudsmin), "[mag] minimum value")
    header["CLOUDMAX"] = (None if np.isnan(cloudsmax) else float(cloudsmax), "[mag] maximum value")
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

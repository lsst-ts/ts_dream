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

"""Random but realistic cloud maps.

* A Gaussian random field with a power-law angular spectrum gives patchy,
  cloud-like structure. ``spectral_index`` sets how clumpy it is.
* A threshold turns it into extinction: ``coverage`` is the fraction of the
  sky with cloud and ``extinction_scale`` sets how thick the clouds get.
* Over time the field is advected by rotating it with the wind, and blended
  with a new field so that the clouds change shape. ``persistence`` sets how
  much of the field survives ``persistence_time`` seconds.

The field lives in a frame fixed to the ground, with the zenith at longitude
and latitude 0, east toward positive longitude and north toward positive
latitude, so that rotating it moves clouds across the sky. Each map is the
field seen at its time: tiles in equatorial coordinates, visible where a
camera sees them (`CAMERA_OUTLINES`).

Each field's random state comes from the seed and a map index, so a given
map comes out the same no matter when the CSC started.
"""

__all__ = [
    "CAMERA_OUTLINES",
    "NSIDE",
    "PRESETS",
    "CloudField",
    "SkyParameters",
    "coverage_at",
    "make_field",
    "sky_map",
    "sky_parameters",
    "to_extinction",
    "visible_tiles",
]

import dataclasses
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import erfa
import healpy as hp
import numpy as np
import shapely
from astropy.time import Time

from .cloud_map import NPIX
from .cloud_map import NSIDE as MAP_NSIDE
from .schedule import SITE_LATITUDE, SITE_LONGITUDE

NSIDE = 64  # resolution of the simulated field
# Outline of each camera's frame on the sky, as (altitude, azimuth) points in
# degrees, azimuth east of north, going around the frame. The cameras are
# fixed to the ground, so their outlines are too. Extracted from the
# astromasterCP?.npy files in DREAM.
CAMERA_OUTLINES: dict[str, tuple[tuple[float, float], ...]] = {
    "N": (
        (53.44, 290.79),
        (57.49, 294.33),
        (61.85, 299.45),
        (66.29, 307.02),
        (70.45, 318.52),
        (73.66, 335.88),
        (74.95, 359.04),
        (73.74, 22.37),
        (70.57, 40.02),
        (66.40, 51.75),
        (61.91, 59.48),
        (57.49, 64.70),
        (53.35, 68.30),
        (49.84, 62.38),
        (45.84, 56.96),
        (41.46, 52.09),
        (36.82, 47.77),
        (32.06, 43.95),
        (27.30, 40.58),
        (22.68, 37.60),
        (18.29, 34.94),
        (19.19, 30.19),
        (20.12, 24.85),
        (20.98, 18.99),
        (21.67, 12.67),
        (22.13, 6.03),
        (22.30, 359.22),
        (22.17, 352.42),
        (21.75, 345.80),
        (21.11, 339.53),
        (20.31, 333.73),
        (19.44, 328.46),
        (18.58, 323.77),
        (22.93, 321.12),
        (27.52, 318.16),
        (32.24, 314.83),
        (36.97, 311.05),
        (41.57, 306.78),
        (45.93, 301.97),
        (49.91, 296.62),
    ),
    "E": (
        (53.99, 21.26),
        (58.14, 24.94),
        (62.55, 30.27),
        (67.03, 38.18),
        (71.16, 50.28),
        (74.25, 68.55),
        (75.29, 92.53),
        (73.80, 115.75),
        (70.45, 132.75),
        (66.21, 143.88),
        (61.73, 151.19),
        (57.36, 156.13),
        (53.29, 159.54),
        (49.82, 153.72),
        (45.88, 148.37),
        (41.57, 143.55),
        (36.99, 139.25),
        (32.28, 135.44),
        (27.56, 132.07),
        (22.95, 129.07),
        (18.57, 126.39),
        (19.47, 121.71),
        (20.40, 116.44),
        (21.26, 110.62),
        (21.96, 104.33),
        (22.44, 97.68),
        (22.63, 90.83),
        (22.50, 83.97),
        (22.07, 77.27),
        (21.39, 70.89),
        (20.54, 64.96),
        (19.61, 59.56),
        (18.67, 54.76),
        (23.13, 52.10),
        (27.83, 49.13),
        (32.64, 45.77),
        (37.44, 41.95),
        (42.10, 37.62),
        (46.48, 32.73),
        (50.48, 27.27),
    ),
    "S": (
        (53.24, 110.07),
        (57.37, 113.42),
        (61.81, 118.28),
        (66.37, 125.48),
        (70.70, 136.53),
        (74.14, 153.62),
        (75.71, 177.33),
        (74.69, 201.92),
        (71.58, 220.48),
        (67.43, 232.59),
        (62.97, 240.42),
        (58.57, 245.65),
        (54.45, 249.26),
        (50.97, 243.28),
        (47.00, 237.82),
        (42.64, 232.93),
        (38.00, 228.60),
        (33.21, 224.79),
        (28.41, 221.43),
        (23.72, 218.46),
        (19.25, 215.81),
        (20.15, 211.02),
        (21.05, 205.64),
        (21.87, 199.71),
        (22.51, 193.32),
        (22.89, 186.58),
        (22.97, 179.66),
        (22.73, 172.75),
        (22.19, 166.04),
        (21.41, 159.68),
        (20.47, 153.80),
        (19.47, 148.48),
        (18.50, 143.75),
        (22.92, 141.03),
        (27.55, 137.97),
        (32.29, 134.53),
        (37.02, 130.65),
        (41.59, 126.28),
        (45.89, 121.37),
        (49.80, 115.95),
    ),
    "W": (
        (53.50, 200.57),
        (57.58, 204.15),
        (61.96, 209.33),
        (66.42, 216.99),
        (70.58, 228.66),
        (73.76, 246.26),
        (74.97, 269.63),
        (73.68, 292.90),
        (70.45, 310.35),
        (66.25, 321.92),
        (61.76, 329.55),
        (57.34, 334.72),
        (53.20, 338.32),
        (49.70, 332.37),
        (45.72, 326.92),
        (41.37, 322.04),
        (36.75, 317.71),
        (32.01, 313.89),
        (27.28, 310.50),
        (22.68, 307.50),
        (18.33, 304.84),
        (19.22, 300.11),
        (20.14, 294.80),
        (20.99, 288.96),
        (21.69, 282.67),
        (22.14, 276.04),
        (22.31, 269.25),
        (22.18, 262.46),
        (21.76, 255.84),
        (21.12, 249.56),
        (20.32, 243.74),
        (19.44, 238.45),
        (18.58, 233.76),
        (22.95, 231.13),
        (27.55, 228.16),
        (32.27, 224.81),
        (37.01, 221.01),
        (41.62, 216.72),
        (45.99, 211.87),
        (49.97, 206.47),
    ),
    "C": (
        (50.21, 329.06),
        (53.71, 324.30),
        (57.40, 318.08),
        (61.02, 309.83),
        (64.21, 298.89),
        (66.46, 284.96),
        (67.25, 268.86),
        (66.37, 252.83),
        (64.05, 239.02),
        (60.81, 228.21),
        (57.15, 220.06),
        (53.43, 213.92),
        (49.90, 209.23),
        (51.49, 201.60),
        (52.63, 193.04),
        (53.16, 183.81),
        (52.97, 174.33),
        (52.03, 165.11),
        (50.47, 156.57),
        (48.43, 148.98),
        (46.12, 142.40),
        (49.13, 137.32),
        (52.23, 130.96),
        (55.19, 123.06),
        (57.71, 113.38),
        (59.44, 102.01),
        (60.09, 89.53),
        (59.51, 77.02),
        (57.84, 65.57),
        (55.37, 55.81),
        (52.44, 47.84),
        (49.37, 41.44),
        (46.39, 36.31),
        (48.71, 29.70),
        (50.76, 22.06),
        (52.34, 13.48),
        (53.28, 4.20),
        (53.48, 354.66),
        (52.95, 345.36),
        (51.80, 336.74),
    ),
}

# Points of a tile, out of its center and four corners, that must be inside a
# camera's frame for the tile to be visible.
POINTS_INSIDE = 2


@dataclass(frozen=True)
class SkyParameters:
    """Parameters of the simulated sky.

    The defaults apply when neither the preset nor ts_config_ocs sets a
    parameter.

    Attributes
    ----------
    coverage : `float`
        Fraction of the sky with cloud.
    coverage_start : `float` | `None`
        Coverage at the start of the night, if it ramps; `None` for
        ``coverage``.
    coverage_end : `float` | `None`
        Coverage at the end of the ramp, if it ramps; `None` for
        ``coverage``.
    ramp_hours : `float`
        Hours from the start of the night for coverage to ramp from
        ``coverage_start`` to ``coverage_end``.
    extinction_scale : `float`
        Magnitudes of extinction per unit of the random field above the cloud
        threshold.
    spectral_index : `float`
        Power-law index of the field's angular spectrum; larger is smoother.
    wind_speed : `float`
        Speed the clouds drift, in deg/hr.
    wind_direction : `float`
        Where the wind comes from, in degrees east of north.
    persistence : `float`
        How much of the field survives ``persistence_time``.
    persistence_time : `float`
        Seconds over which ``persistence`` applies.
    """

    coverage: float = 0.3
    coverage_start: float | None = None
    coverage_end: float | None = None
    ramp_hours: float = 3.0
    extinction_scale: float = 0.5
    spectral_index: float = 3.5
    wind_speed: float = 10.0
    wind_direction: float = 270.0
    persistence: float = 0.95
    persistence_time: float = 300.0


PRESETS: dict[str, SkyParameters] = {
    "clear": SkyParameters(coverage=0.0),
    "scattered": SkyParameters(coverage=0.3, extinction_scale=0.5, persistence=0.95),
    "overcast": SkyParameters(coverage=0.9, extinction_scale=1.5, persistence=0.98),
    "front": SkyParameters(coverage_start=0.0, coverage_end=0.9, ramp_hours=3),
    "clearing": SkyParameters(coverage_start=0.9, coverage_end=0.0, ramp_hours=3),
}

# hp.synfast draws from numpy's global random state.
RNG_LOCK = threading.Lock()


def sky_parameters(config: Mapping[str, Any]) -> SkyParameters:
    """Combine the defaults, a preset and explicit settings.

    Parameters
    ----------
    config : `collections.abc.Mapping`
        The ``random`` section of the configuration. Its ``preset``, if any,
        names an entry of `PRESETS`, and any parameter of `SkyParameters`
        overrides the preset's value. Its other settings are not about the
        sky, and are ignored.

    Returns
    -------
    parameters : `SkyParameters`
        The parameters.

    Raises
    ------
    ValueError
        If the preset is unknown.
    """
    preset = config.get("preset")
    if preset is not None and preset not in PRESETS:
        raise ValueError(f"Unknown preset {preset!r}; expected one of {sorted(PRESETS)}")
    base = SkyParameters() if preset is None else PRESETS[preset]
    names = {field.name for field in dataclasses.fields(SkyParameters)}
    return dataclasses.replace(base, **{key: value for key, value in config.items() if key in names})


def coverage_at(parameters: SkyParameters, hours: float) -> float:
    """Find the cloud coverage some time into the night.

    Parameters
    ----------
    parameters : `SkyParameters`
        Parameters of the sky.
    hours : `float`
        Hours since the start of the night.

    Returns
    -------
    coverage : `float`
        Fraction of the sky with cloud.
    """
    coverage_start = parameters.coverage_start
    coverage_end = parameters.coverage_end
    if coverage_start is None and coverage_end is None:
        return parameters.coverage
    coverage_start = parameters.coverage if coverage_start is None else coverage_start
    coverage_end = parameters.coverage if coverage_end is None else coverage_end
    fraction = min(max(hours / parameters.ramp_hours, 0.0), 1.0)
    return coverage_start + (coverage_end - coverage_start) * fraction


def make_field(seed: int, map_index: int, nside: int = NSIDE, spectral_index: float = 3.5) -> np.ndarray:
    """Make a Gaussian random field with a power-law angular spectrum.

    Parameters
    ----------
    seed : `int`
        Seed for the simulated sky.
    map_index : `int`
        Which field to make. With the same ``seed``, the same index always
        gives the same field.
    nside : `int`
        HEALPix resolution. Defaults to `NSIDE`.
    spectral_index : `float`
        Power-law index of the angular spectrum; larger is smoother.
        Defaults to 3.5.

    Returns
    -------
    field : `numpy.ndarray`
        The field, as a RING-ordered HEALPix map with unit standard
        deviation.
    """
    with RNG_LOCK:
        np.random.seed(np.random.SeedSequence([seed, map_index]).generate_state(1)[0])
        ell = np.arange(3 * nside)
        cl = np.zeros_like(ell, dtype=float)
        cl[1:] = ell[1:] ** -spectral_index
        field = hp.synfast(cl, nside)
    return field / field.std()


def to_extinction(field: np.ndarray, coverage: float, extinction_scale: float) -> np.ndarray:
    """Turn a field into extinction.

    Parameters
    ----------
    field : `numpy.ndarray`
        A field from `make_field`.
    coverage : `float`
        Fraction of the sky with cloud.
    extinction_scale : `float`
        Extinction, in magnitudes, per unit of field above the threshold.

    Returns
    -------
    extinction : `numpy.ndarray`
        Extinction in magnitudes, zero where there is no cloud.
    """
    threshold = np.percentile(field, 100 * (1 - coverage))
    return extinction_scale * np.clip(field - threshold, 0, None)


class CloudField:
    """The cloud field of one night, evolved one map at a time.

    Parameters
    ----------
    seed : `int`
        Seed for the simulated sky.
    parameters : `SkyParameters`
        Parameters of the sky.
    map_index : `int`
        Index of the night's first map.

    Attributes
    ----------
    field : `numpy.ndarray`
        The field, as a RING-ordered HEALPix map in the ground-fixed frame.
    map_index : `int`
        Index of the latest map.
    hours : `float`
        Hours since the night's first map.
    """

    def __init__(self, seed: int, parameters: SkyParameters, map_index: int) -> None:
        self.seed = seed
        self.parameters = parameters
        self.map_index = map_index
        self.hours = 0.0
        self.field = make_field(seed, map_index, spectral_index=parameters.spectral_index)

    def step(self, map_index: int, seconds: float) -> None:
        """Evolve the field to a later map.

        The field drifts with the wind, then is blended with a new field.

        Parameters
        ----------
        map_index : `int`
            Index of the new map.
        seconds : `float`
            Time since the previous map.
        """
        parameters = self.parameters
        distance = parameters.wind_speed * seconds / 3600
        direction = np.radians(parameters.wind_direction)
        # Rotator moves the field by -(d_lon, d_lat), and the wind blows
        # toward wind_direction + 180.
        d_lon, d_lat = distance * np.sin(direction), distance * np.cos(direction)
        persistence = parameters.persistence ** (seconds / parameters.persistence_time)
        new_field = make_field(self.seed, map_index, spectral_index=parameters.spectral_index)

        field = hp.Rotator(rot=[d_lon, d_lat], deg=True).rotate_map_pixel(self.field)
        field = persistence * field + np.sqrt(1 - persistence**2) * new_field

        self.field = field
        self.map_index = map_index
        self.hours += seconds / 3600

    def extinction(self) -> np.ndarray:
        """Get the extinction of the current field.

        Returns
        -------
        extinction : `numpy.ndarray`
            Extinction in magnitudes, as a RING-ordered HEALPix map in the
            ground-fixed frame.
        """
        return to_extinction(
            self.field, coverage_at(self.parameters, self.hours), self.parameters.extinction_scale
        )


def horizontal_directions(vectors: np.ndarray, time: datetime) -> np.ndarray:
    """Turn equatorial directions into horizontal ones at DREAM's site.

    A horizontal direction is a unit vector whose components point to local
    east, local north and the zenith: altitude and azimuth in vector form.

    This is erfa's transformation from ICRS to observed coordinates, with
    precession, nutation and aberration but without refraction. It needs no
    data from off the mountain: UT1 is taken to be UTC, and polar motion to
    be zero, which moves directions by less than 0.01 deg.

    Parameters
    ----------
    vectors : `numpy.ndarray`
        Unit vectors in ICRS coordinates, shape (..., 3).
    time : `datetime.datetime`
        A UTC time.

    Returns
    -------
    horizontal : `numpy.ndarray`
        Unit vectors toward local east, north and the zenith, shape (..., 3).
    """
    utc_time = Time(time, scale="utc")
    # dut1, height, polar motion x and y, then zero pressure, temperature and
    # humidity for no refraction, and a wavelength in microns that refraction
    # would use. The site's height moves directions by well under an
    # arcsecond.
    astrom, _ = erfa.apco13(
        utc_time.jd1,
        utc_time.jd2,
        0.0,
        np.radians(SITE_LONGITUDE),
        np.radians(SITE_LATITUDE),
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.55,
    )
    right_ascension, declination = erfa.c2s(vectors)
    cirs = erfa.atciqz(right_ascension, declination, astrom)
    azimuth, zenith_distance, *_ = erfa.atioq(*cirs, astrom)
    # Spherical angles measured from east toward north, as in erfa.s2c.
    return erfa.s2c(np.pi / 2 - azimuth, np.pi / 2 - zenith_distance)


def in_camera_frame(horizontal: np.ndarray, outline: tuple[tuple[float, float], ...]) -> np.ndarray:
    """Find which horizontal directions a camera sees.

    The camera's outline and the directions are projected onto the plane
    tangent to the sky at the middle of its frame, where the frame's edges
    are nearly straight.

    Parameters
    ----------
    horizontal : `numpy.ndarray`
        Unit vectors toward local east, north and the zenith, shape (n, 3).
    outline : `tuple` [`tuple` [`float`, `float`]]
        The camera's outline, from `CAMERA_OUTLINES`.

    Returns
    -------
    seen : `numpy.ndarray`
        Whether each direction is inside the camera's frame.
    """
    altitude, azimuth = np.array(outline).T
    # Longitude 90 - azimuth turns healpy's (x, y, z) into (east, north, up).
    corners = hp.ang2vec(90 - azimuth, altitude, lonlat=True)
    middle = corners.mean(axis=0)
    middle /= np.linalg.norm(middle)
    across = np.cross([0, 0, 1], middle)
    across /= np.linalg.norm(across)
    up = np.cross(middle, across)

    def project(vectors: np.ndarray) -> np.ndarray:
        depth = vectors @ middle
        return np.stack([vectors @ across / depth, vectors @ up / depth], axis=-1)

    seen = np.zeros(len(horizontal), dtype=bool)
    in_front = horizontal @ middle > 0
    x, y = project(horizontal[in_front]).T
    seen[in_front] = shapely.contains_xy(shapely.Polygon(project(corners)), x, y)
    return seen


def tile_points_seen(time: datetime) -> dict[str, np.ndarray]:
    """Find which points of each tile each camera sees.

    Parameters
    ----------
    time : `datetime.datetime`
        A UTC time.

    Returns
    -------
    seen : `dict` [`str`, `numpy.ndarray`]
        For each camera, whether it sees the center and each corner of
        every tile of a NEST-ordered map, shape (NPIX, 5).
    """
    tiles = np.arange(NPIX)
    centers = np.array(hp.pix2vec(MAP_NSIDE, tiles, nest=True)).T
    corners = hp.boundaries(MAP_NSIDE, tiles, step=1, nest=True).transpose(0, 2, 1)
    points = np.concatenate([centers[:, np.newaxis, :], corners], axis=1)
    horizontal = horizontal_directions(points, time).reshape(-1, 3)
    return {
        camera: in_camera_frame(horizontal, outline).reshape(NPIX, -1)
        for camera, outline in CAMERA_OUTLINES.items()
    }


def seen_by(seen: dict[str, np.ndarray], cameras: Iterable[str]) -> np.ndarray:
    """Find which tiles some of the given cameras see: those with at least
    `POINTS_INSIDE` of their points in a camera's frame."""
    points = np.zeros_like(next(iter(seen.values())))
    for camera in cameras:
        points |= seen[camera]
    return points.sum(axis=1) >= POINTS_INSIDE


def visible_tiles(time: datetime) -> np.ndarray:
    """Find which tiles of a DREAM map are visible.

    A tile is visible if at least `POINTS_INSIDE` of its center and corners
    are in a camera's frame.

    Parameters
    ----------
    time : `datetime.datetime`
        A UTC time.

    Returns
    -------
    visible : `numpy.ndarray`
        Whether each tile of a NEST-ordered map is visible.
    """
    return seen_by(tile_points_seen(time), CAMERA_OUTLINES)


def sky_map(
    extinction: np.ndarray, time: datetime, dropped_cameras: Iterable[str] = ()
) -> tuple[np.ndarray, np.ndarray]:
    """Turn extinction in the ground-fixed frame into a DREAM map.

    Parameters
    ----------
    extinction : `numpy.ndarray`
        Extinction, as a RING-ordered HEALPix map in the ground-fixed frame.
    time : `datetime.datetime`
        UTC time of the map.
    dropped_cameras : `collections.abc.Iterable` [`str`]
        Cameras with no data for this map. As in DREAM's maps, the tiles
        that only they see are still visible, but have no extinction.
        Defaults to none.

    Returns
    -------
    clouds : `numpy.ndarray`
        Extinction in each tile of a NEST-ordered map, in magnitudes, and
        NaN where the tile is not visible or no working camera sees it.
    visible : `numpy.ndarray`
        Whether each tile is visible.
    """
    seen = tile_points_seen(time)
    visible = seen_by(seen, CAMERA_OUTLINES)
    dropped = set(dropped_cameras)
    measured = visible & seen_by(seen, [camera for camera in CAMERA_OUTLINES if camera not in dropped])

    centers = np.array(hp.pix2vec(MAP_NSIDE, np.arange(NPIX), nest=True)).T
    east, north, up = horizontal_directions(centers, time).T
    longitude = np.degrees(np.arctan2(east, up))
    latitude = np.degrees(np.arcsin(np.clip(north, -1, 1)))
    clouds = np.full(NPIX, np.nan, dtype=np.float32)
    clouds[measured] = hp.get_interp_val(extinction, longitude[measured], latitude[measured], lonlat=True)
    return clouds, visible

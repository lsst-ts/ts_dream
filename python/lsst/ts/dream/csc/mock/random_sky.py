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
        (53.36, 290.93),
        (57.41, 294.46),
        (61.76, 299.57),
        (66.20, 307.12),
        (70.37, 318.57),
        (73.59, 335.84),
        (74.90, 358.90),
        (73.73, 22.21),
        (70.58, 39.90),
        (66.42, 51.69),
        (61.94, 59.46),
        (57.53, 64.71),
        (53.40, 68.32),
        (49.87, 62.41),
        (45.87, 57.00),
        (41.49, 52.14),
        (36.84, 47.82),
        (32.07, 44.01),
        (27.31, 40.65),
        (22.68, 37.68),
        (18.28, 35.03),
        (19.18, 30.28),
        (20.10, 24.94),
        (20.95, 19.07),
        (21.64, 12.75),
        (22.09, 6.11),
        (22.25, 359.30),
        (22.11, 352.51),
        (21.69, 345.90),
        (21.04, 339.63),
        (20.23, 333.82),
        (19.36, 328.56),
        (18.50, 323.88),
        (22.85, 321.23),
        (27.44, 318.27),
        (32.16, 314.93),
        (36.89, 311.16),
        (41.49, 306.89),
        (45.84, 302.09),
        (49.83, 296.75),
    ),
    "E": (
        (53.97, 21.27),
        (58.12, 24.93),
        (62.55, 30.23),
        (67.03, 38.11),
        (71.19, 50.16),
        (74.29, 68.43),
        (75.36, 92.48),
        (73.88, 115.83),
        (70.52, 132.90),
        (66.28, 144.07),
        (61.80, 151.37),
        (57.43, 156.31),
        (53.35, 159.73),
        (49.89, 153.88),
        (45.95, 148.52),
        (41.64, 143.69),
        (37.06, 139.39),
        (32.35, 135.57),
        (27.63, 132.19),
        (23.03, 129.19),
        (18.65, 126.51),
        (19.55, 121.83),
        (20.47, 116.55),
        (21.33, 110.73),
        (22.04, 104.43),
        (22.51, 97.78),
        (22.69, 90.93),
        (22.55, 84.06),
        (22.12, 77.36),
        (21.44, 70.98),
        (20.58, 65.05),
        (19.64, 59.65),
        (18.70, 54.85),
        (23.15, 52.19),
        (27.84, 49.21),
        (32.65, 45.83),
        (37.45, 42.00),
        (42.10, 37.66),
        (46.48, 32.76),
        (50.47, 27.28),
    ),
    "S": (
        (53.32, 110.16),
        (57.45, 113.52),
        (61.89, 118.38),
        (66.45, 125.60),
        (70.77, 136.70),
        (74.21, 153.88),
        (75.76, 177.71),
        (74.70, 202.33),
        (71.57, 220.84),
        (67.40, 232.89),
        (62.93, 240.67),
        (58.53, 245.88),
        (54.40, 249.47),
        (50.92, 243.48),
        (46.96, 238.01),
        (42.61, 233.11),
        (37.97, 228.78),
        (33.19, 224.96),
        (28.39, 221.59),
        (23.71, 218.61),
        (19.24, 215.96),
        (20.15, 211.17),
        (21.06, 205.79),
        (21.88, 199.86),
        (22.53, 193.46),
        (22.92, 186.72),
        (23.01, 179.80),
        (22.78, 172.89),
        (22.24, 166.18),
        (21.47, 159.82),
        (20.53, 153.93),
        (19.54, 148.60),
        (18.57, 143.88),
        (22.99, 141.15),
        (27.62, 138.10),
        (32.37, 134.66),
        (37.09, 130.77),
        (41.67, 126.39),
        (45.97, 121.49),
        (49.88, 116.05),
    ),
    "W": (
        (53.51, 200.79),
        (57.59, 204.40),
        (61.96, 209.60),
        (66.41, 217.29),
        (70.55, 228.99),
        (73.71, 246.61),
        (74.91, 269.91),
        (73.60, 293.07),
        (70.37, 310.44),
        (66.17, 321.98),
        (61.68, 329.59),
        (57.27, 334.76),
        (53.13, 338.37),
        (49.62, 332.43),
        (45.64, 327.00),
        (41.29, 322.13),
        (36.67, 317.81),
        (31.93, 313.99),
        (27.19, 310.61),
        (22.59, 307.62),
        (18.24, 304.95),
        (19.14, 300.23),
        (20.06, 294.92),
        (20.91, 289.08),
        (21.60, 282.79),
        (22.06, 276.17),
        (22.24, 269.38),
        (22.11, 262.59),
        (21.71, 255.98),
        (21.07, 249.70),
        (20.27, 243.88),
        (19.40, 238.59),
        (18.55, 233.90),
        (22.92, 231.28),
        (27.52, 228.32),
        (32.25, 224.97),
        (36.99, 221.19),
        (41.61, 216.90),
        (45.98, 212.07),
        (49.98, 206.68),
    ),
    "C": (
        (50.13, 329.13),
        (53.63, 324.37),
        (57.31, 318.17),
        (60.94, 309.93),
        (64.13, 299.02),
        (66.38, 285.13),
        (67.18, 269.09),
        (66.31, 253.08),
        (64.01, 239.29),
        (60.79, 228.47),
        (57.14, 220.30),
        (53.43, 214.15),
        (49.91, 209.44),
        (51.50, 201.82),
        (52.66, 193.26),
        (53.20, 184.02),
        (53.01, 174.53),
        (52.09, 165.29),
        (50.53, 156.74),
        (48.50, 149.13),
        (46.20, 142.54),
        (49.20, 137.45),
        (52.30, 131.09),
        (55.27, 123.17),
        (57.79, 113.47),
        (59.51, 102.07),
        (60.15, 89.56),
        (59.57, 77.03),
        (57.88, 65.58),
        (55.39, 55.82),
        (52.45, 47.85),
        (49.37, 41.46),
        (46.39, 36.34),
        (48.71, 29.72),
        (50.74, 22.08),
        (52.31, 13.50),
        (53.24, 4.22),
        (53.43, 354.68),
        (52.88, 345.40),
        (51.73, 336.80),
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


def local_directions(vectors: np.ndarray, time: datetime) -> np.ndarray:
    """Turn equatorial directions into local ones.

    The hour angle comes from the Earth rotation angle, which is close
    enough to sidereal time for tiles 1.8 deg across and needs no data from
    off the mountain.

    Parameters
    ----------
    vectors : `numpy.ndarray`
        Unit vectors in equatorial coordinates, shape (..., 3).
    time : `datetime.datetime`
        A UTC time.

    Returns
    -------
    local : `numpy.ndarray`
        Unit vectors toward local east, north and the zenith, shape (..., 3).
    """
    ra = np.arctan2(vectors[..., 1], vectors[..., 0])
    dec = np.arcsin(np.clip(vectors[..., 2], -1, 1))
    utc_time = Time(time, scale="utc")
    era = erfa.era00(utc_time.jd1, utc_time.jd2)
    hour_angle = era + np.radians(SITE_LONGITUDE) - ra
    latitude = np.radians(SITE_LATITUDE)
    east = -np.cos(dec) * np.sin(hour_angle)
    north = np.sin(dec) * np.cos(latitude) - np.cos(dec) * np.cos(hour_angle) * np.sin(latitude)
    up = np.sin(dec) * np.sin(latitude) + np.cos(dec) * np.cos(hour_angle) * np.cos(latitude)
    return np.stack([east, north, up], axis=-1)


def in_camera_frame(local: np.ndarray, outline: tuple[tuple[float, float], ...]) -> np.ndarray:
    """Find which local directions a camera sees.

    The camera's outline and the directions are projected onto the plane
    tangent to the sky at the middle of its frame, where the frame's edges
    are nearly straight.

    Parameters
    ----------
    local : `numpy.ndarray`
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

    seen = np.zeros(len(local), dtype=bool)
    in_front = local @ middle > 0
    x, y = project(local[in_front]).T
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
    local = local_directions(points, time).reshape(-1, 3)
    return {
        camera: in_camera_frame(local, outline).reshape(NPIX, -1)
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
    east, north, up = local_directions(centers, time).T
    longitude = np.degrees(np.arctan2(east, up))
    latitude = np.degrees(np.arcsin(np.clip(north, -1, 1)))
    clouds = np.full(NPIX, np.nan, dtype=np.float32)
    clouds[measured] = hp.get_interp_val(extinction, longitude[measured], latitude[measured], lonlat=True)
    return clouds, visible

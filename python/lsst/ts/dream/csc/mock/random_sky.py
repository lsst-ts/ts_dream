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

This follows the quick-look script plot_dream_random_sky.py (SSW-3365):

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
camera sees them (`CAMERA_OUTLINES`) and away from the Moon.

Each field's random state comes from the seed and a map index, so a given
map comes out the same no matter when the CSC started.
"""

__all__ = [
    "CAMERA_OUTLINES",
    "DEFAULTS",
    "NSIDE",
    "PRESETS",
    "CloudField",
    "coverage_at",
    "make_field",
    "random_parameters",
    "sky_map",
    "to_extinction",
    "visible_tiles",
]

import threading
from collections.abc import Iterable
from datetime import datetime
from typing import Any

import erfa
import healpy as hp
import numpy as np

from .cloud_map import NPIX
from .cloud_map import NSIDE as MAP_NSIDE
from .schedule import SITE_LATITUDE, SITE_LONGITUDE, TT_MINUS_UTC, UNIX_EPOCH_JD

NSIDE = 64  # resolution of the simulated field
# Outline of each camera's frame on the sky, as (altitude, azimuth) points in
# degrees, azimuth east of north, going around the frame. The cameras are
# fixed to the ground, so their outlines are too. These are the edges of the
# 4008 x 2672 pixel frames, 13 points along the long sides and 9 along the
# short ones, from DREAM's most recent astrometric solutions, of 2025-03-15,
# in the astromasterCP?.npy files of dreamtv.
CAMERA_OUTLINES: dict[str, tuple[tuple[float, float], ...]] = {
    "N": (
        (53.09, 290.63),
        (57.16, 294.12),
        (61.52, 299.15),
        (65.98, 306.58),
        (70.18, 317.83),
        (73.47, 334.82),
        (74.90, 357.71),
        (73.83, 21.15),
        (70.76, 39.13),
        (66.64, 51.13),
        (62.18, 59.03),
        (57.78, 64.35),
        (53.66, 68.02),
        (50.12, 62.09),
        (46.11, 56.68),
        (41.71, 51.83),
        (37.05, 47.52),
        (32.26, 43.72),
        (27.49, 40.38),
        (22.85, 37.42),
        (18.44, 34.79),
        (19.33, 30.03),
        (20.22, 24.68),
        (21.04, 18.81),
        (21.70, 12.48),
        (22.12, 5.84),
        (22.25, 359.03),
        (22.07, 352.23),
        (21.62, 345.63),
        (20.94, 339.37),
        (20.11, 333.57),
        (19.21, 328.32),
        (18.33, 323.64),
        (22.67, 320.97),
        (27.25, 318.00),
        (31.96, 314.65),
        (36.67, 310.86),
        (41.27, 306.58),
        (45.61, 301.78),
        (49.58, 296.44),
    ),
    "E": (
        (54.07, 20.75),
        (58.24, 24.36),
        (62.69, 29.60),
        (67.20, 37.42),
        (71.40, 49.47),
        (74.55, 67.90),
        (75.64, 92.37),
        (74.13, 116.10),
        (70.73, 133.28),
        (66.45, 144.42),
        (61.93, 151.67),
        (57.54, 156.55),
        (53.45, 159.92),
        (50.01, 154.02),
        (46.10, 148.60),
        (41.80, 143.73),
        (37.24, 139.38),
        (32.55, 135.53),
        (27.84, 132.13),
        (23.25, 129.10),
        (18.87, 126.40),
        (19.78, 121.72),
        (20.72, 116.44),
        (21.59, 110.61),
        (22.31, 104.30),
        (22.78, 97.63),
        (22.97, 90.77),
        (22.83, 83.89),
        (22.39, 77.17),
        (21.70, 70.78),
        (20.83, 64.84),
        (19.88, 59.44),
        (18.92, 54.63),
        (23.37, 51.95),
        (28.05, 48.95),
        (32.85, 45.54),
        (37.63, 41.68),
        (42.27, 37.30),
        (46.63, 32.35),
        (50.60, 26.82),
    ),
    "S": (
        (53.58, 110.13),
        (57.70, 113.53),
        (62.14, 118.47),
        (66.68, 125.82),
        (70.96, 137.13),
        (74.33, 154.61),
        (75.77, 178.64),
        (74.60, 203.11),
        (71.39, 221.30),
        (67.18, 233.12),
        (62.68, 240.78),
        (58.27, 245.90),
        (54.14, 249.44),
        (50.67, 243.47),
        (46.73, 238.01),
        (42.38, 233.11),
        (37.76, 228.76),
        (32.99, 224.92),
        (28.21, 221.54),
        (23.53, 218.54),
        (19.08, 215.87),
        (20.01, 211.09),
        (20.94, 205.72),
        (21.79, 199.80),
        (22.46, 193.41),
        (22.89, 186.68),
        (23.01, 179.76),
        (22.81, 172.85),
        (22.31, 166.13),
        (21.56, 159.76),
        (20.66, 153.86),
        (19.68, 148.53),
        (18.73, 143.79),
        (23.16, 141.08),
        (27.81, 138.04),
        (32.57, 134.62),
        (37.30, 130.75),
        (41.89, 126.38),
        (46.21, 121.47),
        (50.13, 116.04),
    ),
    "W": (
        (53.41, 200.98),
        (57.47, 204.63),
        (61.82, 209.89),
        (66.24, 217.64),
        (70.34, 229.35),
        (73.45, 246.82),
        (74.63, 269.75),
        (73.34, 292.54),
        (70.16, 309.78),
        (66.00, 321.32),
        (61.54, 328.99),
        (57.15, 334.21),
        (53.03, 337.86),
        (49.49, 331.98),
        (45.49, 326.60),
        (41.12, 321.77),
        (36.48, 317.49),
        (31.72, 313.71),
        (26.98, 310.36),
        (22.37, 307.38),
        (18.01, 304.73),
        (18.90, 300.01),
        (19.80, 294.72),
        (20.65, 288.89),
        (21.33, 282.61),
        (21.79, 276.00),
        (21.96, 269.22),
        (21.83, 262.44),
        (21.43, 255.84),
        (20.81, 249.57),
        (20.02, 243.76),
        (19.17, 238.48),
        (18.32, 233.79),
        (22.70, 231.19),
        (27.31, 228.25),
        (32.05, 224.93),
        (36.81, 221.18),
        (41.45, 216.94),
        (45.84, 212.15),
        (49.85, 206.82),
    ),
    "C": (
        (49.99, 328.68),
        (53.46, 323.91),
        (57.13, 317.68),
        (60.73, 309.45),
        (63.89, 298.58),
        (66.11, 284.80),
        (66.90, 268.93),
        (66.05, 253.10),
        (63.77, 239.42),
        (60.58, 228.64),
        (56.96, 220.47),
        (53.27, 214.29),
        (49.77, 209.56),
        (51.40, 201.98),
        (52.59, 193.45),
        (53.18, 184.23),
        (53.04, 174.73),
        (52.16, 165.48),
        (50.64, 156.89),
        (48.64, 149.24),
        (46.36, 142.61),
        (49.39, 137.53),
        (52.52, 131.17),
        (55.50, 123.23),
        (58.04, 113.49),
        (59.79, 102.01),
        (60.43, 89.39),
        (59.84, 76.76),
        (58.14, 65.23),
        (55.62, 55.43),
        (52.66, 47.45),
        (49.56, 41.05),
        (46.56, 35.94),
        (48.84, 29.28),
        (50.85, 21.60),
        (52.38, 12.98),
        (53.26, 3.68),
        (53.40, 354.15),
        (52.81, 344.88),
        (51.61, 336.31),
    ),
}

# Points of a tile, out of its center and four corners, that must be inside a
# camera's frame for the tile to be visible. This matches the visible tiles
# of DREAM's maps of 2025-06-24 to within 1%.
POINTS_INSIDE = 2

# Parameters of the simulated sky, when neither the preset nor the
# configuration sets them. With coverage_start or coverage_end set, coverage
# ramps from one to the other over ramp_hours, from the start of the night.
DEFAULTS: dict[str, Any] = dict(
    coverage=0.3,
    coverage_start=None,
    coverage_end=None,
    ramp_hours=3.0,
    extinction_scale=0.5,
    spectral_index=3.5,
    wind_speed=10.0,  # deg/hr
    wind_direction=270.0,  # deg; where the wind comes from, east of north
    persistence=0.95,
    persistence_time=300.0,  # seconds
    moon_radius=30.0,  # deg
    camera_dropouts=2.0,  # cameras missing from a map, per night, on average
    dropout_fraction=0.0,
    late_fraction=0.0,
    late_seconds=0.0,
    stale_fraction=0.0,
    stale_seconds=0.0,
    nan_fraction=0.0,
)

PRESETS: dict[str, dict[str, Any]] = {
    "clear": dict(coverage=0.0),
    "scattered": dict(coverage=0.3, extinction_scale=0.5, persistence=0.95),
    "overcast": dict(coverage=0.9, extinction_scale=1.5, persistence=0.98),
    "front": dict(coverage_start=0.0, coverage_end=0.9, ramp_hours=3),
    "clearing": dict(coverage_start=0.9, coverage_end=0.0, ramp_hours=3),
}

# hp.synfast draws from numpy's global random state.
RNG_LOCK = threading.Lock()


def random_parameters(config: dict[str, Any]) -> dict[str, Any]:
    """Combine the defaults, a preset and explicit settings.

    Parameters
    ----------
    config : `dict`
        The ``random`` section of the configuration. Its ``preset``, if any,
        names an entry of `PRESETS`; every other setting except ``seed``
        overrides the preset's value.

    Returns
    -------
    parameters : `dict`
        Every parameter in `DEFAULTS`.

    Raises
    ------
    ValueError
        If the preset is unknown.
    """
    preset = config.get("preset")
    if preset is not None and preset not in PRESETS:
        raise ValueError(f"Unknown preset {preset!r}; expected one of {sorted(PRESETS)}")
    preset_values = {} if preset is None else PRESETS[preset]
    explicit_overrides = {key: value for key, value in config.items() if key not in ("seed", "preset")}
    return {**DEFAULTS, **preset_values, **explicit_overrides}


def coverage_at(parameters: dict[str, Any], hours: float) -> float:
    """Find the cloud coverage some time into the night.

    Parameters
    ----------
    parameters : `dict`
        Parameters from `random_parameters`.
    hours : `float`
        Hours since the start of the night.

    Returns
    -------
    coverage : `float`
        Fraction of the sky with cloud.
    """
    coverage_start = parameters["coverage_start"]
    coverage_end = parameters["coverage_end"]
    if coverage_start is None and coverage_end is None:
        return parameters["coverage"]
    coverage_start = parameters["coverage"] if coverage_start is None else coverage_start
    coverage_end = parameters["coverage"] if coverage_end is None else coverage_end
    fraction = min(max(hours / parameters["ramp_hours"], 0.0), 1.0)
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
    parameters : `dict`
        Parameters from `random_parameters`.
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

    def __init__(self, seed: int, parameters: dict[str, Any], map_index: int) -> None:
        self.seed = seed
        self.parameters = parameters
        self.map_index = map_index
        self.hours = 0.0
        self.field = make_field(seed, map_index, spectral_index=parameters["spectral_index"])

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
        distance = parameters["wind_speed"] * seconds / 3600
        direction = np.radians(parameters["wind_direction"])
        # Rotator moves the field by -(d_lon, d_lat), and the wind blows
        # toward wind_direction + 180.
        d_lon, d_lat = distance * np.sin(direction), distance * np.cos(direction)
        persistence = parameters["persistence"] ** (seconds / parameters["persistence_time"])
        new_field = make_field(self.seed, map_index, spectral_index=parameters["spectral_index"])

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
            self.field, coverage_at(self.parameters, self.hours), self.parameters["extinction_scale"]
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
    era = erfa.era00(UNIX_EPOCH_JD, time.timestamp() / 86400)
    hour_angle = era + np.radians(SITE_LONGITUDE) - ra
    latitude = np.radians(SITE_LATITUDE)
    east = -np.cos(dec) * np.sin(hour_angle)
    north = np.sin(dec) * np.cos(latitude) - np.cos(dec) * np.cos(hour_angle) * np.sin(latitude)
    up = np.sin(dec) * np.sin(latitude) + np.cos(dec) * np.cos(hour_angle) * np.cos(latitude)
    return np.stack([east, north, up], axis=-1)


def horizontal_vectors(altitude: np.ndarray, azimuth: np.ndarray) -> np.ndarray:
    """Turn altitude and azimuth, in degrees, into unit vectors toward local
    east, north and the zenith."""
    altitude, azimuth = np.radians(altitude), np.radians(azimuth)
    return np.stack(
        [np.cos(altitude) * np.sin(azimuth), np.cos(altitude) * np.cos(azimuth), np.sin(altitude)], axis=-1
    )


def inside_polygon(points: np.ndarray, polygon: np.ndarray) -> np.ndarray:
    """Find which points of a plane are inside a polygon.

    Parameters
    ----------
    points : `numpy.ndarray`
        Points, shape (n, 2).
    polygon : `numpy.ndarray`
        Vertices of the polygon in order, shape (m, 2).

    Returns
    -------
    inside : `numpy.ndarray`
        Whether each point is inside, by counting edge crossings.
    """
    x, y = points[:, 0], points[:, 1]
    inside = np.zeros(len(points), dtype=bool)
    for (x1, y1), (x2, y2) in zip(polygon, np.roll(polygon, -1, axis=0)):
        if y1 == y2:
            continue
        crosses = ((y1 > y) != (y2 > y)) & (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1)
        inside ^= crosses
    return inside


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
    corners = horizontal_vectors(*np.array(outline).T)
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
    seen[in_front] = inside_polygon(project(local[in_front]), project(corners))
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


def moon_mask(time: datetime, moon_radius: float) -> np.ndarray:
    """Find which tiles are clear of the Moon.

    The Moon's position is geocentric, from ERFA's low-precision formula.

    Parameters
    ----------
    time : `datetime.datetime`
        A UTC time.
    moon_radius : `float`
        Radius around the Moon, when it is up, with no visible tiles, in
        degrees.

    Returns
    -------
    clear : `numpy.ndarray`
        Whether each tile of a NEST-ordered map is clear of the Moon.
    """
    centers = np.array(hp.pix2vec(MAP_NSIDE, np.arange(NPIX), nest=True)).T
    days = time.timestamp() / 86400
    moon = erfa.moon98(UNIX_EPOCH_JD, days + TT_MINUS_UTC / 86400)[0]
    moon = moon / np.linalg.norm(moon)
    if local_directions(moon, time)[2] <= 0:
        return np.ones(NPIX, dtype=bool)
    return np.degrees(np.arccos(np.clip(centers @ moon, -1, 1))) >= moon_radius


def visible_tiles(time: datetime, moon_radius: float) -> np.ndarray:
    """Find which tiles of a DREAM map are visible.

    A tile is visible if at least `POINTS_INSIDE` of its center and corners
    are in a camera's frame and, when the Moon is up, its center is at least
    ``moon_radius`` from the Moon.

    Parameters
    ----------
    time : `datetime.datetime`
        A UTC time.
    moon_radius : `float`
        Radius around the Moon with no visible tiles, in degrees.

    Returns
    -------
    visible : `numpy.ndarray`
        Whether each tile of a NEST-ordered map is visible.
    """
    return seen_by(tile_points_seen(time), CAMERA_OUTLINES) & moon_mask(time, moon_radius)


def sky_map(
    extinction: np.ndarray, time: datetime, moon_radius: float, dropped_cameras: Iterable[str] = ()
) -> tuple[np.ndarray, np.ndarray]:
    """Turn extinction in the ground-fixed frame into a DREAM map.

    Parameters
    ----------
    extinction : `numpy.ndarray`
        Extinction, as a RING-ordered HEALPix map in the ground-fixed frame.
    time : `datetime.datetime`
        UTC time of the map.
    moon_radius : `float`
        Radius around the Moon with no visible tiles, in degrees.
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
    visible = seen_by(seen, CAMERA_OUTLINES) & moon_mask(time, moon_radius)
    dropped = set(dropped_cameras)
    measured = visible & seen_by(seen, [camera for camera in CAMERA_OUTLINES if camera not in dropped])

    centers = np.array(hp.pix2vec(MAP_NSIDE, np.arange(NPIX), nest=True)).T
    east, north, up = local_directions(centers, time).T
    longitude = np.degrees(np.arctan2(east, up))
    latitude = np.degrees(np.arcsin(np.clip(north, -1, 1)))
    clouds = np.full(NPIX, np.nan, dtype=np.float32)
    clouds[measured] = hp.get_interp_val(extinction, longitude[measured], latitude[measured], lonlat=True)
    return clouds, visible

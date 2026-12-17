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

import unittest
from datetime import datetime, timezone

import erfa
import healpy as hp
import numpy as np

from lsst.ts.dream.csc.mock import random_sky
from lsst.ts.dream.csc.mock.cloud_map import NPIX, NSIDE

# Night of 2026-12-14, with the Moon 39 deg up at 00:32 UTC.
MOON_UP = datetime(2026, 12, 15, 0, 32, tzinfo=timezone.utc)


def moon_direction(time: datetime) -> np.ndarray:
    days = time.timestamp() / 86400
    position = erfa.moon98(2440587.5, days + 69.184 / 86400)[0]
    return position / np.linalg.norm(position)


class FieldTestCase(unittest.TestCase):
    def test_field_is_reproducible(self) -> None:
        field = random_sky.make_field(1234, 7)
        np.testing.assert_array_equal(field, random_sky.make_field(1234, 7))
        self.assertAlmostEqual(field.std(), 1)
        self.assertFalse(np.array_equal(field, random_sky.make_field(1234, 8)))
        self.assertFalse(np.array_equal(field, random_sky.make_field(1235, 7)))

    def test_coverage(self) -> None:
        field = random_sky.make_field(1234, 0)
        for coverage in (0.0, 0.3, 0.9):
            with self.subTest(coverage=coverage):
                extinction = random_sky.to_extinction(field, coverage, 0.5)
                self.assertAlmostEqual((extinction > 0).mean(), coverage, delta=0.01)
                self.assertGreaterEqual(extinction.min(), 0)

    def test_extinction_scale(self) -> None:
        field = random_sky.make_field(1234, 0)
        thin = random_sky.to_extinction(field, 0.3, 0.5)
        np.testing.assert_allclose(random_sky.to_extinction(field, 0.3, 1.5), 3 * thin)


class ParametersTestCase(unittest.TestCase):
    def test_defaults(self) -> None:
        self.assertEqual(random_sky.random_parameters({}), random_sky.DEFAULTS)
        self.assertEqual(random_sky.random_parameters({"seed": 3})["coverage"], 0.3)
        self.assertEqual(random_sky.DEFAULTS["camera_dropouts"], 2)

    def test_preset_and_override(self) -> None:
        parameters = random_sky.random_parameters({"preset": "overcast", "coverage": 0.5})
        self.assertEqual(parameters["coverage"], 0.5)
        self.assertEqual(parameters["extinction_scale"], 1.5)
        self.assertEqual(parameters["persistence"], 0.98)

    def test_unknown_preset(self) -> None:
        with self.assertRaises(ValueError):
            random_sky.random_parameters({"preset": "hail"})

    def test_coverage_ramp(self) -> None:
        front = random_sky.random_parameters({"preset": "front"})
        self.assertEqual(random_sky.coverage_at(front, 0), 0)
        self.assertAlmostEqual(random_sky.coverage_at(front, 1.5), 0.45)
        self.assertAlmostEqual(random_sky.coverage_at(front, 5), 0.9)
        clearing = random_sky.random_parameters({"preset": "clearing"})
        self.assertAlmostEqual(random_sky.coverage_at(clearing, 3), 0)
        steady = random_sky.random_parameters({"coverage": 0.4})
        self.assertEqual(random_sky.coverage_at(steady, 2), 0.4)


class CloudFieldTestCase(unittest.TestCase):
    def test_wind_moves_clouds_downwind(self) -> None:
        # Wind from the west (270) carries clouds east, which is toward
        # positive longitude in the field's frame.
        parameters = random_sky.random_parameters({"wind_speed": 10, "wind_direction": 270, "persistence": 1})
        cloud_field = random_sky.CloudField(1234, parameters, 0)
        before = cloud_field.field.copy()
        cloud_field.step(5, 3600)
        lon, lat = np.meshgrid(np.linspace(-30, 30, 31), np.linspace(-30, 30, 31))
        after = hp.get_interp_val(cloud_field.field, lon, lat, lonlat=True)
        downwind = hp.get_interp_val(before, lon - 10, lat, lonlat=True)
        upwind = hp.get_interp_val(before, lon + 10, lat, lonlat=True)
        self.assertGreater(np.corrcoef(after.ravel(), downwind.ravel())[0, 1], 0.95)
        self.assertLess(np.corrcoef(after.ravel(), upwind.ravel())[0, 1], 0.9)

    def test_north_wind_moves_clouds_south(self) -> None:
        parameters = random_sky.random_parameters({"wind_speed": 10, "wind_direction": 0, "persistence": 1})
        cloud_field = random_sky.CloudField(1234, parameters, 0)
        before = cloud_field.field.copy()
        cloud_field.step(5, 3600)
        lon, lat = np.meshgrid(np.linspace(-30, 30, 31), np.linspace(-30, 30, 31))
        after = hp.get_interp_val(cloud_field.field, lon, lat, lonlat=True)
        expected = hp.get_interp_val(before, lon, lat + 10, lonlat=True)
        self.assertGreater(np.corrcoef(after.ravel(), expected.ravel())[0, 1], 0.95)

    def test_persistence_is_per_persistence_time(self) -> None:
        # Without wind, whatever the number of steps, the field keeps a
        # weight of persistence on itself after persistence_time.
        parameters = random_sky.random_parameters(
            {"wind_speed": 0, "persistence": 0.8, "persistence_time": 300}
        )
        for steps in (1, 3):
            with self.subTest(steps=steps):
                cloud_field = random_sky.CloudField(1234, parameters, 0)
                expected = cloud_field.field.copy()
                persistence = 0.8 ** (1 / steps)
                for i in range(steps):
                    cloud_field.step(5 * (i + 1), 300 / steps)
                    new_field = random_sky.make_field(1234, 5 * (i + 1))
                    expected = persistence * expected + np.sqrt(1 - persistence**2) * new_field
                np.testing.assert_allclose(cloud_field.field, expected, atol=1e-6)

    def test_chain_is_reproducible(self) -> None:
        parameters = random_sky.random_parameters({})
        fields = []
        for _ in range(2):
            cloud_field = random_sky.CloudField(1234, parameters, 100)
            for map_index in (105, 110, 120):
                cloud_field.step(map_index, 32)
            fields.append(cloud_field.field)
        np.testing.assert_array_equal(*fields)

    def test_extinction_follows_ramp(self) -> None:
        parameters = random_sky.random_parameters({"preset": "front"})
        cloud_field = random_sky.CloudField(1234, parameters, 0)
        self.assertEqual((cloud_field.extinction() > 0).mean(), 0)
        cloud_field.step(5, 3 * 3600)
        self.assertAlmostEqual((cloud_field.extinction() > 0).mean(), 0.9, delta=0.01)


class SkyMapTestCase(unittest.TestCase):
    def local(self, time: datetime) -> tuple[np.ndarray, np.ndarray]:
        """Altitude and azimuth of each output tile, independently of
        random_sky."""
        ra, dec = np.radians(hp.pix2ang(NSIDE, np.arange(NPIX), nest=True, lonlat=True))
        era = erfa.era00(2440587.5, time.timestamp() / 86400)
        hour_angle = era + np.radians(random_sky.SITE_LONGITUDE) - ra
        latitude = np.radians(random_sky.SITE_LATITUDE)
        altitude = np.arcsin(
            np.sin(dec) * np.sin(latitude) + np.cos(dec) * np.cos(latitude) * np.cos(hour_angle)
        )
        azimuth = np.arctan2(
            -np.cos(dec) * np.sin(hour_angle),
            np.sin(dec) * np.cos(latitude) - np.cos(dec) * np.sin(latitude) * np.cos(hour_angle),
        )
        return np.degrees(altitude), np.degrees(azimuth) % 360

    def altitudes(self, time: datetime) -> np.ndarray:
        return self.local(time)[0]

    def tile_at(self, time: datetime, altitude: float, azimuth: float) -> int:
        """Find the tile nearest to a direction in the local sky."""
        alt, az = np.radians(self.local(time))
        target_alt, target_az = np.radians(altitude), np.radians(azimuth)
        cos_distance = np.sin(alt) * np.sin(target_alt) + np.cos(alt) * np.cos(target_alt) * np.cos(
            az - target_az
        )
        return int(np.argmax(cos_distance))

    def test_camera_footprint(self) -> None:
        for time in (
            datetime(2026, 12, 15, 4, 0, tzinfo=timezone.utc),
            datetime(2026, 6, 15, 4, 0, tzinfo=timezone.utc),
        ):
            with self.subTest(time=time):
                visible = random_sky.visible_tiles(time, moon_radius=0)
                # DREAM's maps of 2025-06-24 have about 3880 visible tiles.
                self.assertAlmostEqual(visible.sum(), 3880, delta=50)
                self.assertGreater(self.altitudes(time)[visible].min(), 15)
                # Each camera sees its part of the sky, and none sees the
                # corners between the side cameras.
                for azimuth in (0, 90, 180, 270):
                    self.assertTrue(visible[self.tile_at(time, 25, azimuth)], azimuth)
                for azimuth in (45, 135, 225, 315):
                    self.assertFalse(visible[self.tile_at(time, 25, azimuth)], azimuth)
                self.assertTrue(visible[self.tile_at(time, 90, 0)])

    def test_footprint_is_fixed_to_the_ground(self) -> None:
        directions = []
        for hour in (2, 8):
            time = datetime(2026, 12, 15, hour, 0, tzinfo=timezone.utc)
            visible = random_sky.visible_tiles(time, moon_radius=0)
            alt, az = self.local(time)
            directions.append((np.histogram(az[visible], bins=12, range=(0, 360))[0], alt[visible].min()))
        np.testing.assert_allclose(directions[0][0], directions[1][0], rtol=0.1)

    def test_moon(self) -> None:
        unmasked = random_sky.visible_tiles(MOON_UP, moon_radius=0)
        visible = random_sky.visible_tiles(MOON_UP, moon_radius=30)
        tiles = np.array(hp.pix2vec(NSIDE, np.arange(NPIX), nest=True)).T
        separation = np.degrees(np.arccos(tiles @ moon_direction(MOON_UP)))
        np.testing.assert_array_equal(visible, unmasked & (separation >= 30))
        self.assertGreater((unmasked & ~visible).sum(), 100)

    def test_moon_below_horizon(self) -> None:
        # The Moon set before 07:00 UTC on 2026-12-15.
        time = datetime(2026, 12, 15, 7, 0, tzinfo=timezone.utc)
        np.testing.assert_array_equal(
            random_sky.visible_tiles(time, moon_radius=30), random_sky.visible_tiles(time, moon_radius=0)
        )

    def test_sky_map(self) -> None:
        parameters = random_sky.random_parameters({"coverage": 0.5})
        cloud_field = random_sky.CloudField(1234, parameters, 0)
        clouds, visible = random_sky.sky_map(cloud_field.extinction(), MOON_UP, moon_radius=30)
        self.assertEqual(clouds.dtype, np.float32)
        self.assertEqual(clouds.shape, (NPIX,))
        np.testing.assert_array_equal(visible, random_sky.visible_tiles(MOON_UP, moon_radius=30))
        self.assertTrue(np.isnan(clouds[~visible]).all())
        self.assertTrue(np.isfinite(clouds[visible]).all())
        self.assertGreater((clouds[visible] > 0).mean(), 0.2)
        self.assertLess((clouds[visible] > 0).mean(), 0.8)

    def test_zenith_is_field_center(self) -> None:
        # The field's (0, 0) is the zenith, so a field that is bright only
        # there makes clouds only near the zenith.
        field = np.zeros(hp.nside2npix(random_sky.NSIDE))
        field[hp.query_disc(random_sky.NSIDE, hp.ang2vec(0, 0, lonlat=True), np.radians(10))] = 1
        time = datetime(2026, 12, 15, 4, 0, tzinfo=timezone.utc)
        clouds, visible = random_sky.sky_map(field, time, moon_radius=0)
        altitudes = self.altitudes(time)
        self.assertGreater(altitudes[clouds > 0.5].min(), 75)
        self.assertGreater((clouds > 0.5).sum(), 10)

    def test_camera_dropout(self) -> None:
        parameters = random_sky.random_parameters({"preset": "overcast"})
        extinction = random_sky.CloudField(1234, parameters, 0).extinction()
        time = datetime(2026, 12, 15, 4, 0, tzinfo=timezone.utc)
        clouds, visible = random_sky.sky_map(extinction, time, moon_radius=0)
        dropped, dropped_visible = random_sky.sky_map(extinction, time, moon_radius=0, dropped_cameras={"W"})
        # As in DREAM's map of 2025-06-24T10:52:52, without the W camera,
        # the 680 or so tiles only it sees have no data but are still
        # visible.
        np.testing.assert_array_equal(dropped_visible, visible)
        lost = visible & np.isnan(dropped)
        self.assertAlmostEqual(lost.sum(), 680, delta=40)
        _, azimuth = self.local(time)
        self.assertTrue(((azimuth[lost] > 200) & (azimuth[lost] < 340)).all())
        np.testing.assert_array_equal(dropped[~lost], clouds[~lost])

    def test_all_cameras_dropped(self) -> None:
        extinction = random_sky.CloudField(1234, random_sky.random_parameters({}), 0).extinction()
        time = datetime(2026, 12, 15, 4, 0, tzinfo=timezone.utc)
        clouds, visible = random_sky.sky_map(
            extinction, time, moon_radius=0, dropped_cameras=set(random_sky.CAMERA_OUTLINES)
        )
        self.assertTrue(visible.any())
        self.assertTrue(np.isnan(clouds).all())

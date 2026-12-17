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
from collections import Counter
from datetime import datetime, timedelta, timezone

from lsst.ts.dream.csc.mock import schedule


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


class ScheduleTestCase(unittest.TestCase):
    """Check the simulated schedule against real DREAM logs from
    2026-12-14 to 2026-12-16."""

    def test_frame_start_matches_log(self) -> None:
        # Seq 69005953 started at 08:46:26.525 UTC on 2026-12-16. The
        # schedule takes UT1 as UTC, which puts it about 0.1 s early.
        (start,) = schedule.frame_starts([69005953])
        self.assertAlmostEqual((start - utc("2026-12-16T08:46:26.525")).total_seconds(), 0, delta=0.2)

    def test_frame_grid_does_not_drift(self) -> None:
        seq = 69005953 + 365 * 13537  # about a year later
        start, following = schedule.frame_starts([seq, seq + 1])
        self.assertAlmostEqual((following - start).total_seconds(), schedule.FRAME_PERIOD, delta=0.01)
        self.assertIn(schedule.frame_at(start + timedelta(seconds=1)), (seq - 1, seq, seq + 1))

    def test_day_obs_turns_over_at_noon_utc(self) -> None:
        self.assertEqual(schedule.day_obs(utc("2026-12-15T11:59:59")), "20261214")
        self.assertEqual(schedule.day_obs(utc("2026-12-15T12:00:00")), "20261215")

    def test_dawn_with_dome_closed(self) -> None:
        announced = schedule.announcements(
            utc("2026-12-16T08:40:00"), utc("2026-12-16T09:00:00"), roof_open=False
        )
        frames = {(a.seq[0], a.type) for a in announced if a.kind == "image"}
        seqs = sorted(seq for seq, _ in frames)
        self.assertEqual((seqs[0], seqs[-1]), (69005953, 69006017))
        self.assertEqual(Counter(t for _, t in frames), {"dark": 22, "flat": 19, "bias": 21})
        self.assertFalse([a for a in announced if a.kind == "cloud"])

    def test_every_camera_publishes_every_frame(self) -> None:
        announced = schedule.announcements(utc("2026-12-15T00:35:00"), utc("2026-12-15T00:40:00"))
        cameras: dict[int, set[str]] = {}
        for a in announced:
            if a.kind == "image":
                cameras.setdefault(a.seq[0], set()).add(a.server)
        self.assertTrue(cameras)
        for seq, servers in cameras.items():
            self.assertEqual(servers, set(schedule.CAMERAS), f"seq {seq}")

    def test_night_starts_as_logged(self) -> None:
        announced = schedule.announcements(utc("2026-12-15T00:20:00"), utc("2026-12-15T00:33:00"))
        science = [a for a in announced if a.type == "science"]
        clouds = [a for a in announced if a.kind == "cloud"]
        self.assertEqual(min(a.seq[0] for a in science), 68987760)
        first_cloud = min(clouds, key=lambda a: a.time)
        self.assertEqual(first_cloud.seq, [68987760, 68987761, 68987762, 68987763])
        self.assertAlmostEqual((first_cloud.time - utc("2026-12-15T00:32:21")).total_seconds(), 0, delta=1)

    def test_dusk_calibrations(self) -> None:
        announced = schedule.announcements(
            utc("2026-12-15T23:00:00"), utc("2026-12-16T00:30:00"), roof_open=False
        )
        frames = {(a.seq[0], a.type) for a in announced}
        self.assertEqual(Counter(t for _, t in frames), {"bias": 20, "flat": 20, "dark": 20})

    def test_nothing_in_daytime(self) -> None:
        self.assertEqual(schedule.announcements(utc("2026-12-15T15:00:00"), utc("2026-12-15T15:10:00")), [])

    def test_roof_closed_means_no_science(self) -> None:
        announced = schedule.announcements(
            utc("2026-12-15T03:00:00"), utc("2026-12-15T03:10:00"), roof_open=False
        )
        self.assertEqual(announced, [])

    def test_polling_in_pieces_matches_one_window(self) -> None:
        begin, end = utc("2026-12-15T00:25:00"), utc("2026-12-15T00:40:00")
        whole = schedule.announcements(begin, end)
        pieces = []
        t = begin
        while t < end:
            pieces += schedule.announcements(t, t + timedelta(seconds=10))
            t += timedelta(seconds=10)
        key = lambda a: (a.time, a.filename)  # noqa: E731
        self.assertEqual(sorted(whole, key=key), sorted(pieces, key=key))
        self.assertEqual(len({a.filename for a in pieces}), len(pieces))

    def test_filenames(self) -> None:
        announced = schedule.announcements(utc("2026-12-15T00:31:00"), utc("2026-12-15T00:33:30"))
        names = {a.filename for a in announced}
        self.assertIn("/tmpdata/raw/20261214CPN/68987765CPN.fits", names)
        self.assertIn("/data/products/20261214/DREAM_clouds_2026-12-15T00:31:57_sys.hdf5", names)
        self.assertIn("/data/products/20261214/DREAM_clouds_2026-12-15T00:31:57_sys.fits.gz", names)

        dawn = schedule.announcements(utc("2026-12-16T08:40:00"), utc("2026-12-16T09:00:00"), roof_open=False)
        self.assertIn("/tmpdata/raw/20261215CPE/69005953CPEdark.fits", {a.filename for a in dawn})

    def test_cloud_filenames(self) -> None:
        start = utc("2026-12-15T00:31:41")
        end = start + timedelta(seconds=schedule.CLOUD_BLOCK * schedule.FRAME_PERIOD)
        self.assertEqual(
            schedule.cloud_filenames(start, end),
            [
                "/data/products/20261214/DREAM_clouds_2026-12-15T00:31:57_sys.fits.gz",
                "/data/products/20261214/DREAM_clouds_2026-12-15T00:31:57_sys.hdf5",
            ],
        )

    def test_night_science_frames(self) -> None:
        # The night of 2026-12-14 ran from seq 68987760 until the dome
        # started to close, 13 frames before the dawn calibrations at seq
        # 68992425.
        for time in (
            "2026-12-15T00:32:00",
            "2026-12-15T04:00:00",
            "2026-12-15T08:00:00",
            "2026-12-15T12:00:00",
        ):
            with self.subTest(time=time):
                frames = schedule.night_science_frames(utc(time))
                assert frames is not None
                self.assertEqual(frames.start, 68987760)
                self.assertEqual(frames.stop, 68992413)
        # Before the night starts, the most recent night is the one before.
        before = schedule.night_science_frames(utc("2026-12-15T00:20:00"))
        assert before is not None
        self.assertLess(before.stop, 68987760 - 3000)
        self.assertIsNone(schedule.night_science_frames(utc("2026-12-15T04:00:00"), roof_open=False))

    def test_is_night(self) -> None:
        self.assertTrue(schedule.is_night(utc("2026-12-15T04:00:00")))
        self.assertFalse(schedule.is_night(utc("2026-12-15T16:00:00")))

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

"""Timing of the data products that DREAM publishes.

The schedule follows real DREAM logs from 2026-12-14 to 2026-12-16:

* ``seq`` is a frame counter that advances every 6.4 sidereal seconds
  (`FRAME_PERIOD` of wall-clock time), whether or not DREAM is observing.
  Frames start on the same sidereal-time grid DREAM uses.
* Dusk: when the setting sun crosses `SUN_CALIBRATIONS`, the cameras take
  `N_BLANKS` blanks (never published), then 20 biases, 20 flats and 20 darks.
* Night: when the setting sun crosses `SUN_DOME` and the roof is open, the
  dome opens and every camera publishes a raw science frame on every frame.
  Each block of `CLOUD_BLOCK` frames with science data also yields a cloud
  map from server B, as a .fits.gz and .hdf5 pair named after the block's
  middle, announced `CLOUD_DEADLINE` seconds after the block ends.
* Dawn: when the rising sun crosses `SUN_DOME`, the dome closes and the
  cameras take darks, flats and biases, each for `CAL_WINDOW` seconds. Flats
  lose the first and last frames of their window to the LED timing.
* A raw frame is announced `RAW_LATENCY` seconds after it ends.

Nothing here needs data from off the mountain. Sidereal time comes from ERFA
with UT1 taken as UTC, and the sun's position from a low-precision formula,
so there is no IERS table to download.
"""

__all__ = [
    "CAMERAS",
    "CLOUD_BLOCK",
    "CLOUD_DEADLINE",
    "CLOUD_DIR",
    "CLOUD_SEQS",
    "FRAME_PERIOD",
    "Announcement",
    "announcements",
    "cloud_filenames",
    "day_obs",
    "frame_at",
    "frame_starts",
    "is_night",
    "night_science_frames",
]

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import erfa
import numpy as np

# Frame counter anchor: seq 68987760 started at this UTC time.
ANCHOR_SEQ = 68987760
ANCHOR_TIME = datetime(2026, 12, 15, 0, 31, 9, 239000, tzinfo=timezone.utc)
CADENCE = 6.4  # sidereal seconds per frame
FRAME_PERIOD = CADENCE * 23.9344696 / 24  # wall-clock seconds per frame
REFERENCE_LONGITUDE = -17.8780  # deg; DREAM's frame grid follows the LST here

SUN_CALIBRATIONS = 0.0  # setting sun altitude that starts dusk calibrations, deg
SUN_DOME = -10.0  # sun altitude that opens (setting) or closes (rising) the dome, deg
DOME_MOVE_TIME = 75.0  # seconds; frames taken while the dome moves are discarded

CAMERAS = ("N", "E", "S", "W", "C")

N_BLANKS = 100
DUSK_CALIBRATIONS = (("bias", 20), ("flat", 20), ("dark", 20))
DUSK_SWITCH_GAP = 1  # frames lost when switching calibration type

CAL_WINDOW = 20 * FRAME_PERIOD + 10  # seconds per dawn calibration type
DAWN_CALIBRATIONS = ("dark", "flat", "bias")
FLAT_LOST_FIRST = 1
FLAT_LOST_LAST = 2

CLOUD_BLOCK = 5  # frames per cloud map
CLOUD_SEQS = 4  # frame numbers listed in a cloud product
CLOUD_DIR = "/data/products"
CLOUD_SUFFIXES = (".fits.gz", ".hdf5")
CLOUD_DEADLINE = 40.0  # seconds after the block ends

RAW_LATENCY = 3.0  # seconds from frame end to announcement

# Look back far enough to see the start of the dusk sequence.
LOOKBACK = timedelta(minutes=40)
# Look back, and ahead, far enough to see the start, and end, of the night.
NIGHT_LOOKBACK = timedelta(hours=16)

SITE_LATITUDE = -30.2446  # deg
SITE_LONGITUDE = -70.7494  # deg

UNIX_EPOCH_JD = 2440587.5
TT_MINUS_UTC = 69.184  # seconds: TAI-UTC of 37 s plus TT-TAI of 32.184 s
J2000_JD = 2451545.0


@dataclass(frozen=True)
class Announcement:
    """A data product and the time DREAM first offers it.

    Attributes
    ----------
    time : `datetime.datetime`
        UTC time from which DREAM includes the product in its response to
        ``getNewDataProducts``.
    kind : `str`
        ``"image"`` for a raw frame or ``"cloud"`` for a cloud map.
    type : `str`
        ``"science"``, ``"dark"``, ``"flat"`` or ``"bias"`` for a raw frame,
        ``"sys"`` for a cloud map.
    seq : `list` [`int`]
        Frame numbers the product covers.
    server : `str`
        Server that holds the file: the camera (N, E, S, W or C) for a raw
        frame, B for a cloud map.
    filename : `str`
        Path of the file on the server.
    start, end : `datetime.datetime`
        UTC start and end of the data in the product.
    """

    time: datetime
    kind: str
    type: str
    seq: list[int]
    server: str
    filename: str
    start: datetime
    end: datetime


def frame_starts(seqs: Sequence[int] | np.ndarray) -> list[datetime]:
    """Compute the start times of frames.

    DREAM starts a frame whenever the apparent local sidereal time at
    `REFERENCE_LONGITUDE` passes a whole multiple of `CADENCE`. Each start is
    first estimated from `ANCHOR_SEQ` and `ANCHOR_TIME`, then moved onto that
    grid, so the result does not drift however far ``seqs`` are from the
    anchor.

    Parameters
    ----------
    seqs : `collections.abc.Sequence` [`int`] or `numpy.ndarray`
        Frame numbers.

    Returns
    -------
    starts : `list` [`datetime.datetime`]
        UTC start time of each frame, in the order of ``seqs``.
    """
    offsets = (np.asarray(seqs) - ANCHOR_SEQ) * FRAME_PERIOD
    approx = np.datetime64(ANCHOR_TIME.replace(tzinfo=None)) + (offsets * 1e6).astype("timedelta64[us]")
    lst = apparent_sidereal_time(approx.astype("datetime64[us]").astype(np.int64) / 1e6, REFERENCE_LONGITUDE)
    fraction = (lst * 3600 / CADENCE) % 1
    correction = np.where(fraction < 0.5, fraction, fraction - 1) * FRAME_PERIOD
    exact = approx - (correction * 1e6).astype("timedelta64[us]")
    return [t.astype(datetime).replace(tzinfo=timezone.utc) for t in exact]


def frame_at(time: datetime) -> int:
    """Find the frame in progress at a time, to within one frame.

    Parameters
    ----------
    time : `datetime.datetime`
        A UTC time.

    Returns
    -------
    seq : `int`
        Number of the frame that started at or just before ``time``. This uses
        `FRAME_PERIOD` without the sidereal-time correction, so it can be off
        by one; it is meant for choosing which frames to consider.
    """
    return ANCHOR_SEQ + math.floor((time - ANCHOR_TIME).total_seconds() / FRAME_PERIOD)


def day_obs(time: datetime) -> str:
    """Compute the Rubin day-obs for a time.

    Parameters
    ----------
    time : `datetime.datetime`
        A UTC time.

    Returns
    -------
    day_obs : `str`
        The date, as YYYYMMDD, of the UTC time 12 hours earlier. The day-obs
        turns over at noon UTC, so a whole night has a single day-obs.
    """
    return (time - timedelta(hours=12)).strftime("%Y%m%d")


def apparent_sidereal_time(unix_times: np.ndarray, longitude: float) -> np.ndarray:
    """Compute the apparent local sidereal time.

    UT1 is taken to be UTC. They differ by less than a second, which moves
    the result by less than a second.

    Parameters
    ----------
    unix_times : `numpy.ndarray`
        UTC times, as seconds since the Unix epoch.
    longitude : `float`
        East longitude, in degrees.

    Returns
    -------
    lst : `numpy.ndarray`
        Apparent local sidereal time, in hours, from 0 to 24.
    """
    days = np.asarray(unix_times) / 86400
    gast = erfa.gst06a(UNIX_EPOCH_JD, days, UNIX_EPOCH_JD, days + TT_MINUS_UTC / 86400)
    return (np.degrees(gast) + longitude) / 15 % 24


def sun_altitudes(times: list[datetime]) -> np.ndarray:
    """Compute the altitude of the sun at DREAM's site.

    This uses the Astronomical Almanac's low-precision formula for the sun's
    position, which is good to about 0.01 deg, and ignores refraction.

    Parameters
    ----------
    times : `list` [`datetime.datetime`]
        UTC times, normally frame start times.

    Returns
    -------
    altitudes : `numpy.ndarray`
        Altitude of the sun's center at each time, in degrees.
    """
    unix_times = np.array([time.timestamp() for time in times])
    n = unix_times / 86400 + UNIX_EPOCH_JD - J2000_JD
    mean_longitude = np.radians(280.460 + 0.9856474 * n)
    mean_anomaly = np.radians(357.528 + 0.9856003 * n)
    ecliptic_longitude = (
        mean_longitude
        + np.radians(1.915) * np.sin(mean_anomaly)
        + np.radians(0.020) * np.sin(2 * mean_anomaly)
    )
    obliquity = np.radians(23.439 - 0.0000004 * n)
    right_ascension = np.arctan2(np.cos(obliquity) * np.sin(ecliptic_longitude), np.cos(ecliptic_longitude))
    declination = np.arcsin(np.sin(obliquity) * np.sin(ecliptic_longitude))

    hour_angle = np.radians(apparent_sidereal_time(unix_times, SITE_LONGITUDE) * 15) - right_ascension
    latitude = np.radians(SITE_LATITUDE)
    return np.degrees(
        np.arcsin(
            np.sin(latitude) * np.sin(declination)
            + np.cos(latitude) * np.cos(declination) * np.cos(hour_angle)
        )
    )


def frame_types(seqs: np.ndarray, alt: np.ndarray, roof_open: bool) -> dict[int, str]:
    """Decide which frames DREAM publishes, and as what.

    The schedule is:

    * Dusk: from the first frame after the setting sun crosses
      `SUN_CALIBRATIONS`, `N_BLANKS` unpublished blanks, then the calibrations
      in `DUSK_CALIBRATIONS`, with `DUSK_SWITCH_GAP` frames lost at each
      switch.
    * Night: while the sun is below `SUN_DOME` and the roof is open, every
      frame is a science frame, except those within `DOME_MOVE_TIME` of the
      sun setting past `SUN_DOME`, while the dome opens.
    * Dawn: once the rising sun crosses `SUN_DOME` and the dome has had
      `DOME_MOVE_TIME` to close (if it was open), each type in
      `DAWN_CALIBRATIONS` for `CAL_WINDOW` seconds. Flats lose
      `FLAT_LOST_FIRST` frames at the start and `FLAT_LOST_LAST` at the end.

    Parameters
    ----------
    seqs : `numpy.ndarray`
        Consecutive frame numbers to consider. Events are only found inside
        this range, although calibration blocks they start can extend past it.
    alt : `numpy.ndarray`
        Altitude of the sun, in degrees, at the start of each frame in
        ``seqs``.
    roof_open : `bool`
        Whether the dome opens at night. If not, there are no science frames,
        but the calibrations still happen.

    Returns
    -------
    types : `dict` [`int`, `str`]
        Type of each published frame (``"science"``, ``"dark"``, ``"flat"``
        or ``"bias"``) by frame number. Every camera publishes each of these
        frames. Frames that are not published are absent.
    """
    types: dict[int, str] = {}
    dome_frames = math.ceil(DOME_MOVE_TIME / FRAME_PERIOD)

    for i in range(1, len(seqs)):
        seq = int(seqs[i])

        # Dusk calibrations, counted from the frame after the sun sets
        # below the SUN_CALIBRATIONS threshold.
        if alt[i - 1] >= SUN_CALIBRATIONS > alt[i]:
            next_seq = seq + N_BLANKS
            for cal_type, count in DUSK_CALIBRATIONS:
                for cal_seq in range(next_seq, next_seq + count):
                    types[cal_seq] = cal_type
                next_seq += count + DUSK_SWITCH_GAP

        # Science, from when the dome has finished opening until it starts
        # closing.
        if roof_open and alt[i] < SUN_DOME:
            setting_crossing = next(
                (j for j in range(i, max(i - dome_frames, 0), -1) if alt[j - 1] >= SUN_DOME > alt[j]),
                None,
            )
            if setting_crossing is None or i - setting_crossing >= dome_frames:
                types.setdefault(seq, "science")

        # Dawn calibrations, by time, once the dome has closed.
        if alt[i - 1] < SUN_DOME <= alt[i]:
            first = seq + (dome_frames if roof_open else 0)
            n_frames = math.ceil(len(DAWN_CALIBRATIONS) * CAL_WINDOW / FRAME_PERIOD)
            for offset in range(n_frames):
                window = int(offset * FRAME_PERIOD // CAL_WINDOW)
                types[first + offset] = DAWN_CALIBRATIONS[window]
            flats = sorted(s for s in types if s >= first and types[s] == "flat")
            for lost in flats[:FLAT_LOST_FIRST] + flats[len(flats) - FLAT_LOST_LAST :]:
                del types[lost]

    return types


def announcements(begin: datetime, end: datetime, roof_open: bool = True) -> list[Announcement]:
    """List the data products DREAM offers during a time interval.

    Each raw frame from `frame_types` is published by every camera in
    `CAMERAS` and offered `RAW_LATENCY` seconds after the frame ends. Every
    block of `CLOUD_BLOCK` frames that has science frames also yields a cloud
    map from server B, as one product per suffix in `CLOUD_SUFFIXES`, offered
    `CLOUD_DEADLINE` seconds after the block ends.

    Parameters
    ----------
    begin : `datetime.datetime`
        UTC start of the interval, exclusive.
    end : `datetime.datetime`
        UTC end of the interval, inclusive.
    roof_open : `bool`
        Whether the dome opens at night. If not, there are no science frames
        or cloud maps. Defaults to `True`.

    Returns
    -------
    announcements : `list` [`Announcement`]
        The products first offered during the interval, in order of time.
    """
    seqs = np.arange(frame_at(begin - LOOKBACK), frame_at(end) + 2)
    # Cloud blocks can start before the first frame looked at, and calibration
    # blocks can run past the last one.
    extended = np.arange(seqs[0] - CLOUD_BLOCK, seqs[-1] + N_BLANKS + 100)
    start_of = dict(zip(extended.tolist(), frame_starts(extended)))
    alt = sun_altitudes([start_of[int(s)] for s in seqs])
    types = frame_types(seqs, alt, roof_open)

    announced: list[Announcement] = []

    for seq, frame_type in types.items():
        start, frame_end = start_of[seq], start_of[seq + 1]
        time = frame_end + timedelta(seconds=RAW_LATENCY)
        if not begin < time <= end:
            continue
        tag = "" if frame_type == "science" else frame_type
        for camera in CAMERAS:
            filename = f"/tmpdata/raw/{day_obs(start)}CP{camera}/{seq}CP{camera}{tag}.fits"
            announced.append(
                Announcement(time, "image", frame_type, [seq], camera, filename, start, frame_end)
            )

    blocks = sorted({seq // CLOUD_BLOCK * CLOUD_BLOCK for seq, t in types.items() if t == "science"})
    for block in blocks:
        start, block_end = start_of[block], start_of[block + CLOUD_BLOCK]
        time = block_end + timedelta(seconds=CLOUD_DEADLINE)
        if not begin < time <= end:
            continue
        cloud_seqs = list(range(block, block + CLOUD_SEQS))
        for filename in cloud_filenames(start, block_end):
            announced.append(Announcement(time, "cloud", "sys", cloud_seqs, "B", filename, start, block_end))

    return sorted(announced, key=lambda a: a.time)


def cloud_filenames(start: datetime, end: datetime) -> list[str]:
    """Name the files of a cloud map.

    Parameters
    ----------
    start, end : `datetime.datetime`
        UTC start and end of the block of frames the map combines.

    Returns
    -------
    filenames : `list` [`str`]
        Path of each file on server B, one per suffix in `CLOUD_SUFFIXES`.
        The name gives the middle of the block, to the nearest second.
    """
    middle = start + (end - start) / 2
    name = f"DREAM_clouds_{(middle + timedelta(microseconds=500000)).strftime('%Y-%m-%dT%H:%M:%S')}_sys"
    return [f"{CLOUD_DIR}/{day_obs(start)}/{name}{suffix}" for suffix in CLOUD_SUFFIXES]


def night_science_frames(time: datetime, roof_open: bool = True) -> range | None:
    """Find the science frames of the most recent night.

    Parameters
    ----------
    time : `datetime.datetime`
        A UTC time.
    roof_open : `bool`
        Whether the dome opens at night. Defaults to `True`.

    Returns
    -------
    frames : `range` | `None`
        The science frames of the night in progress at ``time``, or of the
        last night to end within `NIGHT_LOOKBACK` of it. `None` if there is
        no such night.
    """
    now = frame_at(time)
    seqs = np.arange(frame_at(time - NIGHT_LOOKBACK), frame_at(time + NIGHT_LOOKBACK))
    alt = sun_altitudes(frame_starts(seqs))
    types = frame_types(seqs, alt, roof_open)
    science = {seq for seq, frame_type in types.items() if frame_type == "science"}
    started = [seq for seq in science if seq <= now]
    if not started:
        return None
    first = last = max(started)
    while first - 1 in science:
        first -= 1
    while last + 1 in science:
        last += 1
    return range(first, last + 1)


def is_night(time: datetime) -> bool:
    """Decide whether DREAM's dome can be open at a time.

    Parameters
    ----------
    time : `datetime.datetime`
        A UTC time.

    Returns
    -------
    night : `bool`
        Whether the sun is below `SUN_DOME`.
    """
    return bool(sun_altitudes([time])[0] < SUN_DOME)

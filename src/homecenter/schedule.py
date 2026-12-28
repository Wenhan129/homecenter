"""When the heartbeat runs and when the daily brief is published.

The heartbeat speeds up when something happens and slows down when nothing
does: one minute after any activity, then doubling on each quiet beat up to
15 minutes in the day and an hour at night. The brief is published once a
day from 7:00; a computer that slept through 7:00 publishes when it wakes.
All times are in the configured timezone.
"""

from __future__ import annotations

from datetime import datetime, time

FASTEST = 60  # seconds
DAY_CAP = 15 * 60
NIGHT_CAP = 60 * 60
NIGHT_STARTS, NIGHT_ENDS = 23, 7  # hours
BRIEF_AT = time(7, 0)


def is_night(now: datetime) -> bool:
    return now.hour >= NIGHT_STARTS or now.hour < NIGHT_ENDS


def next_interval(previous: float | None, *, active: bool, now: datetime) -> float:
    """Seconds until the next beat. `active`: this beat passed on a change, published
    the brief, saw a new thing come in, or has writes waiting to be retried."""
    if active or previous is None:
        return FASTEST
    cap = NIGHT_CAP if is_night(now) else DAY_CAP
    return min(previous * 2, cap)


def brief_due(now: datetime, *, published_today: bool) -> bool:
    return not published_today and now.time() >= BRIEF_AT

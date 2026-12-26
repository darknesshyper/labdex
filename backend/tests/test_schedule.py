"""Restarts must not postpone the scheduled scan."""

from datetime import timedelta

import pytest

from app.core.schedule import AFTER_START, Schedule
from app.models import Scan, now


@pytest.fixture
def next_run(session):
    schedules = []

    def start(hours: float, *scanned_ago: timedelta):
        for ago in scanned_ago:
            session.add(Scan(status="ok", started_at=now() - ago))
        session.commit()
        schedules.append(Schedule(lambda: None, hours))
        schedules[-1].start(session)
        at = schedules[-1].next_run()
        return at and at - now()

    yield start
    for schedule in schedules:
        schedule.stop()


def about(expected: timedelta):
    return pytest.approx(expected.total_seconds(), abs=30)


def test_start_continues_the_interval_of_the_last_scan(next_run):
    left = next_run(24, timedelta(hours=40), timedelta(hours=20))
    assert left.total_seconds() == about(timedelta(hours=4))


def test_overdue_scan_runs_soon_after_the_start(next_run):
    assert next_run(24, timedelta(days=3)).total_seconds() == about(AFTER_START)


def test_first_start_waits_one_interval(next_run):
    assert next_run(6).total_seconds() == about(timedelta(hours=6))


def test_scan_time_in_the_future_does_not_stop_the_schedule(next_run):
    assert next_run(6, timedelta(days=-300)).total_seconds() == about(timedelta(hours=6))


def test_schedule_that_is_off_stays_off(next_run):
    assert next_run(0, timedelta(days=3)) is None

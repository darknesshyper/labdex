"""Scheduled scans. The interval comes from the UI (stored in the database) or, until it is
changed there, from LABDEX_SCAN_INTERVAL_HOURS."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from sqlmodel import Session

from app.models import Setting

INTERVAL_KEY = "scan_interval_hours"
JOB_ID = "scan"
MAX_HOURS = 24 * 30
MIN_HOURS = 5 / 60  # every scan reads every source; more often only adds load


class Schedule:
    def __init__(self, job: Callable[[], None], default_hours: float):
        self.job = job
        self.default_hours = default_hours
        self.scheduler = BackgroundScheduler()

    def interval(self, session: Session) -> float:
        row = session.get(Setting, INTERVAL_KEY)
        return float(row.value) if row else self.default_hours

    def start(self, session: Session) -> None:
        self.scheduler.start()
        self._apply(self.interval(session))

    def stop(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def set_interval(self, session: Session, hours: float) -> None:
        if not (hours == 0 or MIN_HOURS <= hours <= MAX_HOURS):
            raise ValueError(
                f"The interval must be 0 (off) or between 5 minutes and {MAX_HOURS} hours"
            )
        row = session.get(Setting, INTERVAL_KEY) or Setting(key=INTERVAL_KEY, value="")
        row.value = str(hours)
        session.add(row)
        session.commit()
        self._apply(hours)

    def run_now(self) -> None:
        """One extra run in the background; the interval stays as it is."""
        # No grace time: a busy server may start it late, but must not drop it.
        self.scheduler.add_job(
            self.job, id="scan-now", replace_existing=True, misfire_grace_time=None
        )

    def reload(self, session: Session) -> None:
        """Take over the stored interval after the database was replaced."""
        self._apply(self.interval(session))

    def next_run(self) -> datetime | None:
        job = self.scheduler.get_job(JOB_ID) if self.scheduler.running else None
        return job.next_run_time if job else None

    def _apply(self, hours: float) -> None:
        if self.scheduler.get_job(JOB_ID):
            self.scheduler.remove_job(JOB_ID)
        if hours > 0:
            self.scheduler.add_job(
                self.job, "interval", hours=hours, id=JOB_ID, max_instances=1, coalesce=True
            )

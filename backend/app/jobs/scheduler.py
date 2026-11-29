"""Periodic refresh scheduler (APScheduler, in-process).

Refreshes public stats snapshots for tracked videos so engagement change is
measurable over time. Data freshness is therefore "as of the last refresh" —
never claimed to be real-time.
"""
from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler

from app.core.config import settings

logger = logging.getLogger(__name__)
_scheduler: BackgroundScheduler | None = None


def _refresh_all_workspaces() -> None:
    try:
        from app.core.db import SessionLocal
        from app.services.research import refresh_workspace_videos

        with SessionLocal() as db:
            refreshed = refresh_workspace_videos(db)
            logger.info("scheduled refresh: %s videos updated", refreshed)
    except Exception:
        logger.exception("scheduled refresh failed")


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    if not (settings.REFRESH_ENABLED or settings.PUBLISHER_ENABLED):
        return
    _scheduler = BackgroundScheduler(daemon=True)
    if settings.REFRESH_ENABLED:
        _scheduler.add_job(
            _refresh_all_workspaces, "interval",
            minutes=max(15, settings.REFRESH_INTERVAL_MINUTES),
            id="stats-refresh", replace_existing=True,
        )
    if settings.PUBLISHER_ENABLED:
        from app.publishing.worker import poll_due_posts

        _scheduler.add_job(
            poll_due_posts, "interval",
            seconds=max(10, settings.PUBLISHER_POLL_SECONDS),
            id="youtube-publisher", replace_existing=True,
            max_instances=1, coalesce=True,
        )
    _scheduler.start()
    logger.info("scheduler started (refresh=%s, publisher=%s)",
                settings.REFRESH_ENABLED, settings.PUBLISHER_ENABLED)


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None

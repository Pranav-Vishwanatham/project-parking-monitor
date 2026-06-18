"""
Background capture scheduler using APScheduler.

A single interval job runs every INTERVAL_MINUTES minutes:
  capture frame → Gemini analysis → SQLite insert

The scheduler is started during FastAPI lifespan and stopped on shutdown.
An immediate first run fires at startup so the UI is never empty on first load.

Design notes:
  - max_instances=1 prevents a slow cycle from stacking with the next one.
  - All exceptions inside _run_capture_cycle are caught so APScheduler never
    kills the job on a transient error (stream offline, API timeout, etc.).
  - Module-level _last_run_at / _last_error are shared with the health endpoint.
"""

import logging
from datetime import datetime, timezone
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from .capture import capture_frame, save_snapshot
from .config import settings
from .db import insert_reading
from .detector import analyze_frame

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Module-level state exposed to the /api/health endpoint
# ---------------------------------------------------------------------------
_scheduler: Optional[BackgroundScheduler] = None
_last_run_at: Optional[datetime] = None
_last_error: Optional[str] = None

_MAIN_JOB_ID = "parking_capture"


def _run_capture_cycle():
    """
    One end-to-end capture-analyse-store cycle.  Called by APScheduler on
    every interval tick and also once immediately at startup.
    """
    global _last_run_at, _last_error

    stream_url = settings.stream_url
    if not stream_url:
        _last_error = "STREAM_URL is not configured — set it via POST /api/config or .env."
        logger.warning(_last_error)
        return

    _last_run_at = datetime.now(timezone.utc)
    logger.info("=== Capture cycle started at %s ===", _last_run_at.isoformat())

    # 1 — Extract one frame from the live stream
    image_bytes = capture_frame(stream_url)
    if image_bytes is None:
        _last_error = "Frame capture failed (stream offline or ffmpeg error)."
        logger.error(_last_error)
        return

    # 2 — Save JPEG to disk and get back the relative path for the DB row
    snapshot_path = save_snapshot(image_bytes)

    # 3 — Send frame to Gemini for parking analysis
    result = analyze_frame(image_bytes)
    if result is None:
        _last_error = "Gemini returned no usable result for this frame."
        logger.error(_last_error)
        return

    # 4 — Persist the reading to SQLite
    try:
        row_id = insert_reading(
            captured_at=_last_run_at,
            total_spaces=result.total_spaces,
            occupied_spaces=result.occupied_spaces,
            available_spaces=result.available_spaces,
            occupancy=result.occupancy,
            snapshot_path=snapshot_path,
            confidence=result.confidence,
            raw_json=result.raw_response,
        )
        _last_error = None  # clear previous error on a successful cycle
        logger.info(
            "Reading #%d stored. Available: %d / %d. %s",
            row_id, result.available_spaces, result.total_spaces,
            result.notes or "",
        )
    except Exception as exc:
        _last_error = f"SQLite write failed: {exc}"
        logger.error(_last_error)


def start_scheduler():
    """
    Create and start the APScheduler BackgroundScheduler.

    Two jobs are registered:
      1. The recurring interval job (every INTERVAL_MINUTES).
      2. A one-shot immediate job so the UI has data right after startup
         without waiting for the first interval to elapse.
    """
    global _scheduler

    _scheduler = BackgroundScheduler(timezone="UTC")

    # Recurring job — fires every INTERVAL_MINUTES
    _scheduler.add_job(
        _run_capture_cycle,
        trigger=IntervalTrigger(minutes=settings.interval_minutes),
        id=_MAIN_JOB_ID,
        name="Parking capture & analysis",
        replace_existing=True,
        max_instances=1,
    )

    _scheduler.start()
    logger.info(
        "Scheduler started. Interval: %d min.", settings.interval_minutes
    )

    # Immediate one-shot run at startup (no trigger = runs once right away)
    _scheduler.add_job(
        _run_capture_cycle,
        id="parking_capture_initial",
        name="Startup capture",
        max_instances=1,
    )
    logger.info("Initial capture job queued.")


def stop_scheduler():
    """Gracefully shut down the scheduler on application exit."""
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped.")


def reschedule(interval_minutes: int):
    """
    Update the recurring capture interval at runtime without restarting the app.
    Called by the POST /api/config route when INTERVAL_MINUTES is changed.
    """
    global _scheduler
    if _scheduler is None or not _scheduler.running:
        raise RuntimeError("Scheduler is not running; cannot reschedule.")

    _scheduler.reschedule_job(
        job_id=_MAIN_JOB_ID,
        trigger=IntervalTrigger(minutes=interval_minutes),
    )
    logger.info("Rescheduled to %d-minute intervals.", interval_minutes)


def scheduler_status() -> dict:
    """Return a dict of scheduler health fields for the /api/health endpoint."""
    return {
        "scheduler_running": (_scheduler is not None and _scheduler.running),
        "last_run_at": _last_run_at,
        "last_error": _last_error,
    }

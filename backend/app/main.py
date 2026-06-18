"""
FastAPI application — routes, CORS, static files, and lifespan management.

Endpoints:
  GET  /api/current           — latest parking counts + snapshot URL
  GET  /api/snapshot/latest   — the most recent captured JPEG (file response)
  GET  /api/timeline          — historical chart data (?range=days|weeks|months)
  GET  /api/config            — current stream URL and interval settings
  POST /api/config            — update stream URL or capture interval at runtime
  GET  /api/health            — scheduler status and error log
  GET  /docs                  — interactive Swagger UI (auto-generated)
"""

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import init_db, latest_reading, readings_in_range, total_reading_count
from .scheduler import reschedule, scheduler_status, start_scheduler, stop_scheduler
from .schemas import (
    ConfigResponse,
    ConfigUpdate,
    CurrentStatus,
    HealthResponse,
    TimelinePoint,
    TimelineResponse,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lifespan: initialise DB and start/stop the scheduler around the app's life.
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Run startup tasks before yielding, then cleanup tasks on shutdown."""
    # Startup
    init_db()
    start_scheduler()
    yield
    # Shutdown
    stop_scheduler()


# ---------------------------------------------------------------------------
# App instance
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Parking Availability Monitor",
    description=(
        "Monitors a YouTube live stream every N minutes, uses Gemini 2.5 Flash "
        "to count available and occupied parking spaces, and exposes the results "
        "through a REST API for the React frontend."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

# Allow the React dev server origins to call the API without CORS preflight errors.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",   # Create React App default
        "http://localhost:5173",   # Vite default
        "http://localhost:5174",   # Vite fallback port
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve captured snapshot images as static files at /static/snapshots/<name>
_snapshot_dir = Path(settings.snapshot_dir)
_snapshot_dir.mkdir(parents=True, exist_ok=True)
app.mount(
    "/static/snapshots",
    StaticFiles(directory=str(_snapshot_dir)),
    name="snapshots",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _snapshot_url(snapshot_path: Optional[str]) -> Optional[str]:
    """Convert DB-stored relative path 'snapshots/foo.jpg' to a full HTTP path."""
    if not snapshot_path:
        return None
    filename = Path(snapshot_path).name
    return f"/static/snapshots/{filename}"


# ---------------------------------------------------------------------------
# Routes — Parking data
# ---------------------------------------------------------------------------

@app.get(
    "/api/current",
    response_model=CurrentStatus,
    tags=["Parking"],
    summary="Latest parking snapshot",
)
def get_current():
    """
    Return the most recent parking counts, occupancy percentage, captured
    timestamp, and a URL to the corresponding snapshot image.
    """
    row = latest_reading()
    if row is None:
        # No data yet — scheduler may still be on its first run
        return CurrentStatus(
            available_spaces=0,
            occupied_spaces=0,
            total_spaces=0,
            occupancy=0.0,
            message=(
                "No readings yet. The initial capture cycle may still be running. "
                "Check GET /api/health for scheduler status."
            ),
        )

    return CurrentStatus(
        available_spaces=row["available_spaces"],
        occupied_spaces=row["occupied_spaces"],
        total_spaces=row["total_spaces"],
        occupancy=row["occupancy"],
        captured_at=row["captured_at"],
        snapshot_url=_snapshot_url(row["snapshot_path"]),
        confidence=row["confidence"],
    )


@app.get(
    "/api/snapshot/latest",
    tags=["Parking"],
    summary="Most recent snapshot image",
)
def get_latest_snapshot():
    """
    Return the most recently captured parking lot JPEG directly.
    'latest.jpg' is overwritten by every capture cycle.
    """
    latest_path = _snapshot_dir / "latest.jpg"
    if not latest_path.exists():
        raise HTTPException(status_code=404, detail="No snapshot has been captured yet.")
    return FileResponse(str(latest_path), media_type="image/jpeg")


@app.get(
    "/api/timeline",
    response_model=TimelineResponse,
    tags=["Parking"],
    summary="Historical availability chart data",
)
def get_timeline(
    range: str = Query(
        default="days",
        description=(
            "Time range for the chart. "
            "'days' = last 7 days (raw readings), "
            "'weeks' = last 4 weeks (hourly averages), "
            "'months' = last 6 months (daily averages)."
        ),
    ),
):
    """
    Return time-series data for the availability timeline chart.

    - **days**: all readings from the last 7 days (15-min resolution).
    - **weeks**: hourly averages for the last 4 weeks.
    - **months**: daily averages for the last 6 months.
    """
    valid_ranges = {"days", "weeks", "months"}
    if range not in valid_ranges:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid range '{range}'. Must be one of: {sorted(valid_ranges)}.",
        )

    rows = readings_in_range(range)

    points = [
        TimelinePoint(
            time=row["time_bucket"],
            available_spaces=row["available_spaces"],
            occupied_spaces=row["occupied_spaces"],
            total_spaces=row["total_spaces"],
            occupancy=row["occupancy"],
        )
        for row in rows
    ]

    return TimelineResponse(range=range, points=points, total_readings=len(points))


# ---------------------------------------------------------------------------
# Routes — Configuration
# ---------------------------------------------------------------------------

@app.get(
    "/api/config",
    response_model=ConfigResponse,
    tags=["Config"],
    summary="View current configuration",
)
def get_config():
    """Return the active stream URL, capture interval, and Gemini model name."""
    return ConfigResponse(
        stream_url=settings.stream_url,
        interval_minutes=settings.interval_minutes,
        model_name=settings.model_name,
    )


@app.post(
    "/api/config",
    response_model=ConfigResponse,
    tags=["Config"],
    summary="Update stream URL or capture interval",
)
def update_config(body: ConfigUpdate):
    """
    Update the stream URL and/or capture interval at runtime.

    Changes take effect immediately:
    - stream_url: used on the next scheduled capture cycle.
    - interval_minutes: reschedules the APScheduler job without restart.

    Note: these changes are in-memory only; restart will restore .env values.
    """
    if body.stream_url is not None:
        settings.stream_url = body.stream_url
        logger.info("Stream URL updated to: %s", body.stream_url)

    if body.interval_minutes is not None:
        if body.interval_minutes < 1:
            raise HTTPException(
                status_code=400, detail="interval_minutes must be at least 1."
            )
        settings.interval_minutes = body.interval_minutes
        reschedule(body.interval_minutes)
        logger.info("Capture interval updated to %d min.", body.interval_minutes)

    return ConfigResponse(
        stream_url=settings.stream_url,
        interval_minutes=settings.interval_minutes,
        model_name=settings.model_name,
    )


# ---------------------------------------------------------------------------
# Routes — System health
# ---------------------------------------------------------------------------

@app.get(
    "/api/health",
    response_model=HealthResponse,
    tags=["System"],
    summary="Scheduler and system health",
)
def get_health():
    """
    Return scheduler status, last successful run time, last error (if any),
    and the total number of readings stored in SQLite.
    Useful for debugging and for the frontend to show a connectivity indicator.
    """
    status = scheduler_status()
    count = total_reading_count()

    overall = "ok" if (status["scheduler_running"] and not status["last_error"]) else "degraded"

    return HealthResponse(
        status=overall,
        scheduler_running=status["scheduler_running"],
        last_run_at=status["last_run_at"],
        last_error=status["last_error"],
        total_readings=count,
        interval_minutes=settings.interval_minutes,
    )

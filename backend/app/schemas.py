"""
Pydantic response/request models for all FastAPI endpoints.
These define the JSON shape the React frontend receives.
"""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel


# ---------------------------------------------------------------------------
# Parking data models
# ---------------------------------------------------------------------------

class CurrentStatus(BaseModel):
    """
    The latest parking snapshot returned by GET /api/current.
    All counts are what Gemini inferred from the most recent frame.
    """
    available_spaces: int
    occupied_spaces: int
    total_spaces: int
    occupancy: float            # ratio 0.0–1.0 (e.g. 0.75 = 75% full)
    captured_at: Optional[datetime] = None
    snapshot_url: Optional[str] = None  # relative URL served as a static file
    confidence: Optional[float] = None  # Gemini's self-reported confidence
    message: Optional[str] = None       # informational note (e.g. "No data yet")


class TimelinePoint(BaseModel):
    """
    A single data point in the historical timeline returned by GET /api/timeline.
    For 'days' range these are raw readings; for 'weeks'/'months' they are averages.
    """
    time: datetime
    available_spaces: float
    occupied_spaces: float
    total_spaces: float
    occupancy: float            # average occupancy ratio for this bucket


class TimelineResponse(BaseModel):
    """Response envelope for GET /api/timeline."""
    range: str                  # "days" | "weeks" | "months"
    points: List[TimelinePoint]
    total_readings: int         # number of data points in this response


# ---------------------------------------------------------------------------
# Configuration models
# ---------------------------------------------------------------------------

class ConfigResponse(BaseModel):
    """Current runtime configuration returned by GET /api/config."""
    stream_url: str
    interval_minutes: int
    model_name: str


class ConfigUpdate(BaseModel):
    """
    Payload for POST /api/config.
    Both fields are optional — send only the ones you want to change.
    """
    stream_url: Optional[str] = None
    interval_minutes: Optional[int] = None


# ---------------------------------------------------------------------------
# System health model
# ---------------------------------------------------------------------------

class HealthResponse(BaseModel):
    """Scheduler and system health returned by GET /api/health."""
    status: str                         # "ok" | "degraded"
    scheduler_running: bool
    last_run_at: Optional[datetime] = None
    last_error: Optional[str] = None    # most recent error message, if any
    total_readings: int                 # total rows in the readings table
    interval_minutes: int

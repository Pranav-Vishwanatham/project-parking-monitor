"""
Application configuration loaded from environment variables / .env file.
All settings have sensible defaults except GEMINI_API_KEY and STREAM_URL,
which must be provided before the app can run.
"""

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

# Project root is one level above this file (backend/)
BASE_DIR = Path(__file__).parent.parent


class Settings(BaseSettings):
    # --- Required secrets -------------------------------------------------

    # Gemini API key from Google AI Studio (aistudio.google.com)
    gemini_api_key: str

    # Full YouTube live stream URL to monitor
    stream_url: str = ""

    # --- Tunable parameters -----------------------------------------------

    # How often to capture and analyze a frame (minutes)
    interval_minutes: int = 15

    # Gemini model used for vision analysis
    model_name: str = "gemini-2.5-flash"

    # --- Storage paths ----------------------------------------------------

    # Absolute path to the SQLite database file
    db_path: str = str(BASE_DIR / "data" / "parking.db")

    # Directory where captured JPEG snapshots are persisted
    snapshot_dir: str = str(BASE_DIR / "data" / "snapshots")

    # Number of snapshot files to keep on disk before pruning the oldest
    max_snapshots: int = 100

    model_config = SettingsConfigDict(
        # Load from .env in the backend/ directory
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        # Ignore any extra keys present in .env that are not declared here
        extra="ignore",
    )


# Module-level singleton — import `settings` from this module everywhere.
# Attributes can be mutated at runtime (e.g. via the /api/config endpoint)
# because pydantic-settings v2 models are mutable by default.
settings = Settings()

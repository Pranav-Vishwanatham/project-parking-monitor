"""
Frame extraction from a YouTube live stream.

Approach:
  1. Use yt-dlp to resolve the current HLS manifest → direct media URL.
     We call this fresh on every capture cycle because YouTube rotates
     HLS manifest URLs roughly every 6 hours.
  2. Pass the direct URL to ffmpeg (subprocess) to decode the stream and
     extract exactly one JPEG frame from the current live position.
  3. Persist the JPEG to disk and overwrite 'latest.jpg' for the API.
"""

import logging
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yt_dlp

from .config import settings

logger = logging.getLogger(__name__)


def _resolve_stream_url(youtube_url: str) -> str:
    """
    Ask yt-dlp for the direct media URL of a YouTube live stream.
    Raises RuntimeError if yt-dlp cannot extract a usable URL
    (stream offline, geo-blocked, private, etc.).
    """
    ydl_opts = {
        # Prefer the highest-resolution rendition so distant parked cars stay
        # legible. We only grab a single frame, so a video-only stream is fine
        # (no audio needed). Fall back to the muxed mp4, then anything usable.
        "format": "bestvideo[ext=mp4]/best[ext=mp4]/best",
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        # Required for YouTube JS challenge solving (yt-dlp >= 2026).
        # Downloads and caches the solver script from GitHub on first run.
        "extractor_args": {"youtube": {"player_js_variant": ["jsc"]}},
        "remote_components": ["ejs:github"],
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(youtube_url, download=False)

    # Live streams may expose the URL in different keys depending on format
    direct_url = info.get("url") or info.get("manifest_url")
    if not direct_url:
        raise RuntimeError(
            "yt-dlp returned info without a 'url' or 'manifest_url' field. "
            "The stream may be offline or restricted."
        )
    return direct_url


def capture_frame(youtube_url: str) -> Optional[bytes]:
    """
    Grab one current JPEG frame from the live YouTube stream.

    Returns the raw JPEG bytes on success, or None on any failure so that
    the caller (scheduler) can log and skip the cycle without crashing.
    """
    # Step 1: Resolve the live HLS URL (expires, so always fresh)
    try:
        logger.info("Resolving live stream URL …")
        direct_url = _resolve_stream_url(youtube_url)
        logger.debug("Resolved to: %s…", direct_url[:80])
    except Exception as exc:
        logger.error("yt-dlp resolution failed: %s", exc)
        return None

    # Step 2: Use ffmpeg to pull one frame from the live stream
    # Flags:
    #   -y              — overwrite outputs without prompting
    #   -i <url>        — input (HLS manifest or MP4 stream)
    #   -frames:v 1     — stop after the first video frame
    #   -q:v 2          — JPEG quality (2 = near-lossless; 31 = worst)
    #   -f image2pipe   — pipe raw image output to stdout
    #   -vcodec mjpeg   — encode the frame as JPEG
    #   pipe:1          — write to stdout (fd 1)
    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i", direct_url,
                "-frames:v", "1",
                "-q:v", "2",
                "-f", "image2pipe",
                "-vcodec", "mjpeg",
                "pipe:1",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,  # live streams buffer slowly; give ffmpeg up to 60 s
        )
    except subprocess.TimeoutExpired:
        logger.error("ffmpeg timed out after 60 s trying to read the stream.")
        return None
    except FileNotFoundError:
        logger.error(
            "ffmpeg binary not found. Install ffmpeg and ensure it is on PATH."
        )
        return None
    except Exception as exc:
        logger.error("Unexpected error running ffmpeg: %s", exc)
        return None

    if result.returncode != 0:
        stderr_tail = result.stderr[-600:].decode(errors="replace")
        logger.error(
            "ffmpeg exited with code %d. Last stderr:\n%s",
            result.returncode, stderr_tail,
        )
        return None

    if not result.stdout:
        logger.error("ffmpeg wrote no bytes to stdout — empty frame.")
        return None

    logger.info("Frame captured: %d bytes.", len(result.stdout))
    return result.stdout


def save_snapshot(image_bytes: bytes) -> str:
    """
    Write the JPEG frame to disk with a UTC timestamp filename.
    Also overwrites 'latest.jpg' so the API can serve it without a DB lookup.

    Returns the relative path string stored in the DB,
    e.g. 'snapshots/2024-06-18T15-30-00.jpg'.
    """
    snapshot_dir = Path(settings.snapshot_dir)
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
    filename = f"{ts}.jpg"
    filepath = snapshot_dir / filename

    filepath.write_bytes(image_bytes)

    # 'latest.jpg' is always the most recent frame — the API serves it directly
    # without needing to know the exact timestamped filename.
    (snapshot_dir / "latest.jpg").write_bytes(image_bytes)

    logger.info("Snapshot saved: %s", filepath.name)
    _prune_old_snapshots(snapshot_dir)

    return f"snapshots/{filename}"


def _prune_old_snapshots(snapshot_dir: Path):
    """
    Delete the oldest snapshot files when the count exceeds max_snapshots.
    'latest.jpg' is excluded from the count and never pruned.
    """
    snapshots = sorted(
        [f for f in snapshot_dir.glob("*.jpg") if f.name != "latest.jpg"],
        key=lambda f: f.stat().st_mtime,
    )
    excess = len(snapshots) - settings.max_snapshots
    for old_file in snapshots[:max(0, excess)]:
        try:
            old_file.unlink()
            logger.debug("Pruned old snapshot: %s", old_file.name)
        except Exception as exc:
            logger.warning("Could not prune %s: %s", old_file.name, exc)

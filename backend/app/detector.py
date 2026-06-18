"""
Gemini 2.5 Flash vision inference for parking space occupancy detection.

Sends the captured JPEG frame to Gemini with a structured prompt and a
JSON response schema, then validates and normalises the model's output
before returning a clean DetectionResult dataclass.
"""

import json
import logging
from dataclasses import dataclass
from typing import List, Optional

from pydantic import BaseModel
from google import genai
from google.genai import types

from .config import settings

logger = logging.getLogger(__name__)

# Single client instance shared across all capture cycles.
# Initialised at import time using the key from settings.
_client = genai.Client(api_key=settings.gemini_api_key)


# ---------------------------------------------------------------------------
# JSON response schema — passed to Gemini so it returns strictly typed JSON.
# Using Pydantic BaseModel so google-genai can introspect the field types.
# ---------------------------------------------------------------------------

class _SpaceDetail(BaseModel):
    """Per-space breakdown returned by the model (optional, best-effort)."""
    id: int
    status: str  # "occupied" | "available"


class _ParkingAnalysis(BaseModel):
    """
    Exact JSON structure we instruct Gemini to return.
    The constraint available_spaces + occupied_spaces == total_spaces is
    enforced server-side after the call; we don't rely on the model's arithmetic.
    """
    total_spaces: int
    occupied_spaces: int
    available_spaces: int
    confidence: float           # 0.0–1.0: how clearly spaces are visible
    notes: str                  # free-text: lighting, angle, caveats
    spaces: List[_SpaceDetail]  # per-space detail; may be empty for wide shots


# Prompt that tells the model exactly what to count and how to encode it.
_ANALYSIS_PROMPT = """You are a parking occupancy analysis expert.

Analyse the image and return ONLY valid JSON with these fields:
- total_spaces: integer — total parking spaces you can clearly identify (see rules).
- occupied_spaces: integer — spaces with a vehicle present.
- available_spaces: integer — genuinely empty spaces. MUST equal total_spaces - occupied_spaces.
- confidence: float 0.0–1.0 — how clearly you can see the spaces (1.0 = crystal clear).
- notes: string — mention camera angle, lighting, obstructions, or anything limiting accuracy.
- spaces: list of {id, status} — per-space breakdown if the layout is clear; empty list if not.

Rules:
1. available_spaces + occupied_spaces MUST equal total_spaces.
2. Count a space as AVAILABLE only when you can see a clear, distinct empty
   parking spot large enough for a vehicle (a visible gap at the curb or an
   empty marked bay). Do NOT invent or estimate "implied" spaces in the gaps
   between parked cars — the normal spacing between bumpers is NOT an open space.
3. When a space is ambiguous or partially occluded, count it as OCCUPIED, not
   available. It is better to under-report availability than to over-report it.
4. Partial vehicles that clearly occupy a space count as occupied.
5. For dense street/curb parking, total_spaces should essentially equal the
   number of parked vehicles plus only the clearly empty, car-sized gaps.
6. If you truly cannot determine counts (night, blurry, no parking), return
   zeros and explain in notes.
"""


# ---------------------------------------------------------------------------
# Result dataclass returned to the scheduler
# ---------------------------------------------------------------------------

@dataclass
class DetectionResult:
    total_spaces: int
    occupied_spaces: int
    available_spaces: int
    occupancy: float        # recomputed server-side: occupied / total
    confidence: float
    notes: str
    raw_response: dict      # stored in DB for auditing


def analyze_frame(image_bytes: bytes) -> Optional[DetectionResult]:
    """
    Send the JPEG frame to Gemini 2.5 Flash and return a DetectionResult.

    Returns None on API failure or if the model reports zero total spaces
    (e.g. the stream shows a non-parking scene or the image is too dark).
    """
    try:
        response = _client.models.generate_content(
            model=settings.model_name,
            contents=types.Content(
                role="user",
                parts=[
                    # The image is sent as inline bytes — no upload step needed
                    types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
                    types.Part.from_text(text=_ANALYSIS_PROMPT),
                ],
            ),
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=_ParkingAnalysis,
                # Zero temperature for deterministic counting; we don't want
                # the model to "creatively" vary its space counts between runs.
                temperature=0.0,
                # Give the model a generous thinking budget. Counting cars in a
                # cluttered/angled street scene benefits from careful reasoning
                # to avoid inventing "implied" empty spaces between cars. Higher
                # budgets improve counting accuracy at the cost of a few extra
                # seconds of latency per capture cycle.
                thinking_config=types.ThinkingConfig(thinking_budget=2048),
            ),
        )

        raw_data: dict = json.loads(response.text)

    except Exception as exc:
        logger.error("Gemini API call failed: %s", exc)
        return None

    # --- Server-side validation and normalisation ---

    total = int(raw_data.get("total_spaces", 0))
    occupied = int(raw_data.get("occupied_spaces", 0))
    available = int(raw_data.get("available_spaces", 0))
    confidence = float(raw_data.get("confidence", 0.0))
    notes = raw_data.get("notes", "")

    if total <= 0:
        logger.warning(
            "Gemini returned total_spaces=0 (confidence=%.2f). "
            "Frame may show a non-parking scene. Notes: %s",
            confidence, notes,
        )
        return None

    # Recompute available if the model's arithmetic is inconsistent.
    # This happens occasionally on low-confidence or partially occluded frames.
    if occupied + available != total:
        logger.warning(
            "Arithmetic inconsistency from model: %d + %d != %d. "
            "Recomputing available_spaces as total - occupied.",
            occupied, available, total,
        )
        available = max(0, total - occupied)

    # Clamp occupied to valid range in case of model hallucination
    occupied = min(occupied, total)
    available = total - occupied

    occupancy = round(occupied / total, 4)

    logger.info(
        "Detection complete — total: %d, occupied: %d, available: %d, "
        "occupancy: %.1f%%, confidence: %.2f",
        total, occupied, available, occupancy * 100, confidence,
    )

    return DetectionResult(
        total_spaces=total,
        occupied_spaces=occupied,
        available_spaces=available,
        occupancy=occupancy,
        confidence=confidence,
        notes=notes,
        raw_response=raw_data,
    )

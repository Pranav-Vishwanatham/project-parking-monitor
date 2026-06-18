#!/bin/bash
# ---------------------------------------------------------------------------
# Parking Availability Monitor — one-command bootstrap + launch.
#
# On first run this will:
#   1. Check system prerequisites (python3, node/npm, ffmpeg, deno)
#   2. Create the Python virtual environment (.venv)
#   3. Install backend (pip) and frontend (npm) dependencies
#   4. Create backend/.env from the template if missing
#   5. Start the FastAPI backend and Vite React frontend together
#
# On later runs the setup steps are skipped automatically, so it just launches.
# Press Ctrl+C once to shut both servers down cleanly.
# ---------------------------------------------------------------------------

set -e  # stop immediately if any setup step fails

ROOT="$(cd "$(dirname "$0")" && pwd)"
VENV="$ROOT/.venv"

# --- 1. Prerequisite checks -------------------------------------------------
echo "Checking prerequisites…"
MISSING=0
for tool in python3 node npm ffmpeg deno; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "  ✗ $tool not found"
    MISSING=1
  else
    echo "  ✓ $tool"
  fi
done
if [ "$MISSING" -eq 1 ]; then
  echo ""
  echo "Install the missing tools first. On macOS:"
  echo "    brew install ffmpeg deno node"
  echo "(ffmpeg = frame extraction, deno = JS runtime for yt-dlp)"
  exit 1
fi

# --- 2. Python virtual environment -----------------------------------------
FRESH_VENV=0
if [ ! -d "$VENV" ]; then
  echo "Creating virtual environment…"
  if command -v uv >/dev/null 2>&1; then
    uv venv "$VENV"
  else
    python3 -m venv "$VENV"
  fi
  FRESH_VENV=1
fi

# --- 3. Backend dependencies (only when the venv is new) -------------------
if [ "$FRESH_VENV" -eq 1 ]; then
  echo "Installing backend dependencies…"
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$VENV/bin/python" -r "$ROOT/backend/requirements.txt"
  else
    "$VENV/bin/pip" install -r "$ROOT/backend/requirements.txt"
  fi
fi

# --- 4. Frontend dependencies (only when node_modules is missing) ----------
if [ ! -d "$ROOT/frontend/node_modules" ]; then
  echo "Installing frontend dependencies…"
  (cd "$ROOT/frontend" && npm install)
fi

# --- 5. .env file -----------------------------------------------------------
if [ ! -f "$ROOT/backend/.env" ]; then
  cp "$ROOT/backend/.env.example" "$ROOT/backend/.env"
  echo ""
  echo "⚠  Created backend/.env from the template."
  echo "   Edit it and set GEMINI_API_KEY and STREAM_URL before the first"
  echo "   capture cycle can succeed."
  echo ""
fi

# --- 6. Launch both servers -------------------------------------------------
set +e  # from here on, don't let a server exit skip the cleanup trap

# Recursively kill a process and all of its descendants. Needed because
# `uvicorn --reload` (reloader + worker) and `npm` (→ vite) spawn child
# processes that would otherwise survive and keep holding the ports.
kill_tree() {
  local pid=$1
  for child in $(pgrep -P "$pid" 2>/dev/null); do
    kill_tree "$child"
  done
  kill "$pid" 2>/dev/null
}

cleanup() {
  echo ""
  echo "Shutting down…"
  kill_tree "$BACKEND_PID"
  kill_tree "$FRONTEND_PID"
  wait "$BACKEND_PID" "$FRONTEND_PID" 2>/dev/null
  echo "Done."
  exit 0
}
trap cleanup SIGINT SIGTERM

echo "Starting backend…"
# --reload-exclude "data/*" prevents saved snapshots from triggering a reload
# that would kill the in-flight Gemini API call.
( cd "$ROOT/backend" && "$VENV/bin/uvicorn" app.main:app --reload --reload-exclude "data/*" ) &
BACKEND_PID=$!

echo "Starting frontend…"
( cd "$ROOT/frontend" && npm run dev ) &
FRONTEND_PID=$!

echo ""
echo "  Backend  → http://localhost:8000"
echo "  Frontend → http://localhost:5173"
echo "  API docs → http://localhost:8000/docs"
echo ""
echo "Press Ctrl+C to stop both."

wait "$BACKEND_PID" "$FRONTEND_PID"

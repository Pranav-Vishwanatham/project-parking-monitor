# Parking Availability Monitor

Automated parking-space availability detection from a YouTube **live stream**.

Every N minutes (default 15) the backend grabs a frame from a live YouTube
stream, sends it to **Google Gemini 2.5 Flash** vision, extracts how many
parking spaces are available / occupied, stores the result in SQLite, and
serves it to a **React** dashboard with live stats, the latest snapshot, and a
historical availability chart.

Built to automate and replace manual parking-lot monitoring.

---

## Table of Contents

1. [What It Does](#what-it-does)
2. [Architecture & Flow](#architecture--flow)
3. [How Each Component Works](#how-each-component-works)
4. [Tech Stack](#tech-stack)
5. [Prerequisites](#prerequisites)
6. [Setup & Run (New User)](#setup--run-new-user)
7. [Configuration](#configuration)
8. [API Reference](#api-reference)
9. [Issues Faced & How They Were Resolved](#issues-faced--how-they-were-resolved)
10. [Project Structure](#project-structure)

---

## What It Does

| Output                    | Description                                            |
| ------------------------- | ------------------------------------------------------ |
| **Available spaces**      | Empty parking spaces detected in the latest frame      |
| **Occupied spaces**       | Spaces with a vehicle present                          |
| **Total spaces**          | Total spaces Gemini can see in the frame               |
| **Occupancy %**           | `occupied / total`, computed server-side               |
| **Latest snapshot**       | The actual JPEG frame Gemini analyzed                  |
| **Availability timeline** | Historical chart with a Days / Weeks / Months selector |

The capture interval is parameterized (default 15 min) and can be changed at
runtime without a restart.

---

## Architecture & Flow

### High-Level Pipeline

```
                         ┌────────────────────────┐
                         │   YouTube Live Stream   │
                         └───────────┬────────────┘
                                     │
              ┌──────────────────────▼───────────────────────┐
              │           BACKEND (FastAPI, Python)           │
              │                                               │
              │   ┌─────────────────────────────────────┐    │
              │   │  APScheduler  (every INTERVAL_MIN)   │    │
              │   └──────────────────┬──────────────────┘    │
              │                      ▼                        │
              │   ┌─────────────────────────────────────┐    │
              │   │  yt-dlp → resolve live HLS URL       │    │
              │   │  ffmpeg → grab 1 JPEG frame          │    │
              │   └──────────────────┬──────────────────┘    │
              │              JPEG bytes │                     │
              │           ┌────────────┴───────────┐          │
              │           ▼                        ▼          │
              │   ┌───────────────┐      ┌──────────────────┐ │
              │   │ Disk          │      │ Gemini 2.5 Flash │ │
              │   │ data/snapshots│      │ → strict JSON    │ │
              │   └───────────────┘      └────────┬─────────┘ │
              │                          counts + confidence  │
              │                                   ▼           │
              │            validate (avail+occ==total),       │
              │            compute occupancy = occ/total      │
              │                                   ▼           │
              │                         ┌──────────────────┐  │
              │                         │ SQLite (readings)│  │
              │                         └────────┬─────────┘  │
              │                                  ▼            │
              │   GET /api/current  /api/timeline  /api/health│
              │   GET /api/config   POST /api/config          │
              │   GET /api/snapshot/latest  /static/...       │
              └──────────────────────┬────────────────────────┘
                                     │ JSON over HTTP (polled every 30 s)
              ┌──────────────────────▼───────────────────────┐
              │          FRONTEND (React + Vite)              │
              │                                               │
              │  [Available] [Occupied] [Total] [Occupancy%]  │
              │                                               │
              │  ┌──────────────────┐  ┌───────────────────┐  │
              │  │  Live Snapshot   │  │ Timeline Chart    │  │
              │  │   (JPEG image)   │  │ Days│Weeks│Months │  │
              │  └──────────────────┘  └───────────────────┘  │
              └───────────────────────────────────────────────┘
```

### Capture Cycle (Sequence)

```
APScheduler fires
   │
   ├─► capture.py: yt-dlp resolves the live stream → direct HLS URL
   │                (fresh every cycle; YouTube rotates URLs ~6h)
   │
   ├─► capture.py: ffmpeg connects to HLS URL, extracts 1 frame → JPEG bytes
   │                saves to data/snapshots/<timestamp>.jpg + latest.jpg
   │
   ├─► detector.py: send JPEG + prompt to Gemini 2.5 Flash (JSON mode,
   │                thinking disabled) → {total, occupied, available,
   │                confidence, notes}
   │
   ├─► detector.py: validate math (avail + occ == total), recompute occupancy
   │
   └─► db.py: INSERT one row into the readings table
```

---

## How Each Component Works

### 1. Scheduler — `backend/app/scheduler.py`

An **APScheduler** `BackgroundScheduler` runs inside the FastAPI process. It
fires `_run_capture_cycle()` every `INTERVAL_MINUTES`, plus one immediate run
at startup so the dashboard isn't empty. Every error is caught so one bad cycle
(stream offline, API hiccup) never kills the loop. The job can be rescheduled
live via `POST /api/config`.

### 2. Frame Capture — `backend/app/capture.py`

Two steps. **yt-dlp** opens the YouTube page and resolves the actual HLS media
URL (these expire, so we resolve fresh each cycle). **ffmpeg** then connects to
that URL and decodes exactly one frame to a JPEG, piping the bytes straight to
Python. The frame is saved with a timestamp and also as `latest.jpg`. Old
snapshots are pruned past `MAX_SNAPSHOTS`.

### 3. Gemini Detection — `backend/app/detector.py`

The JPEG is sent to **Gemini 2.5 Flash** using the `google-genai` SDK with a
**structured JSON response schema** so the model must return exactly
`{total_spaces, occupied_spaces, available_spaces, confidence, notes, spaces[]}`.
The prompt uses a **capacity-first** method: the model first counts every
parking position (occupied + empty) to get `total_spaces`, then counts how many
are occupied, and `available` is derived as `total − occupied`. `temperature=0.0`
makes counts repeatable and `thinking_budget=2048` gives it room to scan each
curb row-by-row (see [Issue 9](#9-tuning-the-detector-for-believable-counts) for
the full tuning story). The server then **validates the arithmetic** and
recomputes `available` and `occupancy` rather than trusting the model's math.

### 4. Database — `backend/app/db.py`

**SQLite** with a single `readings` table, indexed on `captured_at`. One row per
cycle (~96/day at 15 min). The timeline query downsamples by range:
**days** = raw readings, **weeks** = hourly averages, **months** = daily
averages — so the chart stays light over long windows.

### 5. API — `backend/app/main.py`

**FastAPI** exposes the data, serves snapshots as static files, enables CORS for
the React dev origins, and manages the scheduler via a lifespan handler.
Interactive docs are auto-generated at `/docs`.

### 6. Frontend — `frontend/src/`

**React + Vite**. Vite proxies `/api` and `/static` to the backend (port 8000),
so there are no CORS issues in dev. The dashboard polls `/api/current` and
`/api/health` every 30 s; the chart (built with **Recharts**) reloads when you
switch the range. Styling is **Tailwind CSS**. Components: `StatCard`,
`Snapshot`, `TimelineChart`.

---

## Tech Stack

| Layer                   | Technology                        | Version (tested)    |
| ----------------------- | --------------------------------- | ------------------- |
| Backend language        | Python                            | 3.13                |
| Web framework           | FastAPI                           | 0.137               |
| ASGI server             | Uvicorn                           | 0.49                |
| Scheduler               | APScheduler                       | 3.11                |
| Stream resolution       | yt-dlp                            | 2026.6.9            |
| Frame extraction        | ffmpeg                            | 8.x (system binary) |
| JS runtime (for yt-dlp) | Deno                              | 2.8                 |
| Vision model            | Gemini 2.5 Flash (`google-genai`) | SDK 2.8             |
| Database                | SQLite                            | bundled with Python |
| Frontend                | React                             | 18.3                |
| Build tool              | Vite                              | 5.4                 |
| Charts                  | Recharts                          | 3.8                 |
| Styling                 | Tailwind CSS                      | 3.4                 |

---

## Prerequisites

Install these system tools first (macOS / Homebrew shown):

```bash
brew install ffmpeg     # video frame extraction
brew install deno       # JS runtime required by yt-dlp for YouTube
```

Also required:

- **Python 3.11+** (3.13 tested)
- **Node.js 18+** (20.6 tested) and npm
- A **Gemini API key** from [Google AI Studio](https://aistudio.google.com)
  → "Get API key"

> **Why Deno?** Recent yt-dlp versions need a JavaScript runtime to solve
> YouTube's anti-bot challenge. Deno is the simplest to install; Node also
> works if its native libraries are healthy.

---

## Setup & Run (New User)

After cloning and [installing the prerequisites](#prerequisites):

**1. Add your Gemini API key.** The repo ships with `backend/.env` containing a
placeholder. Open it and replace the placeholder with your real key from
[Google AI Studio](https://aistudio.google.com/) **before** starting the app:

```bash
# backend/.env
GEMINI_API_KEY="your_real_key_here"
STREAM_URL="https://www.youtube.com/live/<a-currently-LIVE-stream>"
```

> ⚠️ **Do not commit your real key.** `backend/.env` is tracked only as a
> placeholder template. After you paste your key, keep it out of commits
> (e.g. `git update-index --assume-unchanged backend/.env`).

**2. Launch.** From the project root, the entire setup and launch is a
**single command**:

```bash
bash start.sh
```

On the **first run** this automatically:

1. Checks that `python3`, `node`, `npm`, `ffmpeg`, and `deno` are installed
2. Creates the Python virtual environment (`.venv`)
3. Installs backend dependencies (`pip` / `uv`)
4. Installs frontend dependencies (`npm install`)
5. Starts the backend (`:8000`) and frontend (`:5173`)

On **later runs** the setup steps are skipped — it just launches both servers.
A single `Ctrl+C` shuts both down cleanly.

- Dashboard → http://localhost:5173
- API docs (Swagger) → http://localhost:8000/docs

> **Reminder:** captures only succeed once `backend/.env` has a valid
> `GEMINI_API_KEY` (step 1 above) and a currently-**LIVE** `STREAM_URL`. If you
> change `.env` while the app is running, restart `bash start.sh`.

### Start them separately (optional)

If you prefer two terminals (e.g. for separate logs):

```bash
# Terminal 1 — backend
source .venv/bin/activate
cd backend
uvicorn app.main:app --reload --reload-exclude "data/*"

# Terminal 2 — frontend
cd frontend
npm run dev
```

> **Important:** always use `--reload-exclude "data/*"`. Without it, saving a
> snapshot triggers a server reload that kills the in-flight Gemini call
> (see [Issues](#issues-faced--how-they-were-resolved) #6). `start.sh` and
> `run_dev.sh` already include it.

---

## Configuration

All settings live in `backend/.env` (loaded via `pydantic-settings`):

| Variable           | Default            | Description                                                     |
| ------------------ | ------------------ | --------------------------------------------------------------- |
| `GEMINI_API_KEY`   | —                  | **Required.** Gemini key from Google AI Studio                  |
| `STREAM_URL`       | —                  | **Required.** Full YouTube live stream URL (include `https://`) |
| `INTERVAL_MINUTES` | `15`               | Minutes between capture cycles                                  |
| `MODEL_NAME`       | `gemini-2.5-flash` | Gemini model to use                                             |
| `DB_PATH`          | `data/parking.db`  | SQLite file path                                                |
| `SNAPSHOT_DIR`     | `data/snapshots`   | Where JPEG frames are saved                                     |
| `MAX_SNAPSHOTS`    | `100`              | Snapshots kept on disk before pruning                           |

`STREAM_URL` and `INTERVAL_MINUTES` can also be changed at runtime via
`POST /api/config` (in-memory; reverts to `.env` on restart).

---

## API Reference

Base URL: `http://localhost:8000`

| Method | Path                                      | Description                                           |
| ------ | ----------------------------------------- | ----------------------------------------------------- |
| GET    | `/api/current`                            | Latest counts, occupancy, snapshot URL                |
| GET    | `/api/snapshot/latest`                    | Most recent JPEG frame                                |
| GET    | `/api/timeline?range=days\|weeks\|months` | Time-series chart data                                |
| GET    | `/api/config`                             | Current stream URL, interval, model                   |
| POST   | `/api/config`                             | Update `stream_url` and/or `interval_minutes`         |
| GET    | `/api/health`                             | Scheduler status, last run, last error, reading count |
| GET    | `/docs`                                   | Interactive Swagger UI                                |

**Example:**

```bash
curl http://localhost:8000/api/current
curl "http://localhost:8000/api/timeline?range=days"
curl -X POST http://localhost:8000/api/config \
  -H "Content-Type: application/json" \
  -d '{"interval_minutes": 10}'
```

---

## Issues Faced & How They Were Resolved

These are the real problems hit while building and running the project.

### 1. Wrong Python ran the server

**Symptom:** `ModuleNotFoundError: No module named 'pydantic_settings'`.
**Cause:** `uvicorn` launched from the system Python (`/Library/Python/3.9`)
instead of the `.venv`.
**Fix:** Activate the venv first (`source .venv/bin/activate`) and install into
it before running.

### 2. yt-dlp had no JavaScript runtime

**Symptom:** `No supported JavaScript runtime could be found` →
`This video is not available`.
**Cause:** YouTube's anti-bot challenge needs a JS runtime. Node was broken
(an `icu4c` library version mismatch) and Deno wasn't installed.
**Fix:** `brew install deno`, and run yt-dlp with `remote_components:
["ejs:github"]` to download the challenge-solver script. This option is now
baked into `capture.py`.

### 3. Stream URL "not available"

**Symptom:** Valid video ID still returned `This video is not available`.
**Cause:** `STREAM_URL` was missing the `https://` scheme.
**Fix:** Use the full URL, e.g. `https://www.youtube.com/watch?v=<id>`.

### 4. ffmpeg not installed

**Symptom:** `ffmpeg binary not found. Install ffmpeg and ensure it is on PATH.`
**Cause:** ffmpeg wasn't on the machine.
**Fix:** `brew install ffmpeg`. (The code already handled the missing-binary
case gracefully.)

### 5. Gemini SDK argument error

**Symptom:** `Part.from_text() takes 1 positional argument but 2 were given`.
**Cause:** The `google-genai` SDK made `text` a keyword-only argument.
**Fix:** Call `types.Part.from_text(text=...)`.

### 6. Server reload killed the Gemini call (the subtle one)

**Symptom:** Gemini request started (`AFC is enabled…`) but the response never
arrived — logs showed `2 changes detected` ~85 ms later.
**Cause:** `uvicorn --reload` watches the whole `backend/` dir. Saving the
snapshot JPEG (two files) triggered a reload that aborted the in-flight request.
**Fix:** Add `--reload-exclude "data/*"` so the snapshots dir is ignored.
Baked into `run_dev.sh` and `start.sh`.

### 7. Gemini took ~4 minutes per frame

**Symptom:** Correct results, but each call took nearly 4 minutes — too slow
for a capture loop.
**Cause:** Gemini 2.5 Flash runs **extended thinking** (chain-of-thought) by
default. Parking counting doesn't benefit from it but paid the full cost.
**Fix:** Set `thinking_config=ThinkingConfig(thinking_budget=0)` in
`detector.py`. Latency dropped from ~4 min to ~5 s with identical output.
_(Later raised back to 2048 for counting accuracy — see [Issue 9](#9-tuning-the-detector-for-believable-counts).)_

### 8. Vite scaffold failed on the installed Node

**Symptom:** `create-vite@9` failed —
`SyntaxError: ... does not provide an export named 'styleText'`.
**Cause:** `create-vite@9` requires Node ≥ 20.19; the machine had 20.6.
**Fix:** Scaffold with `npm create vite@5` (supports Node ≥ 18). The ESLint
engine warnings that follow are harmless.

### 9. Tuning the detector for believable counts

This one took three iterations, and the back-and-forth is the lesson.

**Symptom 1 — over-reporting.** On a visibly full street the dashboard showed 2
available spaces. The frontend was correct (it shows exactly what `/api/current`
returns), so the miscount was at detection time. The original prompt defined
`total_spaces` as spaces "marked **or implied**" and told the model to "skip
ambiguous ones" — so it invented car-sized gaps between parked cars.

**Over-correction.** The first fix biased the prompt the other way: don't count
"implied" spaces, push ambiguous/occluded spots toward _occupied_. That fixed
the full-street case but **over-shot** — on emptier frames `available` got pinned
at a near-constant 2 while `total_spaces` drifted 20–30. The conservative rules
were squeezing availability down to only the unmistakably-empty bays.

**Final approach — neutral & capacity-first.** The bias was the problem in both
directions, so the prompt was rewritten to be even-handed:

- **Count capacity first.** The model counts every position (occupied + empty)
  to get `total_spaces`, then counts occupied; `available = total − occupied`.
  Anchoring on capacity (instead of summing two separately-guessed numbers)
  reduces the frame-to-frame jitter in `total`.
- **Decision rules, not skipping.** Partially-occluded-but-parked → occupied;
  visible empty car-sized spot → available; distant blurry region → estimate and
  note it, don't drop it; ignore moving/intersection traffic.
- **`thinking_budget` 0 → 2048** so it can scan each curb row-by-row (latency
  ~5 s → ~12 s per frame), and **`temperature` 0.1 → 0.0** for repeatable counts.

**Honest outcome:** counts now track the actual frame in both directions instead
of being pinned, and are deterministic per frame. Two limits remain and are _not_
prompt-fixable: (1) the **far field** — on an oblique view, distant cars shrink
below what Gemini's internal image downsampling can resolve, so `total` under-
counts deep blocks; only **region tiling** (separate calls per crop) addresses
that. (2) Without a predefined parking layout, "capacity" is still the model's
per-frame estimate, so `total` can vary across frames. A fixed/known capacity or
marked zones would be the robust fix.

---

## Project Structure

```
project-parking-monitor/
├── start.sh                 # Start backend + frontend together
├── README.md                # This file
├── backend/
│   ├── run_dev.sh           # Backend only, with reload-exclude
│   ├── requirements.txt
│   ├── .env.example         # Template — copy to .env (never commit .env)
│   └── app/
│       ├── main.py          # FastAPI app, routes, CORS, lifespan
│       ├── config.py        # Settings from .env
│       ├── capture.py       # yt-dlp + ffmpeg frame grab
│       ├── detector.py      # Gemini 2.5 Flash inference
│       ├── db.py            # SQLite schema + queries
│       ├── scheduler.py     # APScheduler interval job
│       └── schemas.py       # Pydantic response models
└── frontend/
    ├── vite.config.js       # Dev proxy to backend
    ├── tailwind.config.js
    └── src/
        ├── App.jsx          # Dashboard layout + polling
        └── components/
            ├── StatCard.jsx
            ├── Snapshot.jsx
            └── TimelineChart.jsx
```

> **Not included in the package** (recreated on setup): `.venv/`,
> `node_modules/`, `backend/data/` (DB + snapshots), and `backend/.env`
> (your secret key).

---

## Notes & Limitations

- **Total spaces re-inferred each frame:** because Gemini judges each frame
  independently, the detected total can fluctuate as cars occlude spaces. A
  future "predefined zones" mode (mark spaces once per camera) would stabilize
  this.
- **Stream must be live:** an ended or scheduled stream returns
  `This video is not available`.
- **Cost:** ~$0.002 per frame; at 15-min intervals that's ~96 calls/day.

#!/bin/bash
# Development server with hot-reload enabled.
# data/* is excluded so saved JPEG snapshots don't trigger a reload
# and kill in-flight Gemini API calls.
uvicorn app.main:app --reload --reload-exclude "data/*"

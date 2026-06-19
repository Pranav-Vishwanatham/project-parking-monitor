import { useState, useEffect, useCallback } from "react";
import StatCard from "./components/StatCard";
import Snapshot from "./components/Snapshot";
import TimelineChart from "./components/TimelineChart";

// How often the UI polls for new data (ms). Backend captures every 15 min,
// polling every 30 s ensures we pick up a new reading within half a minute.
const POLL_INTERVAL = 5_000;

function formatRelativeTime(iso) {
  if (!iso) return "Never";
  const diffMs = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diffMs / 60_000);
  if (mins < 1) return "Just now";
  if (mins === 1) return "1 min ago";
  if (mins < 60) return `${mins} mins ago`;
  return `${Math.floor(mins / 60)}h ago`;
}

function occupancyBorderColor(ratio) {
  if (ratio >= 0.8) return "border-red-500";
  if (ratio >= 0.5) return "border-amber-400";
  return "border-emerald-500";
}

function occupancyValueColor(ratio) {
  if (ratio >= 0.8) return "text-red-600";
  if (ratio >= 0.5) return "text-amber-500";
  return "text-emerald-600";
}

export default function App() {
  const [current, setCurrent] = useState(null);
  const [health, setHealth] = useState(null);
  const [timeline, setTimeline] = useState([]);
  const [range, setRange] = useState("days");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const fetchTimeline = useCallback(async (r) => {
    const res = await fetch(`/api/timeline?range=${r}`);
    if (!res.ok) throw new Error("Timeline fetch failed");
    const data = await res.json();
    setTimeline(data.points);
  }, []);

  const fetchAll = useCallback(async () => {
    try {
      const [currRes, hlthRes] = await Promise.all([
        fetch("/api/current"),
        fetch("/api/health"),
      ]);
      if (!currRes.ok || !hlthRes.ok)
        throw new Error("Backend returned an error");
      const [curr, hlth] = await Promise.all([currRes.json(), hlthRes.json()]);
      setCurrent(curr);
      setHealth(hlth);
      setError(null);
    } catch (e) {
      setError("Cannot reach the backend — make sure uvicorn is running.");
    } finally {
      setLoading(false);
    }
  }, []);

  // Initial load + polling for current status and health (unchanged — this is
  // the 30s auto-refresh that keeps the stat cards and snapshot live).
  useEffect(() => {
    fetchAll();
    const id = setInterval(fetchAll, POLL_INTERVAL);
    return () => clearInterval(id);
  }, [fetchAll]);

  // Reload the timeline when the range changes OR when a new reading arrives.
  // `current.captured_at` only changes when the poll above picks up fresh data,
  // so the chart refreshes automatically the moment new data is available —
  // without re-fetching needlessly on every poll tick.
  useEffect(() => {
    fetchTimeline(range).catch(() => {});
  }, [range, current?.captured_at, fetchTimeline]);

  const isOk = health?.status === "ok";
  const occupancy = current?.occupancy ?? 0;

  return (
    <div className="min-h-screen bg-gray-50 font-sans">
      {/* ── Header ── */}
      <header className="bg-gray-900 text-white px-6 py-4 flex items-center justify-between shadow-md">
        <div>
          <h1 className="text-xl font-bold tracking-tight">
            Parking Availability Monitor
          </h1>
          <p className="text-gray-400 text-sm mt-0.5">
            Last captured:{" "}
            {formatRelativeTime(health?.last_run_at || current?.captured_at)}
          </p>
        </div>

        {/* Live / Degraded status indicator */}
        <div className="flex items-center gap-2 text-sm">
          <span
            className={`w-2.5 h-2.5 rounded-full ${
              isOk ? "bg-emerald-400 animate-pulse" : "bg-red-400"
            }`}
          />
          <span className={isOk ? "text-emerald-400" : "text-red-400"}>
            {loading ? "Connecting…" : isOk ? "Live" : "Degraded"}
          </span>
        </div>
      </header>

      <main className="max-w-7xl mx-auto px-6 py-8 space-y-6">
        {/* Backend error banner */}
        {error && (
          <div className="bg-red-50 border border-red-200 text-red-700 rounded-lg px-4 py-3 text-sm">
            {error}
          </div>
        )}

        {/* Scheduler error banner (e.g. Gemini call failed) */}
        {health?.last_error && (
          <div className="bg-amber-50 border border-amber-200 text-amber-700 rounded-lg px-4 py-3 text-sm">
            Last capture error: {health.last_error}
          </div>
        )}

        {/* ── Stat Cards ── */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          <StatCard
            label="Available"
            value={loading ? "—" : (current?.available_spaces ?? 0)}
            borderColor="border-emerald-500"
            valueColor="text-emerald-600"
          />
          <StatCard
            label="Occupied"
            value={loading ? "—" : (current?.occupied_spaces ?? 0)}
            borderColor="border-red-500"
            valueColor="text-red-600"
          />
          <StatCard
            label="Total Spaces"
            value={loading ? "—" : (current?.total_spaces ?? 0)}
            borderColor="border-blue-500"
            valueColor="text-blue-600"
          />
          <StatCard
            label="Occupancy"
            value={loading ? "—" : `${Math.round(occupancy * 100)}%`}
            borderColor={
              current ? occupancyBorderColor(occupancy) : "border-gray-300"
            }
            valueColor={
              current ? occupancyValueColor(occupancy) : "text-gray-400"
            }
          />
        </div>

        {/* ── Snapshot + Timeline ── */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <Snapshot
            snapshotUrl={current?.snapshot_url}
            capturedAt={current?.captured_at}
          />
          <TimelineChart
            data={timeline}
            range={range}
            onRangeChange={setRange}
          />
        </div>
      </main>
    </div>
  );
}

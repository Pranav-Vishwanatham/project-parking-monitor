import { useState, useEffect } from 'react'

function formatTime(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

export default function Snapshot({ snapshotUrl, capturedAt }) {
  const [hasImage, setHasImage] = useState(true)

  // Reset the error state whenever a new snapshot URL arrives.
  // Each capture produces a unique timestamped URL (e.g.
  // /static/snapshots/2026-06-18T22-33-09.jpg), so the browser always
  // fetches the fresh image and it stays in sync with the stat cards —
  // no cache-busting query param needed.
  useEffect(() => {
    setHasImage(Boolean(snapshotUrl))
  }, [snapshotUrl])

  return (
    <div className="bg-white rounded-xl shadow-sm overflow-hidden flex flex-col">
      <div className="px-5 py-4 border-b border-gray-100 flex items-center justify-between">
        <h2 className="font-semibold text-gray-700">Live Snapshot</h2>
        <span className="text-xs text-gray-400">
          {capturedAt ? `Captured at ${formatTime(capturedAt)}` : 'Waiting for first capture…'}
        </span>
      </div>

      <div className="relative bg-gray-900 flex-1 min-h-64 flex items-center justify-center">
        {hasImage && snapshotUrl ? (
          <img
            src={snapshotUrl}
            alt="Parking lot live snapshot"
            className="w-full object-cover max-h-80"
            onError={() => setHasImage(false)}
          />
        ) : (
          <p className="text-gray-500 text-sm">No snapshot available yet.</p>
        )}
      </div>
    </div>
  )
}

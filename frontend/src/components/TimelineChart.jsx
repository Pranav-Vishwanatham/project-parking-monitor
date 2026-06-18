import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ResponsiveContainer,
} from 'recharts'

const RANGES = [
  { key: 'days', label: 'Days' },
  { key: 'weeks', label: 'Weeks' },
  { key: 'months', label: 'Months' },
]

function formatXTick(isoString, range) {
  const d = new Date(isoString)
  if (range === 'days') {
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  }
  if (range === 'weeks') {
    return d.toLocaleDateString([], { weekday: 'short' }) + ' ' +
      d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  }
  return d.toLocaleDateString([], { month: 'short', day: 'numeric' })
}

function CustomTooltip({ active, payload, label, range }) {
  if (!active || !payload?.length) return null

  const d = new Date(label)
  const timeStr =
    range === 'months'
      ? d.toLocaleDateString([], { month: 'long', day: 'numeric', year: 'numeric' })
      : d.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })

  const total = payload.reduce((s, p) => s + (p.value || 0), 0)
  const occupied = payload.find(p => p.dataKey === 'occupied_spaces')?.value || 0
  const occupancyPct = total > 0 ? Math.round((occupied / total) * 100) : 0

  return (
    <div className="bg-white border border-gray-200 rounded-lg shadow-lg p-3 text-sm min-w-40">
      <p className="font-semibold text-gray-700 mb-2">{timeStr}</p>
      {payload.map(p => (
        <div key={p.dataKey} className="flex items-center justify-between gap-4 py-0.5">
          <div className="flex items-center gap-1.5">
            <span
              className="w-2.5 h-2.5 rounded-full flex-shrink-0"
              style={{ backgroundColor: p.stroke }}
            />
            <span className="text-gray-500">{p.name}</span>
          </div>
          <span className="font-medium text-gray-800">{Math.round(p.value)}</span>
        </div>
      ))}
      <div className="border-t border-gray-100 mt-2 pt-2 flex justify-between">
        <span className="text-gray-500">Occupancy</span>
        <span className="font-semibold text-gray-800">{occupancyPct}%</span>
      </div>
    </div>
  )
}

export default function TimelineChart({ data, range, onRangeChange }) {
  const isEmpty = !data || data.length === 0

  return (
    <div className="bg-white rounded-xl shadow-sm overflow-hidden flex flex-col">
      <div className="px-5 py-4 border-b border-gray-100 flex items-center justify-between">
        <h2 className="font-semibold text-gray-700">Availability Timeline</h2>

        {/* Range selector */}
        <div className="flex rounded-lg border border-gray-200 overflow-hidden text-sm">
          {RANGES.map(r => (
            <button
              key={r.key}
              onClick={() => onRangeChange(r.key)}
              className={`px-3 py-1.5 font-medium transition-colors ${
                range === r.key
                  ? 'bg-gray-900 text-white'
                  : 'text-gray-500 hover:bg-gray-50'
              }`}
            >
              {r.label}
            </button>
          ))}
        </div>
      </div>

      <div className="p-4 flex-1">
        {isEmpty ? (
          <div className="h-64 flex items-center justify-center text-gray-400 text-sm">
            No data available for this range yet.
          </div>
        ) : (
          <ResponsiveContainer width="100%" height={280}>
            <AreaChart data={data} margin={{ top: 4, right: 8, left: -16, bottom: 0 }}>
              <defs>
                <linearGradient id="gradOccupied" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#ef4444" stopOpacity={0.75} />
                  <stop offset="95%" stopColor="#ef4444" stopOpacity={0.15} />
                </linearGradient>
                <linearGradient id="gradAvailable" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#10b981" stopOpacity={0.75} />
                  <stop offset="95%" stopColor="#10b981" stopOpacity={0.15} />
                </linearGradient>
              </defs>

              <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
              <XAxis
                dataKey="time"
                tickFormatter={v => formatXTick(v, range)}
                tick={{ fontSize: 11, fill: '#9ca3af' }}
                tickLine={false}
                axisLine={false}
              />
              <YAxis
                allowDecimals={false}
                tick={{ fontSize: 11, fill: '#9ca3af' }}
                tickLine={false}
                axisLine={false}
              />
              <Tooltip content={<CustomTooltip range={range} />} />
              <Legend
                wrapperStyle={{ fontSize: '12px', paddingTop: '12px' }}
                formatter={v => <span className="text-gray-600">{v}</span>}
              />

              {/* Occupied rendered first so it sits at the bottom of the stack */}
              <Area
                type="monotone"
                dataKey="occupied_spaces"
                name="Occupied"
                stackId="1"
                stroke="#ef4444"
                fill="url(#gradOccupied)"
                strokeWidth={1.5}
              />
              {/* Available sits on top */}
              <Area
                type="monotone"
                dataKey="available_spaces"
                name="Available"
                stackId="1"
                stroke="#10b981"
                fill="url(#gradAvailable)"
                strokeWidth={1.5}
              />
            </AreaChart>
          </ResponsiveContainer>
        )}
      </div>
    </div>
  )
}

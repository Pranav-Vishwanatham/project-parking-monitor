export default function StatCard({ label, value, borderColor, valueColor }) {
  return (
    <div className={`bg-white rounded-xl shadow-sm border-t-4 ${borderColor} p-6`}>
      <p className="text-xs font-semibold text-gray-400 uppercase tracking-wider mb-3">
        {label}
      </p>
      <p className={`text-4xl font-bold ${valueColor}`}>{value}</p>
    </div>
  )
}

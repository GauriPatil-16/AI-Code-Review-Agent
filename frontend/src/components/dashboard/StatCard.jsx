export default function StatCard({
  label,
  value,
  icon: Icon,
  color,
  description,
}) {
  return (
    <div className="card stat-card">
      <div className="stat-top">
        <span>{label}</span>
        <div className={`stat-icon ${color}`}>
          <Icon size={20} />
        </div>
      </div>
      <strong className="stat-value">{value.toLocaleString()}</strong>
      {description && <small>{description}</small>}
    </div>
  );
}

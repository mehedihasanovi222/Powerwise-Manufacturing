export function KpiCard({
  label,
  value,
  unit,
  context,
  unavailableLabel = 'No dataset uploaded',
  tone = 'neutral',
}) {
  const isAvailable = value !== null && value !== undefined && value !== '';

  const accentText =
    tone === 'accent'
      ? 'text-pw-accent'
      : tone === 'warning'
        ? 'text-pw-warn'
        : tone === 'danger'
          ? 'text-pw-danger'
          : 'text-pw-ink';

  return (
    <div className="flex flex-col justify-between p-4 bg-pw-surface border border-pw-border rounded-lg min-w-0">
      <p className="text-xs font-medium text-pw-ink-muted truncate" title={label}>
        {label}
      </p>
      <div className="mt-2.5 flex items-baseline gap-1.5 min-w-0">
        {isAvailable ? (
          <>
            <span className={`text-2xl font-mono font-semibold tabular-nums tracking-tight truncate ${accentText}`}>
              {value}
            </span>
            {unit && (
              <span className="text-xs font-mono text-pw-ink-muted shrink-0">
                {unit}
              </span>
            )}
          </>
        ) : (
          <span className="text-lg font-mono font-medium text-pw-ink-muted tabular-nums">
            —
          </span>
        )}
      </div>
      <p className="mt-2 text-xs text-pw-ink-muted leading-snug">
        {isAvailable ? context : unavailableLabel}
      </p>
    </div>
  );
}

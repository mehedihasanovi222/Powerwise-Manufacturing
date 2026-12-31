export function ChartContainer({
  title,
  description,
  unit,
  dataSource,
  controls,
  children,
  minHeight = 'min-h-[260px]',
}) {
  return (
    <section className="flex flex-col bg-pw-surface border border-pw-border rounded-lg p-5 min-w-0 print-break-inside-avoid">
      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3 mb-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <h2 className="text-sm font-display font-semibold text-pw-ink">{title}</h2>
            {unit && (
              <>
                <span className="text-pw-border-strong" aria-hidden="true">·</span>
                <span className="text-xs font-mono text-pw-ink-muted">{unit}</span>
              </>
            )}
          </div>
          {description && (
            <p className="mt-1 text-xs text-pw-ink-secondary leading-relaxed">{description}</p>
          )}
        </div>
        {controls && (
          <div className="flex flex-wrap items-center gap-2 shrink-0 no-print">
            {controls}
          </div>
        )}
      </div>

      <div className={`flex-1 w-full min-w-0 ${minHeight}`}>{children}</div>

      {dataSource && (
        <div className="mt-3 pt-2.5 border-t border-pw-border flex flex-wrap items-center justify-between gap-2 text-[11px] text-pw-ink-muted">
          <span>Source: {dataSource}</span>
        </div>
      )}
    </section>
  );
}

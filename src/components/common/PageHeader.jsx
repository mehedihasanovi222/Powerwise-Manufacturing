export function PageHeader({ title, description, meta, actions }) {
  return (
    <div className="flex flex-col lg:flex-row lg:items-end justify-between gap-4 pb-5 mb-6 border-b border-pw-border">
      <div className="min-w-0 max-w-3xl">
        <h1 className="text-xl sm:text-2xl font-display font-semibold tracking-tight text-pw-ink">
          {title}
        </h1>
        {description && (
          <p className="mt-1.5 text-sm text-pw-ink-secondary leading-relaxed">
            {description}
          </p>
        )}
        {meta && (
          <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-pw-ink-muted">
            {meta}
          </div>
        )}
      </div>
      {actions && (
        <div className="flex flex-wrap items-center gap-2.5 shrink-0 no-print">
          {actions}
        </div>
      )}
    </div>
  );
}

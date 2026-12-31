export function LoadingState({ rows = 4, label = 'Processing data' }) {
  return (
    <div role="status" aria-live="polite" className="w-full space-y-3 py-4">
      <p className="text-xs font-medium text-pw-ink-muted">{label}…</p>
      <div className="space-y-2.5">
        {Array.from({ length: rows }).map((_, i) => (
          <div
            key={i}
            className="h-9 bg-pw-subtle rounded border border-pw-border/60 animate-pulse"
          />
        ))}
      </div>
    </div>
  );
}

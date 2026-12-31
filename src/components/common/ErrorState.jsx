import { AlertTriangle, RefreshCw } from 'lucide-react';

export function ErrorState({
  title = 'Unable to complete request',
  message,
  code,
  onRetry,
  retryLabel = 'Try Again',
}) {
  return (
    <div
      role="alert"
      className="flex flex-col sm:flex-row sm:items-start gap-3.5 p-4 bg-pw-danger-soft border border-pw-danger-border rounded-lg"
    >
      <AlertTriangle className="w-5 h-5 text-pw-danger shrink-0 mt-0.5" strokeWidth={1.75} aria-hidden="true" />
      <div className="flex-1 min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h4 className="text-sm font-semibold text-pw-danger">{title}</h4>
          {code && (
            <>
              <span className="text-pw-danger/50" aria-hidden="true">·</span>
              <span className="text-xs font-mono text-pw-danger/90">{code}</span>
            </>
          )}
        </div>
        {message && <p className="mt-1 text-sm text-pw-ink-secondary leading-relaxed">{message}</p>}
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-pw-danger bg-pw-surface border border-pw-danger-border rounded-md hover:bg-pw-danger-soft transition-colors whitespace-nowrap shrink-0 cursor-pointer"
        >
          <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
          {retryLabel}
        </button>
      )}
    </div>
  );
}

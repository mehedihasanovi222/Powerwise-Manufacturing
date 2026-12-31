import { Link } from 'react-router-dom';

export function EmptyState({
  icon: Icon,
  title,
  description,
  stateLabel,
  actionLabel,
  actionTo,
  onAction,
  secondaryActionLabel,
  onSecondaryAction,
  compact = false,
}) {
  return (
    <div
      className={`flex flex-col items-center justify-center text-center bg-pw-subtle/50 border border-dashed border-pw-border-strong rounded-lg ${
        compact ? 'px-5 py-7' : 'px-6 py-12'
      }`}
    >
      {Icon && (
        <div className="mb-3.5 text-pw-ink-muted" aria-hidden="true">
          <Icon className={compact ? 'w-6 h-6' : 'w-7 h-7'} strokeWidth={1.6} />
        </div>
      )}
      {stateLabel && (
        <p className="text-xs font-medium text-pw-ink-muted mb-1.5 tracking-wide">
          {stateLabel}
        </p>
      )}
      <h3 className={`font-display font-semibold text-pw-ink ${compact ? 'text-sm' : 'text-base'}`}>
        {title}
      </h3>
      {description && (
        <p className="mt-1.5 text-sm text-pw-ink-secondary max-w-md leading-relaxed">
          {description}
        </p>
      )}
      {(actionLabel || secondaryActionLabel) && (
        <div className="mt-5 flex flex-wrap items-center justify-center gap-3">
          {actionLabel && actionTo && (
            <Link
              to={actionTo}
              className="inline-flex items-center justify-center gap-2 px-4 py-2 text-sm font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover transition-colors whitespace-nowrap shrink-0"
            >
              {actionLabel}
            </Link>
          )}
          {actionLabel && !actionTo && onAction && (
            <button
              type="button"
              onClick={onAction}
              className="inline-flex items-center justify-center gap-2 px-4 py-2 text-sm font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              {actionLabel}
            </button>
          )}
          {secondaryActionLabel && onSecondaryAction && (
            <button
              type="button"
              onClick={onSecondaryAction}
              className="inline-flex items-center justify-center gap-2 px-4 py-2 text-sm font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              {secondaryActionLabel}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

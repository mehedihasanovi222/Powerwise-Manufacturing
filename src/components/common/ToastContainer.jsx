import { X, CheckCircle2, AlertTriangle, Info } from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';

export function ToastContainer() {
  const { toasts, dismissToast } = useAppContext();
  if (toasts.length === 0) return null;

  return (
    <div
      className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-sm w-full pointer-events-none px-4 sm:px-0 no-print"
      aria-live="polite"
    >
      {toasts.map((toast) => {
        const Icon =
          toast.variant === 'success'
            ? CheckCircle2
            : toast.variant === 'warning'
              ? AlertTriangle
              : Info;
        const iconColor =
          toast.variant === 'success'
            ? 'text-pw-accent'
            : toast.variant === 'warning'
              ? 'text-pw-warn'
              : 'text-pw-slate';

        return (
          <div
            key={toast.id}
            className="pointer-events-auto flex items-start gap-2.5 px-3.5 py-3 bg-pw-surface border border-pw-border-strong rounded-lg shadow-md text-sm text-pw-ink"
          >
            <Icon className={`w-4 h-4 shrink-0 mt-0.5 ${iconColor}`} aria-hidden="true" />
            <p className="flex-1 text-xs leading-relaxed">{toast.message}</p>
            <button
              type="button"
              onClick={() => dismissToast(toast.id)}
              aria-label="Dismiss notification"
              className="text-pw-ink-muted hover:text-pw-ink shrink-0 cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
}

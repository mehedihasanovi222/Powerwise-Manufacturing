import { useEffect } from 'react';
import { X } from 'lucide-react';

export function Modal({ open, title, description, onClose, children, footer, maxWidth = 'max-w-lg', bodyRef = null }) {
  useEffect(() => {
    if (!open) return;
    const handleKey = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-pw-ink/35 pw-print-modal-root"
      role="dialog"
      aria-modal="true"
      aria-labelledby="modal-dialog-title"
      onClick={onClose}
    >
      <div
        className={`w-full ${maxWidth} bg-pw-surface border border-pw-border rounded-lg shadow-lg overflow-hidden pw-print-modal-dialog`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 px-5 py-4 border-b border-pw-border">
          <div className="min-w-0">
            <h2 id="modal-dialog-title" className="text-base font-display font-semibold text-pw-ink">
              {title}
            </h2>
            {description && (
              <p className="mt-1 text-sm text-pw-ink-secondary leading-relaxed">{description}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close dialog"
            className="p-1.5 text-pw-ink-muted hover:text-pw-ink hover:bg-pw-subtle rounded-md transition-colors shrink-0 cursor-pointer no-print"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
        <div ref={bodyRef} className="px-5 py-4 max-h-[75vh] overflow-y-auto pw-print-modal-body">{children}</div>
        {footer && (
          <div className="flex flex-wrap items-center justify-end gap-2.5 px-5 py-3.5 bg-pw-subtle/60 border-t border-pw-border no-print">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}

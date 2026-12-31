import { useState, useRef, useEffect } from 'react';
import { Bell, CheckCheck, Trash2 } from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';
import { formatDateTime } from '../../utils/formatters.js';

export function NotificationPanel() {
  const {
    notifications,
    unreadNotificationCount,
    markAllNotificationsRead,
    clearNotifications,
    preferences,
  } = useAppContext();
  const [open, setOpen] = useState(false);
  const panelRef = useRef(null);

  useEffect(() => {
    if (!open) return;
    const onOutside = (e) => {
      if (panelRef.current && !panelRef.current.contains(e.target)) setOpen(false);
    };
    const onKey = (e) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onOutside);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onOutside);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  return (
    <div className="relative" ref={panelRef}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-label="Open notifications"
        aria-expanded={open}
        className="relative inline-flex items-center justify-center w-9 h-9 text-pw-ink-secondary hover:text-pw-ink hover:bg-pw-subtle rounded-md transition-colors cursor-pointer"
      >
        <Bell className="w-4 h-4" strokeWidth={1.8} aria-hidden="true" />
        {unreadNotificationCount > 0 && (
          <span className="absolute -top-0.5 -right-0.5 min-w-[16px] h-4 px-1 flex items-center justify-center text-[10px] font-mono font-semibold text-white bg-pw-accent rounded-full">
            {unreadNotificationCount > 9 ? '9+' : unreadNotificationCount}
          </span>
        )}
      </button>

      {open && (
        <div className="fixed left-4 right-4 top-16 sm:absolute sm:left-auto sm:right-0 sm:top-auto sm:mt-2 sm:w-96 bg-pw-surface border border-pw-border rounded-lg shadow-lg z-40 overflow-hidden">
          <div className="flex items-center justify-between px-4 py-3 border-b border-pw-border">
            <h3 className="text-sm font-display font-semibold text-pw-ink">
              Notifications
            </h3>
            {notifications.length > 0 && (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={markAllNotificationsRead}
                  className="inline-flex items-center gap-1 text-xs font-medium text-pw-accent hover:text-pw-accent-hover cursor-pointer"
                >
                  <CheckCheck className="w-3.5 h-3.5" aria-hidden="true" />
                  Mark read
                </button>
                <button
                  type="button"
                  onClick={clearNotifications}
                  className="inline-flex items-center gap-1 text-xs font-medium text-pw-ink-muted hover:text-pw-danger cursor-pointer"
                  aria-label="Clear notifications"
                >
                  <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                </button>
              </div>
            )}
          </div>

          <div className="max-h-80 overflow-y-auto divide-y divide-pw-border">
            {notifications.length === 0 ? (
              <div className="px-4 py-8 text-center">
                <p className="text-sm font-medium text-pw-ink">No notifications</p>
                <p className="mt-1 text-xs text-pw-ink-muted leading-relaxed">
                  Dataset uploads, quality checks, and scheduling alerts will appear here.
                </p>
              </div>
            ) : (
              notifications.map((item) => (
                <div
                  key={item.id}
                  className={`px-4 py-3 ${item.read ? 'bg-pw-surface' : 'bg-pw-subtle/60'}`}
                >
                  <div className="flex items-baseline justify-between gap-2">
                    <p className="text-xs font-semibold text-pw-ink truncate">
                      {item.title}
                    </p>
                    <span className="text-[11px] font-mono text-pw-ink-muted shrink-0">
                      {item.level === 'warning' ? 'Notice' : item.level === 'success' ? 'Done' : 'Info'}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-pw-ink-secondary leading-relaxed">
                    {item.detail}
                  </p>
                  <p className="mt-1 text-[11px] font-mono text-pw-ink-muted">
                    {formatDateTime(
                      item.timestamp,
                      preferences.workspace.dateFormat,
                      preferences.workspace.timeFormat
                    )}
                  </p>
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}

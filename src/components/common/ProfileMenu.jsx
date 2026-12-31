import { useState, useRef, useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { User, Settings, LogOut, LogIn, ChevronDown } from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';
import { useAuth } from '../../context/AuthContext.jsx';

export function ProfileMenu() {
  const { preferences } = useAppContext();
  const { isAuthenticated, user, activeMembership, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const menuRef = useRef(null);
  const navigate = useNavigate();

  const displayName = isAuthenticated
    ? user?.full_name || user?.email || 'Operations Manager'
    : preferences.profile.displayName || 'Operations Manager';
  const secondaryLine = isAuthenticated
    ? user?.email || activeMembership?.role_name || ''
    : preferences.profile.email || preferences.profile.role || '';
  const roleLine = isAuthenticated ? activeMembership?.role_name || user?.job_title || '' : '';

  useEffect(() => {
    if (!open) return;
    const onOutside = (e) => {
      if (menuRef.current && !menuRef.current.contains(e.target)) setOpen(false);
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

  const handleSignOut = async () => {
    setSigningOut(true);
    try {
      await logout();
    } finally {
      setSigningOut(false);
      setOpen(false);
      navigate('/login', { replace: true });
    }
  };

  return (
    <div className="relative" ref={menuRef}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-label="Open account menu"
        className="inline-flex items-center gap-2 px-2.5 py-1.5 text-sm text-pw-ink hover:bg-pw-subtle rounded-md transition-colors cursor-pointer"
      >
        <span className="flex items-center justify-center w-7 h-7 bg-pw-subtle border border-pw-border rounded-md text-pw-ink-secondary shrink-0">
          <User className="w-3.5 h-3.5" aria-hidden="true" />
        </span>
        <span className="hidden sm:inline text-xs font-medium text-pw-ink whitespace-nowrap max-w-[140px] truncate">
          {displayName}
        </span>
        <ChevronDown className="w-3.5 h-3.5 text-pw-ink-muted shrink-0" aria-hidden="true" />
      </button>

      {open && (
        <div className="absolute right-0 mt-2 w-64 bg-pw-surface border border-pw-border rounded-lg shadow-lg z-40 overflow-hidden">
          <div className="px-4 py-3 border-b border-pw-border">
            <p className="text-sm font-medium text-pw-ink truncate">{displayName}</p>
            {secondaryLine && (
              <p className="mt-0.5 text-xs text-pw-ink-muted truncate">{secondaryLine}</p>
            )}
            {roleLine && (
              <p className="mt-1 text-[11px] font-medium text-pw-accent truncate">{roleLine}</p>
            )}
          </div>
          <div className="py-1">
            <Link
              to="/settings"
              onClick={() => setOpen(false)}
              className="flex items-center gap-2.5 px-4 py-2 text-sm text-pw-ink-secondary hover:text-pw-ink hover:bg-pw-subtle transition-colors"
            >
              <Settings className="w-4 h-4" aria-hidden="true" />
              Settings
            </Link>
            {isAuthenticated ? (
              <button
                type="button"
                disabled={signingOut}
                onClick={handleSignOut}
                className="w-full flex items-center gap-2.5 px-4 py-2 text-sm text-pw-ink-secondary hover:text-pw-ink hover:bg-pw-subtle disabled:opacity-60 transition-colors cursor-pointer"
              >
                <LogOut className="w-4 h-4" aria-hidden="true" />
                {signingOut ? 'Signing Out...' : 'Sign Out'}
              </button>
            ) : (
              <Link
                to="/login"
                onClick={() => setOpen(false)}
                className="flex items-center gap-2.5 px-4 py-2 text-sm text-pw-ink-secondary hover:text-pw-ink hover:bg-pw-subtle transition-colors"
              >
                <LogIn className="w-4 h-4" aria-hidden="true" />
                Sign In
              </Link>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

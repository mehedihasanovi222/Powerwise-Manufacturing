import { NavLink } from 'react-router-dom';
import {
  LayoutDashboard,
  BarChart3,
  TrendingUp,
  Activity,
  CalendarClock,
  Database,
  FileText,
  Settings,
  X,
  Zap,
} from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';

export const NAV_ITEMS = [
  { to: '/dashboard', label: 'Overview', icon: LayoutDashboard },
  { to: '/energy-analytics', label: 'Energy Analytics', icon: BarChart3 },
  { to: '/demand-forecast', label: 'Demand Forecast', icon: TrendingUp },
  { to: '/anomaly-detection', label: 'Anomaly Detection', icon: Activity },
  { to: '/production-planner', label: 'Production Planner', icon: CalendarClock },
  { to: '/data-management', label: 'Data Management', icon: Database },
  { to: '/reports', label: 'Reports', icon: FileText },
  { to: '/settings', label: 'Settings', icon: Settings },
];

export function Sidebar({ mobileOpen, onCloseMobile }) {
  const { activeDataset, preferences } = useAppContext();

  const navContent = (
    <div className="flex flex-col h-full bg-pw-surface border-r border-pw-border">
      {/* Brand mark */}
      <div className="flex items-center justify-between h-14 px-5 border-b border-pw-border shrink-0">
        <NavLink
          to="/dashboard"
          onClick={onCloseMobile}
          className="flex items-center gap-2.5 text-pw-ink hover:opacity-90 transition-opacity"
        >
          <span className="flex items-center justify-center w-7 h-7 bg-pw-accent text-white rounded-md shrink-0">
            <Zap className="w-4 h-4" strokeWidth={2.1} aria-hidden="true" />
          </span>
          <span className="font-display font-bold text-base tracking-tight whitespace-nowrap">
            PowerWise
          </span>
        </NavLink>
        <button
          type="button"
          onClick={onCloseMobile}
          aria-label="Close navigation menu"
          className="lg:hidden p-1.5 text-pw-ink-muted hover:text-pw-ink rounded-md cursor-pointer"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      {/* Primary navigation */}
      <nav aria-label="Primary" className="flex-1 overflow-y-auto px-3 py-4 space-y-1">
        {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            onClick={onCloseMobile}
            className={({ isActive }) =>
              `flex items-center gap-3 px-3 py-2 text-sm font-medium rounded-md transition-colors whitespace-nowrap ${
                isActive
                  ? 'bg-pw-accent-soft text-pw-accent'
                  : 'text-pw-ink-secondary hover:text-pw-ink hover:bg-pw-subtle'
              }`
            }
          >
            <Icon className="w-4 h-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
            <span className="truncate">{label}</span>
          </NavLink>
        ))}
      </nav>

      {/* Clean workspace summary footer */}
      <div className="px-4 py-3.5 border-t border-pw-border text-xs text-pw-ink-muted space-y-1.5 shrink-0">
        <div className="flex items-center justify-between gap-2">
          <span>Active Dataset</span>
          <span className="font-medium text-pw-ink truncate max-w-[120px]" title={activeDataset?.name || 'None'}>
            {activeDataset ? activeDataset.name : 'None'}
          </span>
        </div>
        <div className="flex items-center justify-between gap-2">
          <span>Display Unit</span>
          <span className="font-mono font-medium text-pw-ink">
            {preferences.workspace.energyUnit}
          </span>
        </div>
      </div>
    </div>
  );

  return (
    <>
      <aside className="hidden lg:block w-60 xl:w-64 shrink-0 h-screen sticky top-0 no-print">
        {navContent}
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex no-print" role="dialog" aria-modal="true" aria-label="Navigation menu">
          <div
            className="fixed inset-0 bg-pw-ink/35"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <aside className="relative z-10 w-64 max-w-[82vw] h-full shadow-xl">
            {navContent}
          </aside>
        </div>
      )}
    </>
  );
}

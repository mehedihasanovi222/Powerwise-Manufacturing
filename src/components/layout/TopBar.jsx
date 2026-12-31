import { useLocation, Link } from 'react-router-dom';
import { Menu, ChevronRight, Sparkles, Building2, Factory } from 'lucide-react';
import { NotificationPanel } from '../common/NotificationPanel.jsx';
import { ProfileMenu } from '../common/ProfileMenu.jsx';
import { NAV_ITEMS } from './Sidebar.jsx';
import { useAuth } from '../../context/AuthContext.jsx';

export function TopBar({ onOpenMobile, onOpenAdvisor }) {
  const location = useLocation();
  const current = NAV_ITEMS.find((item) => location.pathname.startsWith(item.to));
  const {
    isAuthenticated,
    memberships,
    activeOrganizationId,
    selectOrganization,
    facilities,
    activeFacilityId,
    selectFacility,
  } = useAuth();

  return (
    <header className="sticky top-0 z-30 h-14 bg-pw-surface/95 backdrop-blur border-b border-pw-border px-4 sm:px-6 flex items-center justify-between gap-4 no-print">
      <div className="flex items-center gap-3 min-w-0">
        <button
          type="button"
          onClick={onOpenMobile}
          aria-label="Open navigation menu"
          className="lg:hidden p-1.5 -ml-1.5 text-pw-ink-secondary hover:text-pw-ink hover:bg-pw-subtle rounded-md cursor-pointer shrink-0"
        >
          <Menu className="w-5 h-5" />
        </button>

        <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-sm min-w-0">
          <Link
            to="/dashboard"
            className="text-pw-ink-muted hover:text-pw-ink transition-colors whitespace-nowrap shrink-0 hidden sm:inline"
          >
            PowerWise
          </Link>
          <ChevronRight className="w-3.5 h-3.5 text-pw-border-strong shrink-0 hidden sm:inline" aria-hidden="true" />
          <span className="font-medium text-pw-ink truncate">
            {current ? current.label : 'Workspace'}
          </span>
        </nav>
      </div>

      <div className="flex items-center gap-2 shrink-0">
        {isAuthenticated && memberships.length > 0 && (
          <div className="hidden md:flex items-center gap-1.5">
            <label className="sr-only" htmlFor="topbar-org-select">
              Active Organization
            </label>
            <div className="relative flex items-center">
              <Building2
                className="w-3.5 h-3.5 text-pw-ink-muted absolute left-2.5 pointer-events-none"
                aria-hidden="true"
              />
              <select
                id="topbar-org-select"
                value={activeOrganizationId || ''}
                onChange={(e) => selectOrganization(e.target.value)}
                className="h-8 pl-7 pr-6 text-xs font-medium text-pw-ink bg-pw-subtle border border-pw-border rounded-md hover:border-pw-border-strong focus:outline-none max-w-[170px] truncate cursor-pointer"
              >
                {memberships.map((m) => (
                  <option key={m.organization_id} value={m.organization_id}>
                    {m.organization_name}
                  </option>
                ))}
              </select>
            </div>

            {facilities.length > 0 && (
              <>
                <label className="sr-only" htmlFor="topbar-facility-select">
                  Active Facility
                </label>
                <div className="relative flex items-center">
                  <Factory
                    className="w-3.5 h-3.5 text-pw-ink-muted absolute left-2.5 pointer-events-none"
                    aria-hidden="true"
                  />
                  <select
                    id="topbar-facility-select"
                    value={activeFacilityId || ''}
                    onChange={(e) => selectFacility(e.target.value)}
                    className="h-8 pl-7 pr-6 text-xs font-medium text-pw-ink bg-pw-subtle border border-pw-border rounded-md hover:border-pw-border-strong focus:outline-none max-w-[160px] truncate cursor-pointer"
                  >
                    {facilities.map((f) => (
                      <option key={f.id} value={f.id}>
                        {f.name}
                      </option>
                    ))}
                  </select>
                </div>
              </>
            )}
          </div>
        )}

        {onOpenAdvisor && (
          <button
            type="button"
            onClick={onOpenAdvisor}
            className="inline-flex items-center gap-1.5 h-8 px-2.5 sm:px-3 text-xs font-medium text-pw-accent bg-pw-accent-soft border border-pw-accent-border rounded-md hover:bg-[#DFECE4] transition-colors whitespace-nowrap"
          >
            <Sparkles className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <span className="hidden sm:inline">AI Advisor</span>
          </button>
        )}
        <NotificationPanel />
        <ProfileMenu />
      </div>
    </header>
  );
}

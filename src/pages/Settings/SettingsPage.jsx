import { useState, useEffect } from 'react';
import { Save, RotateCcw } from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';
import { useDocumentTitle } from '../../hooks/useDocumentTitle.js';
import { isValidEmail } from '../../utils/validators.js';
import { PageHeader } from '../../components/common/PageHeader.jsx';
import { FormField } from '../../components/forms/FormField.jsx';
import { SelectField } from '../../components/forms/SelectField.jsx';
import { ConfirmDialog } from '../../components/common/ConfirmDialog.jsx';

export function SettingsPage() {
  useDocumentTitle('Settings');
  const { preferences, updatePreferences, resetPreferences } = useAppContext();

  const [profile, setProfile] = useState(preferences.profile);
  const [profileError, setProfileError] = useState('');
  const [workspace, setWorkspace] = useState(preferences.workspace);
  const [workspaceError, setWorkspaceError] = useState('');
  const [notifications, setNotifications] = useState(preferences.notifications);
  const [confirmResetOpen, setConfirmResetOpen] = useState(false);

  useEffect(() => {
    setProfile(preferences.profile);
    setWorkspace(preferences.workspace);
    setNotifications(preferences.notifications);
  }, [preferences]);

  const handleSaveProfile = (e) => {
    e.preventDefault();
    if (profile.email && !isValidEmail(profile.email)) {
      setProfileError('Enter a valid email address format.');
      return;
    }
    setProfileError('');
    updatePreferences('profile', profile);
  };

  const handleSaveWorkspace = (e) => {
    e.preventDefault();
    const rawLimit = workspace.demandLimitKw ?? '';
    if (rawLimit !== '') {
      const parsed = Number(rawLimit);
      if (!Number.isFinite(parsed) || parsed <= 0) {
        setWorkspaceError('Enter a contracted demand limit greater than 0 kW.');
        return;
      }
    }
    setWorkspaceError('');
    updatePreferences('workspace', workspace);
  };

  const handleToggleNotification = (key) => {
    const next = { ...notifications, [key]: !notifications[key] };
    setNotifications(next);
    updatePreferences('notifications', next);
  };

  const handleConfirmReset = () => {
    resetPreferences();
    setProfile({
      displayName: 'Operations Manager',
      email: '',
      role: '',
      organization: '',
    });
    setWorkspace({
      workspaceName: 'PowerWise Workspace',
      energyUnit: 'kWh',
      dateFormat: 'YYYY-MM-DD',
      timeFormat: '24h',
      demandLimitKw: '',
    });
    setNotifications({
      anomalyAlerts: true,
      forecastUpdates: true,
      operationalNotices: true,
    });
    setConfirmResetOpen(false);
  };

  return (
    <div className="space-y-6 max-w-4xl">
      <PageHeader
        title="Settings"
        description="Configure profile details, display units, date formatting, and notification preferences."
        actions={
          <button
            type="button"
            onClick={() => setConfirmResetOpen(true)}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle cursor-pointer"
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            Reset Defaults
          </button>
        }
      />

      {/* Profile Preferences */}
      <form onSubmit={handleSaveProfile} className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-4">
        <h2 className="text-sm font-display font-semibold text-pw-ink">
          Profile Preferences
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <FormField
            id="st-display-name"
            label="Display Name"
            value={profile.displayName}
            onChange={(e) => setProfile((p) => ({ ...p, displayName: e.target.value }))}
          />
          <FormField
            id="st-email"
            label="Email Address"
            type="email"
            value={profile.email}
            onChange={(e) => {
              setProfile((p) => ({ ...p, email: e.target.value }));
              setProfileError('');
            }}
            placeholder="name@company.com"
            hint="Stored locally for display only — email verification is not active."
            error={profileError}
          />
          <FormField
            id="st-org"
            label="Organization / Manufacturing Facility"
            value={profile.organization}
            onChange={(e) => setProfile((p) => ({ ...p, organization: e.target.value }))}
            placeholder="Facility name"
          />
          <FormField
            id="st-role"
            label="Job Role"
            value={profile.role}
            onChange={(e) => setProfile((p) => ({ ...p, role: e.target.value }))}
            placeholder="e.g. Plant Manager"
          />
        </div>
        <button
          type="submit"
          className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover cursor-pointer"
        >
          <Save className="w-3.5 h-3.5" aria-hidden="true" />
          Save Profile
        </button>
      </form>

      {/* Workspace Preferences */}
      <form onSubmit={handleSaveWorkspace} className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-4">
        <h2 className="text-sm font-display font-semibold text-pw-ink">
          Workspace Preferences
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <FormField
            id="st-workspace-name"
            label="Workspace Name"
            value={workspace.workspaceName}
            onChange={(e) => setWorkspace((w) => ({ ...w, workspaceName: e.target.value }))}
          />
          <SelectField
            id="st-energy-unit"
            label="Energy Measurement Unit"
            value={workspace.energyUnit}
            onChange={(e) => setWorkspace((w) => ({ ...w, energyUnit: e.target.value }))}
            options={[
              { value: 'kWh', label: 'Kilowatt-hours (kWh)' },
              { value: 'MWh', label: 'Megawatt-hours (MWh)' },
              { value: 'GJ', label: 'Gigajoules (GJ)' },
            ]}
            hint="Updates KPI and chart units across PowerWise."
          />
          <SelectField
            id="st-date-format"
            label="Date Format"
            value={workspace.dateFormat}
            onChange={(e) => setWorkspace((w) => ({ ...w, dateFormat: e.target.value }))}
            options={[
              { value: 'YYYY-MM-DD', label: 'ISO (YYYY-MM-DD)' },
              { value: 'DD/MM/YYYY', label: 'Day / Month / Year (DD/MM/YYYY)' },
              { value: 'MM/DD/YYYY', label: 'Month / Day / Year (MM/DD/YYYY)' },
            ]}
          />
          <SelectField
            id="st-time-format"
            label="Time Format"
            value={workspace.timeFormat}
            onChange={(e) => setWorkspace((w) => ({ ...w, timeFormat: e.target.value }))}
            options={[
              { value: '24h', label: '24-hour clock' },
              { value: '12h', label: '12-hour clock (AM/PM)' },
            ]}
          />
          <FormField
            id="st-demand-limit"
            label="Contracted Demand Limit"
            type="number"
            min="0.1"
            step="any"
            unit="kW"
            value={workspace.demandLimitKw ?? ''}
            onChange={(e) => {
              setWorkspace((w) => ({ ...w, demandLimitKw: e.target.value }));
              if (workspaceError) setWorkspaceError('');
            }}
            placeholder="Optional"
            error={workspaceError}
            hint="Used to screen peaks in Demand Forecast and prefill Production Planner."
          />
        </div>
        <button
          type="submit"
          className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover cursor-pointer"
        >
          <Save className="w-3.5 h-3.5" aria-hidden="true" />
          Save Workspace
        </button>
      </form>

      {/* Notification Preferences */}
      <section className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-3">
        <div>
          <h2 className="text-sm font-display font-semibold text-pw-ink">
            Notification Preferences
          </h2>
          <p className="mt-1 text-xs text-pw-ink-muted">
            Preferences control in-app workspace notices only. External email or SMS delivery is not active.
          </p>
        </div>
        <div className="divide-y divide-pw-border">
          {[
            {
              key: 'anomalyAlerts',
              title: 'Energy Anomaly Notifications',
              desc: 'Receive alerts when unusual electricity consumption is detected.',
            },
            {
              key: 'forecastUpdates',
              title: 'Forecast Notifications',
              desc: 'Receive updates when demand forecasts are ready to review.',
            },
            {
              key: 'operationalNotices',
              title: 'Operational Alerts',
              desc: 'Show notifications for dataset quality issues and production constraint alerts.',
            },
          ].map((item) => (
            <label
              key={item.key}
              className="flex items-start justify-between gap-4 py-3 cursor-pointer"
            >
              <div>
                <p className="text-sm font-medium text-pw-ink">{item.title}</p>
                <p className="text-xs text-pw-ink-secondary mt-0.5">{item.desc}</p>
              </div>
              <input
                type="checkbox"
                checked={Boolean(notifications[item.key])}
                onChange={() => handleToggleNotification(item.key)}
                className="w-4 h-4 mt-1 rounded border-pw-border accent-[#1B5E42] shrink-0 cursor-pointer"
              />
            </label>
          ))}
        </div>
      </section>

      <ConfirmDialog
        open={confirmResetOpen}
        title="Reset preferences?"
        message="This restores all profile, workspace, and notification preferences to their defaults."
        confirmLabel="Reset Defaults"
        variant="primary"
        onCancel={() => setConfirmResetOpen(false)}
        onConfirm={handleConfirmReset}
      />
    </div>
  );
}

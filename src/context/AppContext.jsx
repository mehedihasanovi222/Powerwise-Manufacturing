import { createContext, useContext, useState, useMemo, useCallback, useEffect } from 'react';
import { useLocalStorage } from '../hooks/useLocalStorage.js';
import { computeEnergySummary, getFilterOptions } from '../utils/dataAnalytics.js';
import { isBackendConfigured } from '../services/api.js';
import { useAuth } from './AuthContext.jsx';

const DEFAULT_PREFERENCES = {
  profile: {
    displayName: 'Operations Manager',
    email: '',
    role: '',
    organization: '',
  },
  workspace: {
    workspaceName: 'PowerWise Workspace',
    energyUnit: 'kWh',
    dateFormat: 'YYYY-MM-DD',
    timeFormat: '24h',
    demandLimitKw: '',
  },
  notifications: {
    anomalyAlerts: true,
    forecastUpdates: true,
    operationalNotices: true,
  },
};

const AppContext = createContext(null);

export function AppProvider({ children }) {
  const { activeOrganizationId } = useAuth();
  const [datasets, setDatasets] = useState([]);
  const [activeDatasetId, setActiveDatasetIdRaw] = useState(null);
  const [forecastResult, setForecastResult] = useState(null);
  const [anomalyResult, setAnomalyResult] = useState(null);
  const [anomalyNotes, setAnomalyNotes] = useState({});
  const [anomalyClassifications, setAnomalyClassifications] = useState({});
  const [productionEvaluations, setProductionEvaluations] = useState([]);
  const [latestScheduleRunId, setLatestScheduleRunId] = useState(null);
  const [preferences, setPreferences] = useLocalStorage('powerwise_preferences_v1', DEFAULT_PREFERENCES);
  const [notifications, setNotifications] = useState([]);
  const [toasts, setToasts] = useState([]);

  // Clear organization-scoped transient results whenever the active organization changes
  useEffect(() => {
    setForecastResult(null);
    setAnomalyResult(null);
    setLatestScheduleRunId(null);
  }, [activeOrganizationId]);

  // Migrate any legacy placeholder identity stored in browser localStorage
  useEffect(() => {
    if (
      preferences?.profile?.displayName === 'Workspace Reviewer' ||
      preferences?.profile?.role === 'Frontend Review Session' ||
      preferences?.workspace?.workspaceName === 'PowerWise Manufacturing Workspace'
    ) {
      setPreferences((prev) => ({
        ...prev,
        profile: {
          ...prev.profile,
          displayName:
            prev.profile.displayName === 'Workspace Reviewer' ? 'Operations Manager' : prev.profile.displayName,
          role: prev.profile.role === 'Frontend Review Session' ? '' : prev.profile.role,
        },
        workspace: {
          ...prev.workspace,
          workspaceName:
            prev.workspace.workspaceName === 'PowerWise Manufacturing Workspace'
              ? 'PowerWise Workspace'
              : prev.workspace.workspaceName,
        },
      }));
    }
  }, [preferences, setPreferences]);

  const backendConnected = isBackendConfigured();

  const setActiveDatasetId = useCallback(
    (id) => {
      if (activeDatasetId !== id) {
        setForecastResult(null);
        setAnomalyResult(null);
      }
      setActiveDatasetIdRaw(id);
    },
    [activeDatasetId]
  );

  const pushToast = useCallback((message, variant = 'info') => {
    const id = `toast-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    setToasts((prev) => [...prev, { id, message, variant }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
    }, 4500);
  }, []);

  const dismissToast = useCallback((id) => {
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const addNotification = useCallback(
    (title, detail, level = 'info', category = 'operationalNotices') => {
      if (category && preferences?.notifications?.[category] === false) {
        return;
      }
      const entry = {
        id: `notif-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        title,
        detail,
        level,
        category,
        timestamp: new Date().toISOString(),
        read: false,
      };
      setNotifications((prev) => [entry, ...prev].slice(0, 30));
    },
    [preferences]
  );

  const setAnomalyNote = useCallback((noteKey, noteText) => {
    setAnomalyNotes((prev) => ({
      ...prev,
      [noteKey]: noteText,
    }));
  }, []);

  const setAnomalyClassification = useCallback((key, classification) => {
    setAnomalyClassifications((prev) => ({
      ...prev,
      [key]: classification,
    }));
  }, []);

  const markAllNotificationsRead = useCallback(() => {
    setNotifications((prev) => prev.map((n) => ({ ...n, read: true })));
  }, []);

  const clearNotifications = useCallback(() => {
    setNotifications([]);
  }, []);

  const addDataset = useCallback(
    (parsedDataset) => {
      setDatasets((prev) => [parsedDataset, ...prev]);
      setActiveDatasetIdRaw(parsedDataset.id);
      setForecastResult(null);
      setAnomalyResult(null);
      const issueCount = parsedDataset.validation?.issues?.length || 0;
      addNotification(
        `Dataset uploaded: ${parsedDataset.name}`,
        issueCount > 0
          ? `${parsedDataset.recordCount.toLocaleString()} records processed with ${issueCount} validation issue(s).`
          : `${parsedDataset.recordCount.toLocaleString()} records passed quality checks.`,
        issueCount > 0 ? 'warning' : 'success'
      );
      pushToast(
        issueCount > 0
          ? `Uploaded ${parsedDataset.name} — review validation notices.`
          : `Uploaded and validated ${parsedDataset.name}.`,
        issueCount > 0 ? 'warning' : 'success'
      );
    },
    [addNotification, pushToast]
  );

  const updateDataset = useCallback(
    (updatedDataset, noticeMessage = null, clearResults = true) => {
      setDatasets((prev) =>
        prev.map((d) => (d.id === updatedDataset.id ? updatedDataset : d))
      );
      if (clearResults) {
        if (forecastResult?.datasetId === updatedDataset.id) setForecastResult(null);
        if (anomalyResult?.datasetId === updatedDataset.id) setAnomalyResult(null);
      }
      if (noticeMessage) {
        pushToast(noticeMessage, 'success');
      }
    },
    [forecastResult, anomalyResult, pushToast]
  );

  const removeDataset = useCallback(
    (datasetId) => {
      const target = datasets.find((d) => d.id === datasetId);
      if (!target) return;
      const remaining = datasets.filter((d) => d.id !== datasetId);
      setDatasets(remaining);

      if (activeDatasetId === datasetId || (!activeDatasetId && datasets[0]?.id === datasetId)) {
        setActiveDatasetIdRaw(remaining.length > 0 ? remaining[0].id : null);
        setForecastResult(null);
        setAnomalyResult(null);
      }

      setAnomalyNotes((prevNotes) => {
        const next = {};
        Object.entries(prevNotes).forEach(([key, val]) => {
          if (!key.startsWith(`${datasetId}:`)) next[key] = val;
        });
        return next;
      });
      setAnomalyClassifications((prevClasses) => {
        const next = {};
        Object.entries(prevClasses).forEach(([key, val]) => {
          if (!key.startsWith(`${datasetId}:`)) next[key] = val;
        });
        return next;
      });
      addNotification('Dataset removed', `${target.name} was removed from this session.`, 'info', 'operationalNotices');
      pushToast(`Removed ${target.name}.`, 'info');
    },
    [datasets, activeDatasetId, addNotification, pushToast]
  );

  const addProductionEvaluation = useCallback(
    (plan) => {
      const record = {
        id: `plan-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        ...plan,
      };
      setProductionEvaluations((prev) => [record, ...prev].slice(0, 20));
      addNotification(
        `Schedule evaluated: ${plan.orderName}`,
        `${plan.orderStatus} — ${plan.recommended.name}.`,
        plan.overallFeasible ? 'success' : 'warning'
      );
      return record;
    },
    [addNotification]
  );

  const updatePreferences = useCallback(
    (section, updates, silent = false) => {
      setPreferences((prev) => ({
        ...prev,
        [section]: {
          ...prev[section],
          ...updates,
        },
      }));
      if (!silent) {
        pushToast('Preferences saved in this browser.', 'success');
      }
    },
    [setPreferences, pushToast]
  );

  const resetPreferences = useCallback(() => {
    setPreferences(DEFAULT_PREFERENCES);
    pushToast('Preferences reset to defaults.', 'info');
  }, [setPreferences, pushToast]);

  const activeDataset = useMemo(() => {
    if (!activeDatasetId) return datasets[0] || null;
    return datasets.find((d) => d.id === activeDatasetId) || datasets[0] || null;
  }, [datasets, activeDatasetId]);

  const activeSummary = useMemo(() => {
    if (!activeDataset) return null;
    return computeEnergySummary(activeDataset.records);
  }, [activeDataset]);

  const activeFilterOptions = useMemo(() => getFilterOptions(activeDataset), [activeDataset]);

  const unreadNotificationCount = useMemo(
    () => notifications.filter((n) => !n.read).length,
    [notifications]
  );

  const value = useMemo(
    () => ({
      datasets,
      activeDataset,
      activeDatasetId: activeDataset?.id || null,
      setActiveDatasetId,
      addDataset,
      updateDataset,
      removeDataset,
      activeSummary,
      activeFilterOptions,
      forecastResult,
      setForecastResult,
      anomalyResult,
      setAnomalyResult,
      anomalyNotes,
      setAnomalyNote,
      anomalyClassifications,
      setAnomalyClassification,
      productionEvaluations,
      addProductionEvaluation,
      latestScheduleRunId,
      setLatestScheduleRunId,
      preferences,
      updatePreferences,
      resetPreferences,
      notifications,
      unreadNotificationCount,
      addNotification,
      markAllNotificationsRead,
      clearNotifications,
      toasts,
      pushToast,
      dismissToast,
      backendConnected,
    }),
    [
      datasets,
      activeDataset,
      setActiveDatasetId,
      addDataset,
      updateDataset,
      removeDataset,
      activeSummary,
      activeFilterOptions,
      forecastResult,
      anomalyResult,
      anomalyNotes,
      setAnomalyNote,
      anomalyClassifications,
      setAnomalyClassification,
      productionEvaluations,
      addProductionEvaluation,
      latestScheduleRunId,
      preferences,
      updatePreferences,
      resetPreferences,
      notifications,
      unreadNotificationCount,
      addNotification,
      markAllNotificationsRead,
      clearNotifications,
      toasts,
      pushToast,
      dismissToast,
      backendConnected,
    ]
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useAppContext() {
  const ctx = useContext(AppContext);
  if (!ctx) {
    throw new Error('useAppContext must be used inside AppProvider');
  }
  return ctx;
}

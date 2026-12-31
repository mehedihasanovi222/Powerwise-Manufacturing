import { useState, useCallback, useMemo } from 'react';
import { Outlet } from 'react-router-dom';
import { Sidebar } from './Sidebar.jsx';
import { TopBar } from './TopBar.jsx';
import { ToastContainer } from '../common/ToastContainer.jsx';
import { AdvisorDrawer } from '../advisor/AdvisorDrawer.jsx';
import { useAuth } from '../../context/AuthContext.jsx';
import { useAppContext } from '../../context/AppContext.jsx';

export function AppLayout() {
  const { activeFacilityId } = useAuth();
  const { activeDataset, forecastResult, anomalyResult, latestScheduleRunId } = useAppContext();

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [advisorOpen, setAdvisorOpen] = useState(false);
  const [advisorInitialPrompt, setAdvisorInitialPrompt] = useState('');
  const [explicitAdvisorRefs, setExplicitAdvisorRefs] = useState(null);

  const defaultContextRefs = useMemo(() => {
    const refs = {};
    const facilityId = activeDataset?.backendFacilityId || activeFacilityId;
    if (typeof facilityId === 'string' && facilityId.trim()) {
      refs.facility_id = facilityId.trim();
    }
    if (typeof activeDataset?.backendId === 'string' && activeDataset.backendId.trim()) {
      refs.dataset_id = activeDataset.backendId.trim();
    }
    if (typeof forecastResult?.forecastRunId === 'string' && forecastResult.forecastRunId.trim()) {
      refs.forecast_run_id = forecastResult.forecastRunId.trim();
    }
    if (typeof anomalyResult?.anomalyRunId === 'string' && anomalyResult.anomalyRunId.trim()) {
      refs.anomaly_run_id = anomalyResult.anomalyRunId.trim();
    }
    if (typeof latestScheduleRunId === 'string' && latestScheduleRunId.trim()) {
      refs.schedule_run_id = latestScheduleRunId.trim();
    }
    return refs;
  }, [
    activeDataset?.backendFacilityId,
    activeDataset?.backendId,
    activeFacilityId,
    forecastResult?.forecastRunId,
    anomalyResult?.anomalyRunId,
    latestScheduleRunId,
  ]);

  const effectiveAdvisorRefs = useMemo(
    () => (explicitAdvisorRefs && Object.keys(explicitAdvisorRefs).length > 0 ? explicitAdvisorRefs : defaultContextRefs),
    [explicitAdvisorRefs, defaultContextRefs]
  );

  const openAdvisor = useCallback((prompt = '', contextRefs = null) => {
    if (typeof prompt === 'string' && prompt.trim() !== '') {
      setAdvisorInitialPrompt(prompt.trim());
    }
    setExplicitAdvisorRefs(contextRefs && typeof contextRefs === 'object' ? contextRefs : null);
    setAdvisorOpen(true);
  }, []);

  const clearInitialPrompt = useCallback(() => {
    setAdvisorInitialPrompt('');
  }, []);

  return (
    <div className="min-h-screen flex bg-pw-canvas text-pw-ink">
      <Sidebar mobileOpen={mobileMenuOpen} onCloseMobile={() => setMobileMenuOpen(false)} />

      <div className="flex-1 flex flex-col min-w-0">
        <TopBar
          onOpenMobile={() => setMobileMenuOpen(true)}
          onOpenAdvisor={() => openAdvisor('', null)}
        />

        <main className="flex-1 w-full max-w-[1400px] mx-auto px-4 sm:px-6 lg:px-8 py-6">
          <Outlet context={{ openAdvisor }} />
        </main>
      </div>

      <AdvisorDrawer
        open={advisorOpen}
        onClose={() => setAdvisorOpen(false)}
        initialPrompt={advisorInitialPrompt}
        onClearInitialPrompt={clearInitialPrompt}
        contextRefs={effectiveAdvisorRefs}
      />

      <ToastContainer />
    </div>
  );
}

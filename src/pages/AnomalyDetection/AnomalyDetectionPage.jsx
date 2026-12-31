import { useState, useMemo, useEffect } from 'react';
import { useOutletContext } from 'react-router-dom';
import {
  ResponsiveContainer,
  ComposedChart,
  Line,
  Scatter,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
} from 'recharts';
import { Activity, Filter, RotateCcw } from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';
import { useAuth } from '../../context/AuthContext.jsx';
import { useDocumentTitle } from '../../hooks/useDocumentTitle.js';
import { anomalyService } from '../../services/anomalyService.js';
import { isAuthenticatedApiReady } from '../../services/api.js';
import { runAnomalyDetection } from '../../utils/anomalyEngine.js';
import { convertEnergy, formatEnergyValue, formatDateTime } from '../../utils/formatters.js';
import { downloadCsv } from '../../utils/exportUtils.js';
import { PageHeader } from '../../components/common/PageHeader.jsx';
import { KpiCard } from '../../components/common/KpiCard.jsx';
import { ChartContainer } from '../../components/charts/ChartContainer.jsx';
import { EmptyState } from '../../components/common/EmptyState.jsx';
import { ErrorState } from '../../components/common/ErrorState.jsx';
import { StatusNotice } from '../../components/common/StatusNotice.jsx';
import { ExportControls } from '../../components/common/ExportControls.jsx';
import { DataTable } from '../../components/tables/DataTable.jsx';
import { SelectField } from '../../components/forms/SelectField.jsx';
import { FormField } from '../../components/forms/FormField.jsx';
import { AdvisorInsightCard } from '../../components/advisor/AdvisorInsightCard.jsx';

const VALID_SEVERITIES = new Set(['Low', 'Moderate', 'High']);
const VALID_CLASSIFICATIONS = new Set([
  'Unclassified',
  'Grid Disruption',
  'Backup Power Switch',
  'Equipment Issue',
  'Meter Issue',
]);

function safeDecimal(value, decimals = 4, absLimit = 999999999) {
  if (value === null || value === undefined || value === '') return null;
  const num = Number(value);
  if (!Number.isFinite(num) || Math.abs(num) > absLimit) return null;
  return Number(num.toFixed(decimals));
}

function toValidIso(ts) {
  if (!ts) return null;
  const parsed = new Date(ts);
  if (Number.isNaN(parsed.getTime())) return null;
  return parsed.toISOString();
}

const CLASSIFICATION_OPTIONS = [
  { value: 'Unclassified', label: 'Unclassified' },
  { value: 'Grid Disruption', label: 'Grid Disruption' },
  { value: 'Backup Power Switch', label: 'Backup Power Switch' },
  { value: 'Equipment Issue', label: 'Equipment Issue' },
  { value: 'Meter Issue', label: 'Meter Issue' },
];

export function AnomalyDetectionPage() {
  useDocumentTitle('Anomaly Detection');
  const {
    activeDataset,
    activeFilterOptions,
    anomalyResult,
    setAnomalyResult,
    anomalyNotes,
    setAnomalyNote,
    anomalyClassifications,
    setAnomalyClassification,
    preferences,
    addNotification,
    pushToast,
  } = useAppContext();
  const { isAuthenticated, activeOrganizationId, activeFacilityId } = useAuth();
  const outletContext = useOutletContext() || {};
  const apiReady = isAuthenticated && Boolean(activeOrganizationId) && isAuthenticatedApiReady();
  const unit = preferences.workspace.energyUnit;
  const dateFormat = preferences.workspace.dateFormat;
  const timeFormat = preferences.workspace.timeFormat;

  const [filters, setFilters] = useState({
    startDate: '',
    endDate: '',
    severity: 'all',
    direction: 'all',
    equipment: 'all',
    shift: 'all',
  });
  const [threshold, setThreshold] = useState('2.0');
  const [error, setError] = useState('');
  const [detecting, setDetecting] = useState(false);
  const [selectedEvent, setSelectedEvent] = useState(null);

  useEffect(() => {
    setSelectedEvent(null);
  }, [activeDataset?.id]);

  const handleRunDetection = async () => {
    if (detecting) return;
    setError('');
    setSelectedEvent(null);
    const result = runAnomalyDetection({
      dataset: activeDataset,
      threshold: Number(threshold),
    });

    if (!result.ok) {
      setError(result.error);
      setAnomalyResult(null);
      return;
    }

    let finalResult = {
      ...result,
      anomalyRunId: null,
      backendDatasetId: activeDataset?.backendId || null,
      backendFacilityId: activeDataset?.backendFacilityId || activeFacilityId || null,
    };

    const facilityForRun = activeDataset?.backendFacilityId || activeFacilityId;
    if (apiReady && activeDataset?.backendId && facilityForRun) {
      setDetecting(true);
      try {
        const withinLimit = result.anomalies.length <= 5000;
        const mappedEvents = withinLimit
          ? result.anomalies
              .map((a) => {
                const detectedAt = toValidIso(a.timestamp);
                const observedValue = safeDecimal(a.observedKwh, 4);
                if (!detectedAt || observedValue === null) return null;
                const noteKey = `${result.datasetId}:${a.id}`;
                const tag = anomalyClassifications[noteKey];
                const expectedValue = safeDecimal(a.expectedKwh, 4);
                const deviationScore = safeDecimal(a.score, 4, 999999);
                const deviationPct = safeDecimal(a.deviationPct, 4, 999999);
                return {
                  detected_at: detectedAt,
                  metric_name: 'energy_kwh',
                  observed_value: observedValue,
                  ...(expectedValue !== null ? { expected_value: expectedValue } : {}),
                  ...(deviationScore !== null ? { deviation_score: deviationScore } : {}),
                  ...(deviationPct !== null ? { deviation_pct: deviationPct } : {}),
                  severity: VALID_SEVERITIES.has(a.severity) ? a.severity : 'Moderate',
                  direction: a.direction === 'low' ? 'low' : 'high',
                  classification: VALID_CLASSIFICATIONS.has(tag) ? tag : 'Unclassified',
                  ...(anomalyNotes[noteKey] ? { review_notes: String(anomalyNotes[noteKey]).slice(0, 4000) } : {}),
                };
              })
              .filter(Boolean)
          : [];

        const includeInlineEvents = withinLimit && mappedEvents.length === result.anomalies.length;
        const savedRun = await anomalyService.createRun({
          facility_id: facilityForRun,
          dataset_id: activeDataset.backendId,
          method_name: 'z_score',
          result_origin: 'statistical_engine',
          status: 'completed',
          sensitivity_threshold: safeDecimal(result.threshold, 4, 9999),
          anomaly_count: includeInlineEvents ? mappedEvents.length : result.detectedCount,
          parameters_json: {
            method_description: result.method,
            threshold: result.threshold,
          },
          summary_metrics_json: {
            records_analyzed: result.recordsAnalyzed,
            detected_count: result.detectedCount,
            normal_count: result.normalCount,
            anomaly_rate_pct: safeDecimal(result.anomalyRatePct, 2, 100),
            high_severity_count: result.highSeverityCount,
            high_spike_count: result.highSpikeCount,
            low_drop_count: result.lowDropCount,
            zero_consumption_count: result.zeroConsumptionCount,
            potential_disruption_count: result.potentialDisruptionCount,
            events_persisted_count: includeInlineEvents ? mappedEvents.length : 0,
          },
          ...(includeInlineEvents ? { events: mappedEvents } : {}),
        });

        finalResult = {
          ...finalResult,
          anomalyRunId: savedRun?.id || null,
          backendFacilityId: savedRun?.facility_id || facilityForRun,
          backendDatasetId: savedRun?.dataset_id || activeDataset.backendId,
        };
      } catch (err) {
        pushToast(
          `Anomaly scan completed locally, but could not be saved to backend: ${err?.message || 'Unknown error'}`,
          'warning'
        );
      } finally {
        setDetecting(false);
      }
    }

    setAnomalyResult(finalResult);
    addNotification(
      `Anomaly scan complete: ${result.datasetName}`,
      `${result.detectedCount} flagged event(s) out of ${result.recordsAnalyzed.toLocaleString()} records.`,
      result.highSeverityCount > 0 ? 'warning' : 'success',
      'anomalyAlerts'
    );
    pushToast(
      finalResult.anomalyRunId
        ? `Analyzed and saved ${result.recordsAnalyzed.toLocaleString()} records — ${result.detectedCount} anomaly event(s) flagged.`
        : `Analyzed ${result.recordsAnalyzed.toLocaleString()} records — ${result.detectedCount} anomaly event(s) flagged.`,
      'success'
    );
  };

  const dateRangeInvalid = Boolean(filters.startDate && filters.endDate && filters.startDate > filters.endDate);

  const filteredAnomalies = useMemo(() => {
    if (!anomalyResult || dateRangeInvalid) return [];
    return anomalyResult.anomalies.filter((a) => {
      if (filters.startDate && a.timestamp && a.timestamp.slice(0, 10) < filters.startDate) return false;
      if (filters.endDate && a.timestamp && a.timestamp.slice(0, 10) > filters.endDate) return false;
      if (filters.severity !== 'all' && a.severity.toLowerCase() !== filters.severity) return false;
      if (filters.direction === 'high' && a.direction !== 'high') return false;
      if (filters.direction === 'low' && a.direction !== 'low' && !a.isZeroConsumption) return false;
      if (filters.equipment !== 'all' && a.equipment !== filters.equipment) return false;
      if (filters.shift !== 'all' && a.shift !== filters.shift) return false;
      return true;
    });
  }, [anomalyResult, filters, dateRangeInvalid]);

  const overlaySeries = useMemo(() => {
    if (!anomalyResult) return [];
    return anomalyResult.records.slice(0, 300).map((r) => ({
      label: r.label,
      observed: convertEnergy(r.observedKwh, unit),
      anomalyMarker: r.isAnomaly ? convertEnergy(r.observedKwh, unit) : null,
      baseline: convertEnergy(r.expectedKwh, unit),
    }));
  }, [anomalyResult, unit]);

  const timelineSeries = useMemo(() => {
    return filteredAnomalies.slice(0, 100).map((a) => ({
      label: a.label,
      score: a.score,
    }));
  }, [filteredAnomalies]);

  const handleExportCsv = () => {
    if (filteredAnomalies.length === 0) return;
    const headers = [
      'timestamp',
      'equipment',
      'shift',
      `observed_${unit.toLowerCase()}`,
      `baseline_${unit.toLowerCase()}`,
      `deviation_${unit.toLowerCase()}`,
      'deviation_pct',
      'anomaly_score',
      'direction',
      'potential_disruption',
      'severity',
      'classification',
      'status',
      'review_notes',
    ];
    const rows = filteredAnomalies.map((a) => {
      const noteKey = `${anomalyResult?.datasetId}:${a.id}`;
      return {
        timestamp: a.timestamp || a.rawTimestamp || `Row ${a.rowIndex}`,
        equipment: a.equipment,
        shift: a.shift,
        [`observed_${unit.toLowerCase()}`]: convertEnergy(a.observedKwh, unit)?.toFixed(3),
        [`baseline_${unit.toLowerCase()}`]: convertEnergy(a.expectedKwh, unit)?.toFixed(3),
        [`deviation_${unit.toLowerCase()}`]: convertEnergy(a.deviationKwh, unit)?.toFixed(3),
        deviation_pct: a.deviationPct !== null ? a.deviationPct.toFixed(1) : '',
        anomaly_score: a.score,
        direction: a.isZeroConsumption ? 'Zero Load' : a.direction === 'low' ? 'Low Drop' : 'High Spike',
        potential_disruption: a.isPotentialDisruption ? 'Yes (unconfirmed)' : 'No',
        severity: a.severity,
        classification: anomalyClassifications[noteKey] || 'Unclassified',
        status: a.status,
        review_notes: anomalyNotes[noteKey] || '',
      };
    });
    const exported = downloadCsv(headers, rows, `powerwise_anomalies_${anomalyResult?.datasetName || 'export'}`);
    if (exported) {
      pushToast(`Exported ${rows.length} flagged record(s) to CSV.`, 'success');
    } else {
      pushToast('Unable to export CSV file in this browser.', 'warning');
    }
  };

  const columns = useMemo(
    () => [
      {
        key: 'timestamp',
        label: 'Timestamp',
        mono: true,
        sortValue: (r) => r.timestampMs ?? r.rowIndex,
        render: (r) =>
          r.timestamp
            ? formatDateTime(r.timestamp, dateFormat, timeFormat)
            : r.rawTimestamp || `Row ${r.rowIndex}`,
      },
      { key: 'equipment', label: 'Equipment / Machine' },
      {
        key: 'observedKwh',
        label: `Observed (${unit})`,
        align: 'right',
        render: (r) => formatEnergyValue(r.observedKwh, unit),
      },
      {
        key: 'expectedKwh',
        label: `Baseline (${unit})`,
        align: 'right',
        render: (r) => formatEnergyValue(r.expectedKwh, unit),
      },
      {
        key: 'deviationPct',
        label: 'Deviation',
        align: 'right',
        render: (r) =>
          r.deviationPct !== null
            ? `${r.deviationPct >= 0 ? '+' : ''}${r.deviationPct.toFixed(1)}%`
            : `${formatEnergyValue(r.deviationKwh, unit)} ${unit}`,
      },
      { key: 'score', label: 'Anomaly Score', align: 'right' },
      {
        key: 'direction',
        label: 'Pattern',
        render: (r) => (
          <span
            className={`font-medium ${
              r.isZeroConsumption || r.direction === 'low' ? 'text-pw-slate' : 'text-pw-warn'
            }`}
          >
            {r.isZeroConsumption
              ? 'Zero Load (check supply)'
              : r.direction === 'low'
                ? r.isSuddenDrop
                  ? 'Sudden Drop'
                  : 'Low Drop'
                : 'High Spike'}
          </span>
        ),
      },
      {
        key: 'severity',
        label: 'Severity',
        render: (r) => (
          <span
            className={`font-medium ${
              r.severity === 'High'
                ? 'text-pw-danger'
                : r.severity === 'Moderate'
                  ? 'text-pw-warn'
                  : 'text-pw-slate'
            }`}
          >
            {r.severity}
          </span>
        ),
      },
      {
        key: 'classification',
        label: 'Review Tag',
        sortValue: (r) => anomalyClassifications[`${anomalyResult?.datasetId}:${r.id}`] || 'Unclassified',
        render: (r) => anomalyClassifications[`${anomalyResult?.datasetId}:${r.id}`] || 'Unclassified',
      },
    ],
    [unit, dateFormat, timeFormat, anomalyClassifications, anomalyResult?.datasetId]
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Energy Anomaly Detection"
        description="Identify unusual electricity consumption patterns relative to statistical baselines and investigate deviations."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleRunDetection}
              disabled={!activeDataset || detecting}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover disabled:opacity-45 disabled:cursor-not-allowed transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              <Activity className="w-3.5 h-3.5" aria-hidden="true" />
              {detecting ? 'Saving Scan…' : 'Run Detection'}
            </button>
            <ExportControls
              onExportCsv={handleExportCsv}
              csvDisabled={filteredAnomalies.length === 0}
              disabledTitle="No flagged anomaly records to export"
            />
          </div>
        }
      />

      <StatusNotice variant="info" title="Interpretation guidance">
        Statistical anomaly flags highlight consumption values that deviate from historical baselines and should be reviewed alongside production logs. An anomaly alone does not confirm equipment failure, energy theft, or any specific root cause.
      </StatusNotice>

      {error && <ErrorState title="Unable to run anomaly detection" message={error} />}

      {/* KPI Metrics */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6 gap-4">
        <KpiCard
          label="Records Analyzed"
          value={anomalyResult ? anomalyResult.recordsAnalyzed.toLocaleString() : null}
          context={anomalyResult ? anomalyResult.method : undefined}
          unavailableLabel={
            activeDataset
              ? `${activeDataset.recordCount.toLocaleString()} uploaded (run detection)`
              : 'Dataset required'
          }
        />
        <KpiCard
          label="Detected Anomalies"
          value={anomalyResult ? anomalyResult.detectedCount.toLocaleString() : null}
          context={anomalyResult ? `Threshold |z| >= ${anomalyResult.threshold}` : undefined}
          tone={anomalyResult?.detectedCount > 0 ? 'warning' : 'neutral'}
          unavailableLabel="No analysis run"
        />
        <KpiCard
          label="High Spikes"
          value={anomalyResult ? anomalyResult.highSpikeCount.toLocaleString() : null}
          context="Above baseline"
          unavailableLabel="No analysis run"
        />
        <KpiCard
          label="Low / Zero Drops"
          value={anomalyResult ? anomalyResult.lowDropCount.toLocaleString() : null}
          context={
            anomalyResult
              ? `${anomalyResult.zeroConsumptionCount} zero-load (potential disruption)`
              : undefined
          }
          tone={anomalyResult?.lowDropCount > 0 ? 'warning' : 'neutral'}
          unavailableLabel="No analysis run"
        />
        <KpiCard
          label="Anomaly Rate"
          value={anomalyResult ? anomalyResult.anomalyRatePct.toFixed(1) : null}
          unit="%"
          unavailableLabel="No analysis run"
        />
        <KpiCard
          label="High-Severity Events"
          value={anomalyResult ? anomalyResult.highSeverityCount.toLocaleString() : null}
          tone={anomalyResult?.highSeverityCount > 0 ? 'danger' : 'neutral'}
          unavailableLabel="No analysis run"
        />
      </div>

      {anomalyResult && (
        <AdvisorInsightCard
          insightType="anomaly"
          triggerKey={`${anomalyResult.anomalyRunId || anomalyResult.datasetId}:${anomalyResult.threshold}:${anomalyResult.detectedCount}`}
          contextRefs={{
            facility_id: anomalyResult.backendFacilityId || activeDataset?.backendFacilityId || activeFacilityId,
            dataset_id: anomalyResult.backendDatasetId || activeDataset?.backendId,
            anomaly_run_id: anomalyResult.anomalyRunId,
          }}
          heading="AI Advisor — Anomaly Explanation"
          onAskFollowUp={outletContext.openAdvisor}
        />
      )}

      {/* Filters & Sensitivity */}
      <div className="bg-pw-surface border border-pw-border rounded-lg p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-7 gap-3.5 items-end">
        <FormField
          id="ad-start"
          label="Start Date"
          type="date"
          value={filters.startDate}
          onChange={(e) => setFilters((f) => ({ ...f, startDate: e.target.value }))}
        />
        <FormField
          id="ad-end"
          label="End Date"
          type="date"
          value={filters.endDate}
          onChange={(e) => setFilters((f) => ({ ...f, endDate: e.target.value }))}
        />
        <SelectField
          id="ad-severity"
          label="Severity"
          value={filters.severity}
          onChange={(e) => setFilters((f) => ({ ...f, severity: e.target.value }))}
          options={[
            { value: 'all', label: 'All severities' },
            { value: 'high', label: 'High' },
            { value: 'moderate', label: 'Moderate' },
            { value: 'low', label: 'Low' },
          ]}
        />
        <SelectField
          id="ad-direction"
          label="Pattern Direction"
          value={filters.direction}
          onChange={(e) => setFilters((f) => ({ ...f, direction: e.target.value }))}
          options={[
            { value: 'all', label: 'All patterns' },
            { value: 'high', label: 'High spikes' },
            { value: 'low', label: 'Low / zero drops' },
          ]}
        />
        <SelectField
          id="ad-equipment"
          label="Equipment / Machine"
          value={filters.equipment}
          onChange={(e) => setFilters((f) => ({ ...f, equipment: e.target.value }))}
          disabled={!activeDataset || activeFilterOptions.equipment.length === 0}
          options={[
            { value: 'all', label: activeFilterOptions.equipment.length > 0 ? 'All equipment' : 'Not mapped' },
            ...activeFilterOptions.equipment.map((eq) => ({ value: eq, label: eq })),
          ]}
        />
        <SelectField
          id="ad-shift"
          label="Production Shift"
          value={filters.shift}
          onChange={(e) => setFilters((f) => ({ ...f, shift: e.target.value }))}
          disabled={!activeDataset || activeFilterOptions.shifts.length === 0}
          options={[
            { value: 'all', label: activeFilterOptions.shifts.length > 0 ? 'All shifts' : 'Not mapped' },
            ...activeFilterOptions.shifts.map((s) => ({ value: s, label: s })),
          ]}
        />
        <SelectField
          id="ad-threshold"
          label="Sensitivity (|z|)"
          value={threshold}
          onChange={(e) => setThreshold(e.target.value)}
          options={[
            { value: '1.8', label: 'More Sensitive (|z| >= 1.8)' },
            { value: '2.0', label: 'Standard (|z| >= 2.0)' },
            { value: '2.5', label: 'Less Sensitive (|z| >= 2.5)' },
            { value: '3.5', label: 'Strict (|z| >= 3.5)' },
          ]}
        />
        <div className="sm:col-span-2 lg:col-span-3 xl:col-span-4 2xl:col-span-7 flex flex-wrap items-center gap-2 pt-1">
          <button
            type="button"
            onClick={handleRunDetection}
            disabled={!activeDataset || detecting}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-pw-ink bg-pw-subtle border border-pw-border rounded-md hover:bg-[#E6EAE6] disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer"
          >
            <Filter className="w-3.5 h-3.5" aria-hidden="true" />
            {detecting ? 'Saving…' : 'Re-run with Threshold'}
          </button>
          <button
            type="button"
            onClick={() => {
              setFilters({ startDate: '', endDate: '', severity: 'all', direction: 'all', equipment: 'all', shift: 'all' });
              setThreshold('2.0');
            }}
            className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium text-pw-ink-secondary hover:text-pw-ink cursor-pointer"
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            Reset Filters
          </button>
        </div>
        {dateRangeInvalid && (
          <p className="sm:col-span-2 lg:col-span-3 xl:col-span-4 2xl:col-span-7 text-xs text-pw-warn" role="alert">
            Start Date must be on or before End Date. Adjust the date filter to view matching anomalies.
          </p>
        )}
      </div>

      {/* Visualizations */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <ChartContainer title="1. Energy Consumption with Anomaly Markers" unit={unit}>
          {!anomalyResult ? (
            <EmptyState
              icon={Activity}
              title="No detection overlay available"
              description="Click Run Detection to analyze the uploaded dataset and mark statistical deviations."
              compact
            />
          ) : (
            <div className="h-[250px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={overlaySeries} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={22} />
                  <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={52} />
                  <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                  <Legend wrapperStyle={{ fontSize: '11px' }} />
                  <Line type="monotone" dataKey="observed" name={`Observed (${unit})`} stroke="#41515B" strokeWidth={1.6} dot={false} isAnimationActive={false} />
                  <Line type="monotone" dataKey="baseline" name="Baseline" stroke="#1B5E42" strokeWidth={1.5} strokeDasharray="4 3" dot={false} isAnimationActive={false} />
                  <Scatter dataKey="anomalyMarker" name="Flagged Anomaly" fill="#991B1B" isAnimationActive={false} />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>

        <ChartContainer title="2. Normal vs. Anomalous Distribution">
          {!anomalyResult ? (
            <EmptyState icon={Activity} title="Distribution unavailable" compact />
          ) : (
            <div className="h-[250px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={anomalyResult.distribution} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="category" tick={{ fontSize: 11, fill: '#606B63' }} />
                  <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={48} allowDecimals={false} />
                  <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                  <Bar dataKey="count" name="Records" fill="#1B5E42" radius={[3, 3, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>

        <ChartContainer title="3. Anomaly Timeline (Deviation Score)">
          {!anomalyResult || timelineSeries.length === 0 ? (
            <EmptyState
              icon={Activity}
              title={anomalyResult ? 'No anomalies matched current filters' : 'Timeline unavailable'}
              compact
            />
          ) : (
            <div className="h-[240px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={timelineSeries} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={16} />
                  <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={44} />
                  <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                  <Bar dataKey="score" name="Anomaly Score" fill="#A14A06" radius={[2, 2, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>

        <ChartContainer
          title="4. Anomaly Frequency Analysis"
          description="Daily count across all flagged events from the latest detection scan."
        >
          {!anomalyResult || anomalyResult.frequencySeries.length === 0 ? (
            <EmptyState
              icon={Activity}
              title={anomalyResult ? 'Zero flagged anomalies in dataset' : 'Frequency analysis unavailable'}
              compact
            />
          ) : (
            <div className="h-[240px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={anomalyResult.frequencySeries} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="date" tick={{ fontSize: 10, fill: '#606B63' }} />
                  <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={42} allowDecimals={false} />
                  <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                  <Bar dataKey="count" name="Events" fill="#991B1B" radius={[2, 2, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>
      </div>

      <ChartContainer
        title="5. Equipment-wise Anomaly Distribution"
        description="Total flagged events per mapped machine from the latest detection scan."
      >
        {!activeDataset?.columnMapping?.equipment ? (
          <EmptyState
            icon={Activity}
            title="Equipment column required"
            description="Map an Equipment / Machine column in Data Management to view anomaly counts grouped by asset."
            compact
          />
        ) : activeDataset?.recordCount === 0 ? (
          <EmptyState
            icon={Activity}
            title="No data rows available"
            description="The mapped Equipment column has no records to analyze in this header-only dataset."
            compact
          />
        ) : activeFilterOptions.equipment.length === 0 ? (
          <EmptyState
            icon={Activity}
            title="No equipment values found"
            description="The mapped Equipment column is empty in the current dataset."
            compact
          />
        ) : !anomalyResult || anomalyResult.equipmentDistribution.length === 0 ? (
          <EmptyState
            icon={Activity}
            title={anomalyResult ? 'No flagged equipment anomalies' : 'No equipment anomaly breakdown available'}
            compact
          />
        ) : (
          <div className="h-[220px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={anomalyResult.equipmentDistribution} layout="vertical" margin={{ top: 8, right: 16, left: 10, bottom: 8 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                <XAxis type="number" allowDecimals={false} tick={{ fontSize: 11, fill: '#606B63' }} />
                <YAxis type="category" dataKey="equipment" tick={{ fontSize: 11, fill: '#606B63' }} width={96} />
                <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                <Bar dataKey="count" name="Flagged Events" fill="#41515B" radius={[0, 3, 3, 0]} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
      </ChartContainer>

      {/* Table & Investigation Panel */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        <section className="xl:col-span-2 space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-sm font-display font-semibold text-pw-ink">
              Anomaly Records
            </h2>
            {anomalyResult && (
              <span className="text-xs font-mono tabular-nums text-pw-ink-muted">
                Showing {filteredAnomalies.length.toLocaleString()} of {anomalyResult.detectedCount.toLocaleString()} flagged record(s)
              </span>
            )}
          </div>
          <DataTable
            columns={columns}
            rows={filteredAnomalies}
            pageSize={10}
            initialSortKey="score"
            initialSortDir="desc"
            selectedRowId={selectedEvent?.id}
            onRowClick={(row) => setSelectedEvent(row)}
            emptyState={
              <EmptyState
                icon={Activity}
                title={anomalyResult ? 'No records match current filters' : 'No anomaly records available'}
                description={
                  anomalyResult
                    ? 'Adjust your severity, date, equipment, or shift filters.'
                    : 'Upload a dataset and click Run Detection to inspect flagged records.'
                }
                compact
              />
            }
          />
        </section>

        <section className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-3">
          <h2 className="text-sm font-display font-semibold text-pw-ink">
            Event Investigation Panel
          </h2>
          {!selectedEvent ? (
            <p className="text-xs text-pw-ink-muted leading-relaxed">
              Select a flagged anomaly from the table to inspect its baseline comparison, historical context, related operational metadata, and review notes.
            </p>
          ) : (
            <div className="space-y-3 text-xs">
              <div className="space-y-1.5 pb-3 border-b border-pw-border">
                <div className="flex justify-between gap-2">
                  <span className="text-pw-ink-muted">Timestamp</span>
                  <span className="font-mono text-pw-ink">
                    {selectedEvent.timestamp
                      ? formatDateTime(selectedEvent.timestamp, dateFormat, timeFormat)
                      : `Row ${selectedEvent.rowIndex}`}
                  </span>
                </div>
                <div className="flex justify-between gap-2">
                  <span className="text-pw-ink-muted">Equipment / Shift</span>
                  <span className="text-pw-ink">{selectedEvent.equipment} · {selectedEvent.shift}</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span className="text-pw-ink-muted">Severity / Score</span>
                  <span className="font-mono text-pw-ink">{selectedEvent.severity} ({selectedEvent.score})</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span className="text-pw-ink-muted">Observed</span>
                  <span className="font-mono font-semibold text-pw-ink">{formatEnergyValue(selectedEvent.observedKwh, unit)} {unit}</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span className="text-pw-ink-muted">Baseline ({selectedEvent.methodUsed})</span>
                  <span className="font-mono text-pw-ink">{formatEnergyValue(selectedEvent.expectedKwh, unit)} {unit}</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span className="text-pw-ink-muted">Deviation</span>
                  <span className="font-mono text-pw-warn">
                    {selectedEvent.deviationPct !== null
                      ? `${selectedEvent.deviationPct >= 0 ? '+' : ''}${selectedEvent.deviationPct.toFixed(1)}%`
                      : `${formatEnergyValue(selectedEvent.deviationKwh, unit)} ${unit}`}
                  </span>
                </div>
              </div>

              <div className="space-y-1.5 pb-3 border-b border-pw-border">
                <p className="font-semibold text-pw-ink">Historical Context</p>
                <p className="text-pw-ink-secondary">
                  Baseline computed from {selectedEvent.baselineSampleCount} record(s). Adjacent readings:{' '}
                  <span className="font-mono">
                    {selectedEvent.prevObservedKwh !== null ? `${formatEnergyValue(selectedEvent.prevObservedKwh, unit)} ${unit}` : '—'}
                  </span>{' '}
                  before,{' '}
                  <span className="font-mono">
                    {selectedEvent.nextObservedKwh !== null ? `${formatEnergyValue(selectedEvent.nextObservedKwh, unit)} ${unit}` : '—'}
                  </span>{' '}
                  after.
                </p>
                {selectedEvent.productionOutput !== null && (
                  <p className="text-pw-ink-secondary">
                    Recorded production output: <span className="font-mono">{selectedEvent.productionOutput}</span> units.
                  </p>
                )}
              </div>

              {selectedEvent.isPotentialDisruption && (
                <div className="p-2.5 bg-pw-warn-soft border border-pw-warn-border rounded-md text-pw-warn leading-snug">
                  Potential supply disruption indicator ({selectedEvent.isZeroConsumption ? 'zero consumption reading' : 'sudden/low consumption drop'}). Confirm against grid logs before treating as an outage.
                </div>
              )}

              <SelectField
                id="anomaly-classification"
                label="Event Classification (Operator Review)"
                value={anomalyClassifications[`${anomalyResult?.datasetId}:${selectedEvent.id}`] || 'Unclassified'}
                onChange={(e) =>
                  setAnomalyClassification(`${anomalyResult?.datasetId}:${selectedEvent.id}`, e.target.value)
                }
                options={CLASSIFICATION_OPTIONS}
              />

              <div className="space-y-1.5">
                <label htmlFor="anomaly-review-notes" className="block font-semibold text-pw-ink">
                  Review Notes
                </label>
                <textarea
                  id="anomaly-review-notes"
                  rows={3}
                  value={anomalyNotes[`${anomalyResult?.datasetId}:${selectedEvent.id}`] || ''}
                  onChange={(e) =>
                    setAnomalyNote(`${anomalyResult?.datasetId}:${selectedEvent.id}`, e.target.value)
                  }
                  placeholder="Record operational checks, shift changes, or meter verification notes..."
                  className="w-full px-3 py-2 text-xs bg-pw-surface border border-pw-border rounded-md text-pw-ink placeholder:text-pw-ink-muted focus:border-pw-accent"
                />
                <p className="text-[11px] text-pw-ink-muted">
                  Classification and notes are held in the current browser session and included in CSV exports.
                </p>
              </div>

              <p className="text-[11px] text-pw-ink-muted leading-relaxed">
                Recommended check: verify shift schedule changes, batch startup logs, or meter readings for this timestamp before attributing a root cause.
              </p>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

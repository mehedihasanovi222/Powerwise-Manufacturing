import { useState, useMemo } from 'react';
import { Link, useOutletContext } from 'react-router-dom';
import {
  ResponsiveContainer,
  LineChart,
  Line,
  AreaChart,
  Area,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
} from 'recharts';
import { TrendingUp, RotateCcw, ArrowRight } from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';
import { useAuth } from '../../context/AuthContext.jsx';
import { useDocumentTitle } from '../../hooks/useDocumentTitle.js';
import { forecastService } from '../../services/forecastService.js';
import { isAuthenticatedApiReady } from '../../services/api.js';
import { FORECAST_MODELS, runForecastEngine } from '../../utils/forecastEngine.js';
import { convertEnergy, formatEnergyValue, formatNumber } from '../../utils/formatters.js';
import { downloadCsv } from '../../utils/exportUtils.js';
import { PageHeader } from '../../components/common/PageHeader.jsx';
import { KpiCard } from '../../components/common/KpiCard.jsx';
import { ChartContainer } from '../../components/charts/ChartContainer.jsx';
import { EmptyState } from '../../components/common/EmptyState.jsx';
import { ErrorState } from '../../components/common/ErrorState.jsx';
import { StatusNotice } from '../../components/common/StatusNotice.jsx';
import { ExportControls } from '../../components/common/ExportControls.jsx';
import { FormField } from '../../components/forms/FormField.jsx';
import { SelectField } from '../../components/forms/SelectField.jsx';
import { AdvisorInsightCard } from '../../components/advisor/AdvisorInsightCard.jsx';

function toFixedOrNull(value, decimals = 4, nonNegative = false) {
  if (value === null || value === undefined || value === '') return null;
  const num = Number(value);
  if (!Number.isFinite(num)) return null;
  const clamped = nonNegative ? Math.max(0, num) : num;
  return Number(clamped.toFixed(decimals));
}

export function DemandForecastPage() {
  useDocumentTitle('Demand Forecast');
  const {
    datasets,
    activeDatasetId,
    setActiveDatasetId,
    forecastResult,
    setForecastResult,
    preferences,
    updatePreferences,
    addNotification,
    pushToast,
  } = useAppContext();
  const { isAuthenticated, activeOrganizationId, activeFacilityId } = useAuth();
  const outletContext = useOutletContext() || {};
  const apiReady = isAuthenticated && Boolean(activeOrganizationId) && isAuthenticatedApiReady();
  const unit = preferences.workspace.energyUnit;
  const demandLimitKwRaw = preferences.workspace.demandLimitKw ?? '';
  const demandLimitKw = demandLimitKwRaw !== '' && Number(demandLimitKwRaw) > 0 ? Number(demandLimitKwRaw) : null;

  const [config, setConfig] = useState({
    datasetId: activeDatasetId || '',
    startDate: '',
    horizon: '14',
    interval: 'daily',
    modelId: 'holt_linear',
  });
  const [forecastError, setForecastError] = useState('');
  const [generating, setGenerating] = useState(false);

  const selectedDataset =
    datasets.find((d) => d.id === (config.datasetId || activeDatasetId)) || datasets[0] || null;

  const handleGenerate = async (e) => {
    e.preventDefault();
    if (generating) return;
    setForecastError('');

    const result = runForecastEngine({
      dataset: selectedDataset,
      interval: config.interval,
      horizon: Number(config.horizon),
      modelId: config.modelId,
      startDate: config.startDate,
    });

    if (!result.ok) {
      setForecastError(result.error);
      setForecastResult(null);
      return;
    }

    let finalResult = {
      ...result,
      forecastRunId: null,
      backendDatasetId: selectedDataset?.backendId || null,
      backendFacilityId: selectedDataset?.backendFacilityId || activeFacilityId || null,
    };

    const facilityForRun = selectedDataset?.backendFacilityId || activeFacilityId;
    if (apiReady && selectedDataset?.backendId && facilityForRun) {
      setGenerating(true);
      try {
        const allHaveTimestamps = result.forecastSeries.every((pt) => Boolean(pt.targetTimestamp));
        const intervalHours =
          result.interval === 'hourly' ? 1 : result.interval === 'weekly' ? 168 : 24;
        const pointsPayload = allHaveTimestamps
          ? result.forecastSeries.map((pt, idx) => {
              const pred = toFixedOrNull(pt.forecastKwh, 4, true) ?? 0;
              const rawLower = pt.lowerBoundKwh !== null ? toFixedOrNull(pt.lowerBoundKwh, 4, true) : null;
              const rawUpper = pt.upperBoundKwh !== null ? toFixedOrNull(pt.upperBoundKwh, 4, true) : null;
              const lower = rawLower !== null ? Math.min(rawLower, pred) : null;
              const upper = rawUpper !== null ? Math.max(rawUpper, pred) : null;
              const impliedKw = pt.forecastKwh / intervalHours;
              const isPeakRisk = Boolean(demandLimitKw !== null && impliedKw > demandLimitKw);
              return {
                step_index: idx,
                target_timestamp: pt.targetTimestamp,
                predicted_value: pred,
                ...(lower !== null ? { lower_bound: lower } : {}),
                ...(upper !== null ? { upper_bound: upper } : {}),
                is_peak_risk: isPeakRisk,
                ...(isPeakRisk ? { peak_risk_level: 'high' } : {}),
              };
            })
          : undefined;

        const savedRun = await forecastService.createRun({
          facility_id: facilityForRun,
          dataset_id: selectedDataset.backendId,
          method_name: result.modelId,
          result_origin: 'statistical_engine',
          status: 'completed',
          target_metric: 'energy_kwh',
          interval_granularity: result.interval,
          horizon_steps: result.horizon,
          ...(demandLimitKw !== null ? { peak_risk_threshold_kw: toFixedOrNull(demandLimitKw, 4, true) } : {}),
          parameters_json: {
            params_description: result.paramsDescription,
            cutoff_date: config.startDate || null,
            historical_count: result.historicalCount,
            holdout_count: result.holdoutCount,
          },
          summary_metrics_json: {
            total_forecast_kwh: toFixedOrNull(result.totalForecastKwh, 4, true),
            peak_forecast_kwh: toFixedOrNull(result.peakForecastKwh, 4, true),
            peak_forecast_label: result.peakForecastLabel || null,
            mae_kwh: toFixedOrNull(result.metrics?.mae, 4, true),
            rmse_kwh: toFixedOrNull(result.metrics?.rmse, 4, true),
            mape_pct: toFixedOrNull(result.metrics?.mape, 2, true),
            evaluation_period: result.evaluationPeriod,
            forecast_period: result.forecastPeriod,
            has_confidence_interval: result.hasConfidenceInterval,
          },
          ...(pointsPayload ? { points: pointsPayload } : {}),
        });

        finalResult = {
          ...finalResult,
          forecastRunId: savedRun?.id || null,
          backendFacilityId: savedRun?.facility_id || facilityForRun,
          backendDatasetId: savedRun?.dataset_id || selectedDataset.backendId,
        };
      } catch (err) {
        pushToast(
          `Forecast calculated locally, but could not be saved to backend: ${err?.message || 'Unknown error'}`,
          'warning'
        );
      } finally {
        setGenerating(false);
      }
    }

    setForecastResult(finalResult);
    addNotification(
      `Forecast generated: ${result.datasetName}`,
      `${result.modelName} projected ${result.horizon} ${result.interval} step(s).`,
      'success',
      'forecastUpdates'
    );
    pushToast(
      finalResult.forecastRunId
        ? `Generated and saved ${result.horizon}-step ${result.interval} forecast.`
        : `Generated ${result.horizon}-step ${result.interval} forecast.`,
      'success'
    );
  };

  const handleReset = () => {
    setConfig({
      datasetId: activeDatasetId || '',
      startDate: '',
      horizon: '14',
      interval: 'daily',
      modelId: 'holt_linear',
    });
    setForecastError('');
    setForecastResult(null);
  };

  const handleExportCsv = () => {
    if (!forecastResult) return;
    const headers = [
      'row_type',
      'period',
      'step',
      `actual_${unit.toLowerCase()}`,
      `forecast_or_predicted_${unit.toLowerCase()}`,
      `approx_lower_${unit.toLowerCase()}`,
      `approx_upper_${unit.toLowerCase()}`,
      'model',
      'interval',
      `mae_${unit.toLowerCase()}`,
      `rmse_${unit.toLowerCase()}`,
      'mape_pct',
      'evaluation_period',
    ];
    const maeVal = convertEnergy(forecastResult.metrics.mae, unit)?.toFixed(4) ?? '';
    const rmseVal = convertEnergy(forecastResult.metrics.rmse, unit)?.toFixed(4) ?? '';
    const mapeVal = forecastResult.metrics.mape !== null ? forecastResult.metrics.mape.toFixed(2) : '';

    const backtestRows = forecastResult.backtestSeries.map((pt) => ({
      row_type: 'backtest',
      period: pt.label,
      step: '',
      [`actual_${unit.toLowerCase()}`]: convertEnergy(pt.actualKwh, unit)?.toFixed(4),
      [`forecast_or_predicted_${unit.toLowerCase()}`]: convertEnergy(pt.predictedKwh, unit)?.toFixed(4),
      [`approx_lower_${unit.toLowerCase()}`]: '',
      [`approx_upper_${unit.toLowerCase()}`]: '',
      model: forecastResult.modelName,
      interval: forecastResult.interval,
      [`mae_${unit.toLowerCase()}`]: maeVal,
      [`rmse_${unit.toLowerCase()}`]: rmseVal,
      mape_pct: mapeVal,
      evaluation_period: forecastResult.evaluationPeriod,
    }));

    const futureRows = forecastResult.forecastSeries.map((pt) => ({
      row_type: 'forecast',
      period: pt.label,
      step: pt.step,
      [`actual_${unit.toLowerCase()}`]: '',
      [`forecast_or_predicted_${unit.toLowerCase()}`]: convertEnergy(pt.forecastKwh, unit)?.toFixed(4),
      [`approx_lower_${unit.toLowerCase()}`]: forecastResult.hasConfidenceInterval
        ? convertEnergy(pt.lowerBoundKwh, unit)?.toFixed(4)
        : '',
      [`approx_upper_${unit.toLowerCase()}`]: forecastResult.hasConfidenceInterval
        ? convertEnergy(pt.upperBoundKwh, unit)?.toFixed(4)
        : '',
      model: forecastResult.modelName,
      interval: forecastResult.interval,
      [`mae_${unit.toLowerCase()}`]: maeVal,
      [`rmse_${unit.toLowerCase()}`]: rmseVal,
      mape_pct: mapeVal,
      evaluation_period: forecastResult.evaluationPeriod,
    }));

    const ok = downloadCsv(headers, [...backtestRows, ...futureRows], `powerwise_forecast_${forecastResult.datasetName}`);
    if (ok) {
      pushToast(`Exported ${backtestRows.length} backtest and ${futureRows.length} forecast row(s) to CSV.`, 'success');
    } else {
      pushToast('Forecast CSV export could not be started in this browser.', 'warning');
    }
  };

  const combinedDisplay = useMemo(() => {
    if (!forecastResult) return [];
    return forecastResult.combinedSeries.map((pt) => ({
      label: pt.label,
      historical: convertEnergy(pt.historicalKwh, unit),
      forecast: convertEnergy(pt.forecastKwh, unit),
    }));
  }, [forecastResult, unit]);

  const trendDisplay = useMemo(() => {
    if (!forecastResult) return [];
    return forecastResult.forecastSeries.map((pt) => ({
      label: pt.label,
      forecast: convertEnergy(pt.forecastKwh, unit),
      lower: convertEnergy(pt.lowerBoundKwh, unit),
      upper: convertEnergy(pt.upperBoundKwh, unit),
    }));
  }, [forecastResult, unit]);

  const backtestDisplay = useMemo(() => {
    if (!forecastResult) return [];
    return forecastResult.backtestSeries.map((pt) => ({
      label: pt.label,
      actual: convertEnergy(pt.actualKwh, unit),
      predicted: convertEnergy(pt.predictedKwh, unit),
    }));
  }, [forecastResult, unit]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Energy Demand Forecast"
        description="Estimate future electricity consumption from historical data using statistical time-series forecasting with holdout evaluation."
        actions={
          <ExportControls
            onExportCsv={handleExportCsv}
            csvDisabled={!forecastResult}
            disabledTitle="Generate a forecast before exporting"
          />
        }
      />

      {!selectedDataset && (
        <StatusNotice variant="info" title="Historical dataset required">
          Upload a CSV dataset containing timestamps and energy consumption in Data Management (minimum 6 aggregated intervals) to run forecasting and backtest evaluation.
        </StatusNotice>
      )}

      {/* Configuration */}
      <form
        onSubmit={handleGenerate}
        className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-4"
        aria-label="Forecast configuration"
      >
        <h2 className="text-sm font-display font-semibold text-pw-ink">
          Forecast Configuration
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-4">
          <SelectField
            id="fc-dataset"
            label="Dataset Selection"
            value={selectedDataset?.id || ''}
            onChange={(e) => {
              const id = e.target.value;
              setConfig((c) => ({ ...c, datasetId: id }));
              setActiveDatasetId(id);
            }}
            disabled={datasets.length === 0}
            options={
              datasets.length === 0
                ? [{ value: '', label: 'No datasets available' }]
                : datasets.map((d) => ({ value: d.id, label: d.name }))
            }
          />
          <FormField
            id="fc-start"
            label="History Cutoff Date"
            type="date"
            value={config.startDate}
            onChange={(e) => setConfig((c) => ({ ...c, startDate: e.target.value }))}
            hint="Optional — defaults to full history"
          />
          <FormField
            id="fc-horizon"
            label="Forecast Horizon"
            type="number"
            min="1"
            max="90"
            value={config.horizon}
            onChange={(e) => setConfig((c) => ({ ...c, horizon: e.target.value }))}
            unit="steps"
          />
          <SelectField
            id="fc-interval"
            label="Forecast Interval"
            value={config.interval}
            onChange={(e) => setConfig((c) => ({ ...c, interval: e.target.value }))}
            options={[
              { value: 'hourly', label: 'Hourly' },
              { value: 'daily', label: 'Daily' },
              { value: 'weekly', label: 'Weekly' },
            ]}
          />
          <SelectField
            id="fc-model"
            label="Forecasting Model"
            value={config.modelId}
            onChange={(e) => setConfig((c) => ({ ...c, modelId: e.target.value }))}
            options={FORECAST_MODELS.map((m) => ({ value: m.id, label: m.name }))}
          />
        </div>

        <div className="flex flex-wrap items-center gap-2.5 pt-1">
          <button
            type="submit"
            disabled={!selectedDataset || generating}
            className="inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover disabled:opacity-45 disabled:cursor-not-allowed transition-colors cursor-pointer"
          >
            <TrendingUp className="w-3.5 h-3.5" aria-hidden="true" />
            {generating ? 'Saving Forecast…' : 'Generate Forecast'}
          </button>
          <button
            type="button"
            onClick={handleReset}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle transition-colors cursor-pointer"
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            Reset Configuration
          </button>
        </div>
      </form>

      {forecastError && <ErrorState title="Unable to generate forecast" message={forecastError} />}

      {forecastResult?.limitedHistory && (
        <StatusNotice variant="warning" title="Limited historical data">
          Only {forecastResult.historicalCount} aggregated {forecastResult.interval} interval(s) were available ({forecastResult.holdoutCount} holdout evaluation step(s)). At least {forecastResult.minIntervalsForBand || 15} aggregated intervals are required to estimate an approximate prediction band. If your CSV contains sub-daily records, switch Forecast Interval to Hourly and regenerate.
        </StatusNotice>
      )}

      {/* Demand-Limit Risk Check & Production Planner Integration */}
      {(() => {
        const intervalHours =
          forecastResult?.interval === 'hourly' ? 1 : forecastResult?.interval === 'weekly' ? 168 : 24;
        const impliedPeakKw = forecastResult ? forecastResult.peakForecastKwh / intervalHours : null;
        const exceedsLimit =
          demandLimitKw !== null && impliedPeakKw !== null && impliedPeakKw > demandLimitKw;
        return (
          <section className="bg-pw-surface border border-pw-border rounded-lg p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
            <div className="space-y-1 max-w-2xl">
              <h2 className="text-sm font-display font-semibold text-pw-ink">
                Demand Limit Risk &amp; Planning Link
              </h2>
              <p className="text-xs text-pw-ink-secondary leading-relaxed">
                {forecastResult && demandLimitKw !== null
                  ? exceedsLimit
                    ? `Projected peak interval average (${formatNumber(impliedPeakKw, 2)} kW over ${intervalHours} h) exceeds your configured demand limit (${formatNumber(demandLimitKw, 2)} kW). Consider load-balanced scheduling in Production Planner. Ordinary consumption forecasts do not predict unplanned supply outages.`
                    : `Projected peak interval average (${formatNumber(impliedPeakKw, 2)} kW over ${intervalHours} h) is within your configured demand limit (${formatNumber(demandLimitKw, 2)} kW). Ordinary consumption forecasts do not predict unplanned supply outages.`
                  : 'Enter a contracted peak demand limit (kW) to screen forecasted peaks against capacity constraints before scheduling production. Ordinary energy forecasts do not predict power outages.'}
              </p>
            </div>
            <div className="flex flex-wrap items-end gap-3 shrink-0">
              <div className="w-44">
                <FormField
                  id="fc-demand-limit"
                  label="Demand Limit (kW)"
                  type="number"
                  min="0.1"
                  step="any"
                  unit="kW"
                  value={demandLimitKwRaw}
                  onChange={(e) => updatePreferences('workspace', { demandLimitKw: e.target.value }, true)}
                  placeholder="Optional"
                />
              </div>
              <Link
                to="/production-planner"
                className="inline-flex items-center gap-1.5 h-9 px-3.5 text-xs font-medium text-pw-ink bg-pw-subtle border border-pw-border rounded-md hover:border-pw-accent/50 hover:text-pw-accent whitespace-nowrap"
              >
                Use in Production Planner
                <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
              </Link>
            </div>
          </section>
        );
      })()}

      {/* Forecast Results Summary */}
      <section className="space-y-3">
        <h2 className="text-sm font-display font-semibold text-pw-ink">
          Forecast Results
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <KpiCard
            label="Forecasted Energy Consumption"
            value={forecastResult ? formatEnergyValue(forecastResult.totalForecastKwh, unit) : null}
            unit={unit}
            context={forecastResult ? `Sum across ${forecastResult.horizon} step(s)` : undefined}
            unavailableLabel="No forecast generated"
          />
          <KpiCard
            label="Expected Peak Interval"
            value={forecastResult ? formatEnergyValue(forecastResult.peakForecastKwh, unit) : null}
            unit={unit}
            context={
              forecastResult
                ? forecastResult.peakForecastLabel
                  ? `${forecastResult.peakForecastLabel} (${forecastResult.interval} energy)`
                  : `Highest projected ${forecastResult.interval} value`
                : undefined
            }
            unavailableLabel="No forecast generated"
          />
          <KpiCard
            label="Forecast Period"
            value={forecastResult ? `${forecastResult.horizon} ${forecastResult.interval}` : null}
            context={forecastResult ? forecastResult.forecastPeriod : undefined}
            unavailableLabel="Not generated"
          />
          <KpiCard
            label="Active Model"
            value={
              forecastResult
                ? forecastResult.modelId === 'moving_average'
                  ? 'Moving Avg'
                  : forecastResult.modelId === 'holt_linear'
                    ? 'Holt Linear'
                    : forecastResult.modelName
                : null
            }
            context={forecastResult ? `${forecastResult.modelName} (${forecastResult.paramsDescription})` : undefined}
            unavailableLabel="No forecast generated"
          />
        </div>
      </section>

      {forecastResult && (
        <AdvisorInsightCard
          insightType="forecast"
          triggerKey={`${forecastResult.forecastRunId || forecastResult.datasetId}:${forecastResult.modelId}:${forecastResult.interval}:${forecastResult.horizon}:${forecastResult.totalForecastKwh}`}
          contextRefs={{
            facility_id: forecastResult.backendFacilityId || selectedDataset?.backendFacilityId || activeFacilityId,
            dataset_id: forecastResult.backendDatasetId || selectedDataset?.backendId,
            forecast_run_id: forecastResult.forecastRunId,
          }}
          heading="AI Advisor — Forecast Explanation"
          onAskFollowUp={outletContext.openAdvisor}
        />
      )}

      {/* Visualizations */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
        <ChartContainer
          title="1. Historical vs. Forecasted Energy Demand"
          description="Observed history plotted alongside forward statistical projections."
          unit={unit}
          dataSource={forecastResult ? `${forecastResult.datasetName} · ${forecastResult.modelName}` : undefined}
        >
          {!forecastResult ? (
            <EmptyState
              icon={TrendingUp}
              title="No forecast series available"
              description="Click Generate Forecast on an uploaded dataset to compare historical observations with projected values."
              compact
            />
          ) : (
            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={combinedDisplay} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={22} />
                  <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={54} />
                  <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                  <Legend wrapperStyle={{ fontSize: '11px' }} />
                  <Line type="monotone" dataKey="historical" name={`Historical (${unit})`} stroke="#41515B" strokeWidth={2} dot={false} isAnimationActive={false} />
                  <Line
                    type="monotone"
                    dataKey="forecast"
                    name={`Forecast (${unit})`}
                    stroke="#1B5E42"
                    strokeWidth={2}
                    strokeDasharray="5 3"
                    dot={forecastResult.forecastSeries.length <= 2 ? { r: 4 } : false}
                    isAnimationActive={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>

        <ChartContainer
          title="2. Forecast Trend"
          description="Projected electricity consumption across the selected horizon."
          unit={unit}
        >
          {!forecastResult ? (
            <EmptyState icon={TrendingUp} title="No forecast trend available" compact />
          ) : (
            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={trendDisplay} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={16} />
                  <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={52} />
                  <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                  <Bar dataKey="forecast" name={`Forecast (${unit})`} fill="#1B5E42" radius={[3, 3, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>

        <ChartContainer
          title="3. Actual vs. Predicted Comparison"
          description="Chronological holdout backtest comparing recorded observations with model predictions."
          unit={unit}
        >
          {!forecastResult ? (
            <EmptyState icon={TrendingUp} title="No comparison results available" compact />
          ) : (
            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={backtestDisplay} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} />
                  <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={52} />
                  <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                  <Legend wrapperStyle={{ fontSize: '11px' }} />
                  <Bar dataKey="actual" name="Actual" fill="#41515B" radius={[2, 2, 0, 0]} isAnimationActive={false} />
                  <Bar dataKey="predicted" name="Predicted" fill="#1E6B6B" radius={[2, 2, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>

        <ChartContainer
          title="4. Approximate Prediction Band (~95% nominal)"
          description={
            forecastResult?.hasConfidenceInterval
              ? `${forecastResult.intervalMethod}. Assumes stationary, normally distributed errors.`
              : 'Estimated uncertainty band from holdout residuals when at least 3 non-zero residuals exist.'
          }
          unit={unit}
        >
          {!forecastResult ? (
            <EmptyState icon={TrendingUp} title="Prediction band unavailable" compact />
          ) : !forecastResult.hasConfidenceInterval ? (
            <EmptyState
              icon={TrendingUp}
              title="Band not estimated"
              description={forecastResult.intervalMethod}
              compact
            />
          ) : (
            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={trendDisplay} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={16} />
                  <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={54} />
                  <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                  <Legend wrapperStyle={{ fontSize: '11px' }} />
                  <Area
                    type="monotone"
                    dataKey="upper"
                    name="Approx. Upper"
                    stroke="#BFD4C8"
                    fill="#1B5E42"
                    fillOpacity={0.12}
                    dot={forecastResult.forecastSeries.length <= 2 ? { r: 3 } : false}
                    isAnimationActive={false}
                  />
                  <Area
                    type="monotone"
                    dataKey="forecast"
                    name="Forecast"
                    stroke="#1B5E42"
                    strokeWidth={2}
                    fill="none"
                    dot={forecastResult.forecastSeries.length <= 2 ? { r: 4 } : false}
                    isAnimationActive={false}
                  />
                  <Area
                    type="monotone"
                    dataKey="lower"
                    name="Approx. Lower"
                    stroke="#BFD4C8"
                    fill="#FFFFFF"
                    fillOpacity={0.9}
                    dot={forecastResult.forecastSeries.length <= 2 ? { r: 3 } : false}
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>
      </div>

      {/* Model Evaluation */}
      <section className="space-y-3">
        <h2 className="text-sm font-display font-semibold text-pw-ink">
          Model Evaluation Metrics (Holdout Backtest)
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <KpiCard
            label="MAE"
            value={forecastResult ? formatEnergyValue(forecastResult.metrics.mae, unit) : null}
            unit={unit}
            context="Mean absolute error"
            unavailableLabel="Not evaluated"
          />
          <KpiCard
            label="RMSE"
            value={forecastResult ? formatEnergyValue(forecastResult.metrics.rmse, unit) : null}
            unit={unit}
            context="Root mean square error"
            unavailableLabel="Not evaluated"
          />
          <KpiCard
            label="MAPE"
            value={
              forecastResult && forecastResult.metrics.mape !== null
                ? formatNumber(forecastResult.metrics.mape, 2)
                : null
            }
            unit="%"
            context="Mean absolute percentage error"
            unavailableLabel={forecastResult ? 'Skipped (zero actuals)' : 'Not evaluated'}
          />
          <KpiCard
            label="Evaluation Period"
            value={forecastResult ? `${forecastResult.backtestSeries.length} step(s)` : null}
            context={forecastResult ? forecastResult.evaluationPeriod : undefined}
            unavailableLabel="Not evaluated"
          />
        </div>
      </section>
    </div>
  );
}

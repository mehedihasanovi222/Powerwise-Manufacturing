import { useState, useMemo } from 'react';
import { Link } from 'react-router-dom';
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  BarChart,
  Bar,
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
} from 'recharts';
import {
  Database,
  TrendingUp,
  Activity,
  CalendarClock,
  BarChart3,
  FileText,
  ArrowRight,
  Upload,
} from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';
import { useDocumentTitle } from '../../hooks/useDocumentTitle.js';
import { PageHeader } from '../../components/common/PageHeader.jsx';
import { KpiCard } from '../../components/common/KpiCard.jsx';
import { ChartContainer } from '../../components/charts/ChartContainer.jsx';
import { EmptyState } from '../../components/common/EmptyState.jsx';
import { StatusNotice } from '../../components/common/StatusNotice.jsx';
import {
  buildTimeSeries,
  buildEquipmentBreakdown,
  buildPeakDemandPeriods,
  filterRecords,
  computeEnergySummary,
} from '../../utils/dataAnalytics.js';
import {
  convertEnergy,
  formatEnergyValue,
  formatNumber,
  formatDateOnly,
} from '../../utils/formatters.js';

export function DashboardPage() {
  useDocumentTitle('Overview');
  const { activeDataset, forecastResult, anomalyResult, productionEvaluations, preferences } = useAppContext();
  const unit = preferences.workspace.energyUnit;
  const dateFormat = preferences.workspace.dateFormat;

  const [interval, setInterval] = useState('auto');
  const [dateRangePreset, setDateRangePreset] = useState('all');

  const filteredRecords = useMemo(() => {
    if (!activeDataset) return [];
    if (dateRangePreset === 'all' || !activeDataset.validation?.coverageEnd) {
      return activeDataset.records;
    }
    const endDateObj = new Date(activeDataset.validation.coverageEnd);
    const days = dateRangePreset === '7d' ? 7 : dateRangePreset === '30d' ? 30 : 90;
    const startObj = new Date(endDateObj.getTime() - days * 86400000);
    return filterRecords(activeDataset.records, {
      startDate: startObj.toISOString().slice(0, 10),
      endDate: endDateObj.toISOString().slice(0, 10),
    });
  }, [activeDataset, dateRangePreset]);

  const summary = useMemo(() => computeEnergySummary(filteredRecords), [filteredRecords]);

  const timeSeries = useMemo(() => {
    return buildTimeSeries(filteredRecords, interval).map((pt) => ({
      ...pt,
      energyDisplay: convertEnergy(pt.energyKwh, unit),
      intensityDisplay: convertEnergy(pt.energyIntensity, unit),
    }));
  }, [filteredRecords, interval, unit]);

  const peakOverview = useMemo(() => {
    return buildPeakDemandPeriods(filteredRecords)
      .slice(0, 6)
      .map((pt) => ({ ...pt, peakDisplay: convertEnergy(pt.peakKwh, unit) }));
  }, [filteredRecords, unit]);

  const equipmentData = useMemo(() => {
    return buildEquipmentBreakdown(filteredRecords)
      .slice(0, 6)
      .map((item) => ({ ...item, energyDisplay: convertEnergy(item.energyKwh, unit) }));
  }, [filteredRecords, unit]);

  const hasEnergyData = Boolean(summary && summary.validEnergyCount > 0);
  const hasProductionData = Boolean(summary && summary.validProductionCount > 0);
  const hasCostData = Boolean(summary && summary.validCostCount > 0);
  const hasEquipmentData = equipmentData.length > 0;
  const sourceLabel = activeDataset ? activeDataset.name : 'No dataset uploaded';

  return (
    <div className="space-y-6">
      <PageHeader
        title="Energy Intelligence Overview"
        description="Monitor factory electricity consumption, review operational performance, and track production energy efficiency."
        meta={
          <>
            <span>{activeDataset ? `Active dataset: ${activeDataset.name}` : 'No dataset loaded'}</span>
            <span aria-hidden="true">·</span>
            <span>Unit: {unit}</span>
          </>
        }
        actions={
          <Link
            to="/data-management"
            className="inline-flex items-center gap-2 px-4 py-2 text-sm font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover transition-colors whitespace-nowrap shrink-0"
          >
            <Upload className="w-4 h-4" aria-hidden="true" />
            Upload Dataset
          </Link>
        }
      />

      {!activeDataset && (
        <StatusNotice
          variant="info"
          title="Upload operational data to begin analysis"
          action={
            <Link
              to="/data-management"
              className="inline-flex items-center gap-1.5 text-xs font-semibold text-pw-accent hover:text-pw-accent-hover whitespace-nowrap"
            >
              Go to Data Management
              <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
            </Link>
          }
        >
          Upload a CSV file containing electricity consumption, production output, equipment, or tariff records to populate performance KPIs and trend charts.
        </StatusNotice>
      )}

      {/* KPI Cards */}
      <section aria-label="Key Performance Indicators">
        <div className={`grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 ${hasCostData ? 'xl:grid-cols-4 2xl:grid-cols-7' : '2xl:grid-cols-6'} gap-4`}>
          <KpiCard
            label="Total Energy Consumption"
            value={hasEnergyData ? formatEnergyValue(summary.totalEnergyKwh, unit) : null}
            unit={unit}
            context={hasEnergyData ? `${summary.validEnergyCount.toLocaleString()} records` : undefined}
            unavailableLabel="Dataset required"
          />
          <KpiCard
            label="Average Daily Consumption"
            value={
              hasEnergyData && summary.avgDailyEnergyKwh !== null
                ? formatEnergyValue(summary.avgDailyEnergyKwh, unit)
                : null
            }
            unit={unit}
            context={hasEnergyData ? `${summary.distinctDays} day(s)` : undefined}
            unavailableLabel={activeDataset ? 'Timestamps required' : 'Dataset required'}
          />
          <KpiCard
            label="Peak Energy Demand"
            value={
              summary?.peakDemandKw !== null && summary?.peakDemandKw !== undefined
                ? formatNumber(summary.peakDemandKw, 2)
                : null
            }
            unit="kW"
            context={
              summary?.peakDemandSource === 'measured'
                ? 'Measured demand column'
                : summary?.inferredIntervalHours
                  ? `Derived (${summary.inferredIntervalHours} h interval)`
                  : undefined
            }
            unavailableLabel={activeDataset ? 'Demand or timestamps needed' : 'Dataset required'}
          />
          <KpiCard
            label="Forecasted Energy Consumption"
            value={forecastResult ? formatEnergyValue(forecastResult.totalForecastKwh, unit) : null}
            unit={unit}
            context={forecastResult ? `${forecastResult.horizon} ${forecastResult.interval} step(s)` : undefined}
            unavailableLabel="No forecast generated"
          />
          <KpiCard
            label="Energy per Production Unit"
            value={
              summary?.energyPerUnitKwh !== null && summary?.energyPerUnitKwh !== undefined
                ? formatEnergyValue(summary.energyPerUnitKwh, unit)
                : null
            }
            unit={`${unit}/unit`}
            context="Paired output records"
            unavailableLabel={activeDataset ? 'Production column needed' : 'Dataset required'}
          />
          <KpiCard
            label="Detected Anomalies"
            value={anomalyResult ? anomalyResult.detectedCount.toLocaleString() : null}
            context={anomalyResult ? `${anomalyResult.anomalyRatePct.toFixed(1)}% of ${anomalyResult.recordsAnalyzed}` : undefined}
            tone={anomalyResult?.highSeverityCount > 0 ? 'warning' : 'neutral'}
            unavailableLabel="No analysis run"
          />
          {hasCostData && (
            <KpiCard
              label="Total Energy Cost"
              value={`$${formatNumber(summary.totalCost, 2)}`}
              context={`${summary.validCostCount.toLocaleString()} priced records`}
              tone="accent"
            />
          )}
        </div>
      </section>

      {/* Disruption, Production Loss & Scheduling Impact Strip */}
      <section aria-label="Disruption and Scheduling Risk Summary">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-4">
          <KpiCard
            label="Energy Disruptions"
            value={
              summary?.disruptionEventCount !== null && summary?.disruptionEventCount !== undefined
                ? summary.disruptionEventCount.toLocaleString()
                : null
            }
            context={
              summary?.totalDisruptionMinutes !== null && summary?.totalDisruptionMinutes !== undefined
                ? `${formatNumber(summary.totalDisruptionMinutes, 0)} min total`
                : summary?.hasDisruptionData
                  ? 'Duration not mapped'
                  : undefined
            }
            tone={summary?.disruptionEventCount > 0 ? 'warning' : 'neutral'}
            unavailableLabel={activeDataset ? 'Disruption column needed' : 'Dataset required'}
          />
          <KpiCard
            label="Downtime & Lost Units"
            value={
              summary?.totalLostUnits !== null && summary?.totalLostUnits !== undefined
                ? formatNumber(summary.totalLostUnits, 0)
                : summary?.totalDowntimeMinutes !== null && summary?.totalDowntimeMinutes !== undefined
                  ? `${formatNumber(summary.totalDowntimeMinutes, 0)}`
                  : null
            }
            unit={
              summary?.totalLostUnits !== null && summary?.totalLostUnits !== undefined
                ? 'units'
                : summary?.totalDowntimeMinutes !== null && summary?.totalDowntimeMinutes !== undefined
                  ? 'min'
                  : undefined
            }
            context={
              summary?.totalDowntimeMinutes !== null &&
              summary?.totalDowntimeMinutes !== undefined &&
              summary?.totalLostUnits !== null &&
              summary?.totalLostUnits !== undefined
                ? `${formatNumber(summary.totalDowntimeMinutes, 0)} min downtime`
                : 'Reported loss data'
            }
            unavailableLabel={activeDataset ? 'Loss/downtime column needed' : 'Dataset required'}
          />
          <KpiCard
            label="Backup Energy Cost"
            value={
              summary?.totalBackupEnergyCost !== null && summary?.totalBackupEnergyCost !== undefined
                ? `$${formatNumber(summary.totalBackupEnergyCost, 2)}`
                : null
            }
            context={
              summary?.totalBackupEnergyKwh !== null && summary?.totalBackupEnergyKwh !== undefined
                ? `${formatEnergyValue(summary.totalBackupEnergyKwh, unit)} ${unit} backup`
                : 'Backup supply cost'
            }
            unavailableLabel={activeDataset ? 'Backup cost column needed' : 'Dataset required'}
          />
          <KpiCard
            label="Orders at Deadline Risk"
            value={
              productionEvaluations.length > 0
                ? productionEvaluations.filter((p) => !p.recommended.deadlineCompliant).length.toLocaleString()
                : null
            }
            context={
              productionEvaluations.length > 0
                ? `of ${productionEvaluations.length} evaluated order(s)`
                : undefined
            }
            tone={
              productionEvaluations.some((p) => !p.recommended.deadlineCompliant) ? 'danger' : 'neutral'
            }
            unavailableLabel="No orders evaluated"
          />
          <KpiCard
            label="Latest Schedule Cost Delta"
            value={
              productionEvaluations[0]?.businessImpact?.costDelta !== null &&
              productionEvaluations[0]?.businessImpact?.costDelta !== undefined
                ? `${productionEvaluations[0].businessImpact.costDelta < 0 ? '-' : productionEvaluations[0].businessImpact.costDelta > 0 ? '+' : ''}$${formatNumber(Math.abs(productionEvaluations[0].businessImpact.costDelta), 2)}`
                : null
            }
            context={
              productionEvaluations[0]?.businessImpact
                ? productionEvaluations[0].businessImpact.sameStrategy
                  ? 'Same as Earliest baseline'
                  : productionEvaluations[0].businessImpact.peakDemandDeltaKw !== null
                    ? `Peak delta: ${productionEvaluations[0].businessImpact.peakDemandDeltaKw > 0 ? '+' : ''}${formatNumber(productionEvaluations[0].businessImpact.peakDemandDeltaKw, 1)} kW`
                    : 'vs. Earliest baseline'
                : undefined
            }
            tone={
              productionEvaluations[0]?.businessImpact?.costDelta < 0 ? 'accent' : 'neutral'
            }
            unavailableLabel={
              productionEvaluations.length > 0 ? 'Tariff & energy/unit needed' : 'No schedule evaluated'
            }
          />
        </div>
      </section>

      {/* Primary Row: Energy Consumption Trend + Historical vs Forecast */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        <div className="xl:col-span-2 min-w-0">
          <ChartContainer
            title="Energy Consumption Trend"
            description="Historical electricity usage across the selected reporting window."
            unit={unit}
            dataSource={sourceLabel}
            controls={
              activeDataset && hasEnergyData ? (
                <>
                  <select
                    aria-label="Select date range"
                    value={dateRangePreset}
                    onChange={(e) => setDateRangePreset(e.target.value)}
                    className="h-8 px-2.5 text-xs bg-pw-surface border border-pw-border rounded-md text-pw-ink"
                  >
                    <option value="all">Full coverage</option>
                    <option value="7d">Last 7 days</option>
                    <option value="30d">Last 30 days</option>
                    <option value="90d">Last 90 days</option>
                  </select>
                  <select
                    aria-label="Select interval"
                    value={interval}
                    onChange={(e) => setInterval(e.target.value)}
                    className="h-8 px-2.5 text-xs bg-pw-surface border border-pw-border rounded-md text-pw-ink"
                  >
                    <option value="auto">Auto interval</option>
                    <option value="raw">Raw records</option>
                    <option value="hourly">Hourly</option>
                    <option value="daily">Daily</option>
                    <option value="weekly">Weekly</option>
                    <option value="monthly">Monthly</option>
                  </select>
                </>
              ) : null
            }
          >
            {!activeDataset || !hasEnergyData ? (
              <EmptyState
                icon={Database}
                title="No historical consumption data"
                description="Upload a CSV dataset with timestamp and energy consumption columns to display consumption trends."
                actionLabel="Upload Dataset"
                actionTo="/data-management"
                compact
              />
            ) : (
              <div className="h-[270px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={timeSeries} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                    <XAxis dataKey="label" tick={{ fontSize: 11, fill: '#606B63' }} minTickGap={24} />
                    <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={56} />
                    <Tooltip
                      contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }}
                      formatter={(val) => [`${formatNumber(val, 2)} ${unit}`, 'Energy']}
                    />
                    <Area
                      type="monotone"
                      dataKey="energyDisplay"
                      name={`Energy (${unit})`}
                      stroke="#1B5E42"
                      strokeWidth={2}
                      fill="#1B5E42"
                      fillOpacity={0.12}
                      isAnimationActive={false}
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            )}
          </ChartContainer>
        </div>

        <ChartContainer
          title="Historical vs. Forecasted Demand"
          description="Projected demand compared with past observations."
          unit={unit}
          dataSource={forecastResult ? `${forecastResult.modelName} (${forecastResult.datasetName})` : undefined}
        >
          {!forecastResult ? (
            <EmptyState
              icon={TrendingUp}
              title="Forecast unavailable"
              description="Demand projections appear here after a forecasting run completes on historical consumption data."
              actionLabel="Open Demand Forecast"
              actionTo="/demand-forecast"
              compact
            />
          ) : (
            <div className="h-[270px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart
                  data={forecastResult.combinedSeries.slice(-60).map((d) => ({
                    label: d.label,
                    historical: convertEnergy(d.historicalKwh, unit),
                    forecast: convertEnergy(d.forecastKwh, unit),
                  }))}
                  margin={{ top: 8, right: 12, left: 0, bottom: 8 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={20} />
                  <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={52} />
                  <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                  <Line type="monotone" dataKey="historical" name={`Historical (${unit})`} stroke="#41515B" strokeWidth={2} dot={false} isAnimationActive={false} />
                  <Line type="monotone" dataKey="forecast" name={`Forecast (${unit})`} stroke="#1B5E42" strokeWidth={2} strokeDasharray="5 3" dot={false} isAnimationActive={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>
      </div>

      {/* Secondary Row: Peak Demand, Equipment Breakdown, Energy Intensity, Anomaly Overview */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <ChartContainer
          title="Peak Interval Overview"
          description="Highest recorded energy consumption intervals in the current dataset."
          unit={unit}
          dataSource={sourceLabel}
        >
          {!hasEnergyData || peakOverview.length === 0 ? (
            <EmptyState
              icon={BarChart3}
              title="No peak interval data"
              description="Upload energy consumption records to inspect peak load intervals."
              compact
            />
          ) : (
            <div className="h-[220px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={peakOverview} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} />
                  <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={50} />
                  <Tooltip
                    contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }}
                    formatter={(val) => [`${formatNumber(val, 2)} ${unit}`, 'Interval Energy']}
                  />
                  <Bar dataKey="peakDisplay" fill="#1E6B6B" radius={[3, 3, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>

        {hasEquipmentData ? (
          <ChartContainer
            title="Energy Consumption by Equipment"
            description="Total energy attributed to each mapped machine or asset."
            unit={unit}
            dataSource={sourceLabel}
          >
            <div className="h-[220px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={equipmentData} layout="vertical" margin={{ top: 8, right: 16, left: 10, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis type="number" tick={{ fontSize: 11, fill: '#606B63' }} />
                  <YAxis type="category" dataKey="equipment" tick={{ fontSize: 11, fill: '#606B63' }} width={86} />
                  <Tooltip
                    contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }}
                    formatter={(val) => [`${formatNumber(val, 2)} ${unit}`, 'Total Energy']}
                  />
                  <Bar dataKey="energyDisplay" fill="#41515B" radius={[0, 3, 3, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </ChartContainer>
        ) : (
          <ChartContainer
            title="Energy Consumption by Equipment"
            description="Breakdown across individual machines when equipment data is mapped."
          >
            <EmptyState
              icon={BarChart3}
              title={
                !activeDataset
                  ? 'Equipment column required'
                  : activeDataset.recordCount === 0
                    ? 'No data records in dataset'
                    : activeDataset.columnMapping?.equipment
                      ? 'No equipment readings available'
                      : 'Equipment column required'
              }
              description={
                activeDataset?.recordCount === 0
                  ? 'The uploaded CSV contains column headers only. Upload populated rows to break down consumption by equipment.'
                  : activeDataset?.columnMapping?.equipment
                    ? 'The Equipment column is mapped, but no valid energy records are present for the selected window.'
                    : 'Include or map an Equipment / Machine column in Data Management to view per-asset electricity consumption.'
              }
              actionLabel={activeDataset?.columnMapping?.equipment && activeDataset.recordCount > 0 ? undefined : 'Map Columns'}
              actionTo={activeDataset?.columnMapping?.equipment && activeDataset.recordCount > 0 ? undefined : '/data-management'}
              compact
            />
          </ChartContainer>
        )}

        <ChartContainer
          title="Energy Intensity Trend"
          description="Electricity consumed per unit of production output over time."
          unit={`${unit}/unit`}
          dataSource={sourceLabel}
        >
          {!hasProductionData || !timeSeries.some((p) => p.intensityDisplay !== null) ? (
            <EmptyState
              icon={CalendarClock}
              title={
                !activeDataset
                  ? 'Production output required'
                  : activeDataset.recordCount === 0
                    ? 'No data records in dataset'
                    : activeDataset.columnMapping?.production
                      ? 'No valid paired output values'
                      : 'Production output required'
              }
              description={
                activeDataset?.recordCount === 0
                  ? 'The uploaded CSV contains column headers only. Upload populated rows to calculate energy per unit.'
                  : activeDataset?.columnMapping?.production
                    ? 'The Production Output column is mapped, but no positive paired energy and output records exist in this window.'
                    : 'Include a numeric production output column alongside energy readings to track energy per unit over time.'
              }
              compact
            />
          ) : (
            <div className="h-[220px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={timeSeries} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="label" tick={{ fontSize: 11, fill: '#606B63' }} minTickGap={24} />
                  <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={50} />
                  <Tooltip
                    contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }}
                    formatter={(val) => [`${formatNumber(val, 3)} ${unit}/unit`, 'Intensity']}
                  />
                  <Line type="monotone" dataKey="intensityDisplay" stroke="#A14A06" strokeWidth={2} dot={false} isAnimationActive={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>

        <ChartContainer
          title="Anomaly Overview"
          description="Distribution of normal vs. flagged records from the latest anomaly analysis."
          dataSource={anomalyResult ? `${anomalyResult.method} (${anomalyResult.datasetName})` : undefined}
        >
          {!anomalyResult ? (
            <EmptyState
              icon={Activity}
              title="No anomalies analyzed"
              description="Run anomaly detection on a prepared dataset to review flagged events and severity distribution."
              actionLabel="Open Anomaly Detection"
              actionTo="/anomaly-detection"
              compact
            />
          ) : (
            <div className="h-[220px] w-full">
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
      </div>

      {/* Bottom Summary Row */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        <section className="lg:col-span-2 bg-pw-surface border border-pw-border rounded-lg p-5 space-y-4">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-sm font-display font-semibold text-pw-ink">
              Energy Performance Summary &amp; Operational Insights
            </h2>
            {activeDataset?.validation?.coverageStart && (
              <span className="text-xs font-mono text-pw-ink-muted">
                {formatDateOnly(activeDataset.validation.coverageStart, dateFormat)} – {formatDateOnly(activeDataset.validation.coverageEnd, dateFormat)}
              </span>
            )}
          </div>

          <div className="divide-y divide-pw-border text-xs">
            <div className="py-2.5 flex flex-col sm:flex-row sm:items-baseline justify-between gap-1">
              <span className="font-medium text-pw-ink">Data Completeness</span>
              <span className="font-mono text-pw-ink-secondary">
                {activeDataset
                  ? `${activeDataset.validation.completenessPercent.toFixed(1)}% populated across ${activeDataset.recordCount.toLocaleString()} records`
                  : 'No dataset uploaded'}
              </span>
            </div>
            <div className="py-2.5 flex flex-col sm:flex-row sm:items-baseline justify-between gap-1">
              <span className="font-medium text-pw-ink">Production Energy Intensity</span>
              <span className="font-mono text-pw-ink-secondary">
                {summary?.energyPerUnitKwh !== null && summary?.energyPerUnitKwh !== undefined
                  ? `${formatEnergyValue(summary.energyPerUnitKwh, unit)} ${unit}/unit average`
                  : 'Requires paired energy and production output columns'}
              </span>
            </div>
            <div className="py-2.5 flex flex-col sm:flex-row sm:items-baseline justify-between gap-1">
              <span className="font-medium text-pw-ink">Recent Anomaly Events</span>
              <span className="text-pw-ink-secondary">
                {anomalyResult
                  ? `${anomalyResult.detectedCount} flagged (${anomalyResult.highSeverityCount} high severity) across ${anomalyResult.recordsAnalyzed.toLocaleString()} records`
                  : 'No anomaly analysis has been executed.'}
              </span>
            </div>
            <div className="py-2.5 flex flex-col sm:flex-row sm:items-baseline justify-between gap-1">
              <span className="font-medium text-pw-ink">Production Planning Overview</span>
              <span className="text-pw-ink-secondary">
                {productionEvaluations.length > 0
                  ? `${productionEvaluations.length} order(s) evaluated — latest: ${productionEvaluations[0].orderName} (${productionEvaluations[0].orderStatus})`
                  : 'No production orders scheduled yet.'}
              </span>
            </div>
          </div>
        </section>

        <section className="bg-pw-surface border border-pw-border rounded-lg p-5">
          <h2 className="text-sm font-display font-semibold text-pw-ink">
            Quick Access
          </h2>
          <p className="mt-1 text-xs text-pw-ink-secondary">
            Jump directly to PowerWise modules.
          </p>
          <div className="mt-4 flex flex-col gap-1.5">
            {[
              { to: '/energy-analytics', label: 'Energy Analytics', icon: BarChart3 },
              { to: '/demand-forecast', label: 'Demand Forecast', icon: TrendingUp },
              { to: '/anomaly-detection', label: 'Anomaly Detection', icon: Activity },
              { to: '/production-planner', label: 'Production Planner', icon: CalendarClock },
              { to: '/reports', label: 'Reports and Insights', icon: FileText },
            ].map(({ to, label, icon: Icon }) => (
              <Link
                key={to}
                to={to}
                className="flex items-center justify-between gap-2 px-3 py-2 text-xs font-medium text-pw-ink bg-pw-subtle/70 border border-pw-border rounded-md hover:border-pw-accent/50 hover:text-pw-accent transition-colors"
              >
                <span className="inline-flex items-center gap-2">
                  <Icon className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                  {label}
                </span>
                <ArrowRight className="w-3.5 h-3.5 shrink-0 text-pw-ink-muted" aria-hidden="true" />
              </Link>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}

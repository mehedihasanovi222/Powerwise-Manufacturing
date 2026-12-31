import { useState, useMemo, useEffect } from 'react';
import {
  ResponsiveContainer,
  LineChart,
  Line,
  BarChart,
  Bar,
  ScatterChart,
  Scatter,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
} from 'recharts';
import { BarChart3, Filter, RotateCcw } from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';
import { useDocumentTitle } from '../../hooks/useDocumentTitle.js';
import { PageHeader } from '../../components/common/PageHeader.jsx';
import { KpiCard } from '../../components/common/KpiCard.jsx';
import { ChartContainer } from '../../components/charts/ChartContainer.jsx';
import { EmptyState } from '../../components/common/EmptyState.jsx';
import { ExportControls } from '../../components/common/ExportControls.jsx';
import { DataTable } from '../../components/tables/DataTable.jsx';
import { FormField } from '../../components/forms/FormField.jsx';
import { SelectField } from '../../components/forms/SelectField.jsx';
import {
  filterRecords,
  computeEnergySummary,
  buildTimeSeries,
  buildEquipmentBreakdown,
  buildPeakDemandPeriods,
  buildProductionScatter,
} from '../../utils/dataAnalytics.js';
import {
  convertEnergy,
  formatEnergyValue,
  formatNumber,
  formatDateTime,
} from '../../utils/formatters.js';
import { downloadCsv } from '../../utils/exportUtils.js';

const EMPTY_FILTERS = {
  startDate: '',
  endDate: '',
  shift: 'all',
  equipment: 'all',
  category: 'all',
};

export function EnergyAnalyticsPage() {
  useDocumentTitle('Energy Analytics');
  const { activeDataset, activeFilterOptions, preferences, pushToast } = useAppContext();
  const unit = preferences.workspace.energyUnit;
  const dateFormat = preferences.workspace.dateFormat;
  const timeFormat = preferences.workspace.timeFormat;

  const [draftFilters, setDraftFilters] = useState(EMPTY_FILTERS);
  const [appliedFilters, setAppliedFilters] = useState(EMPTY_FILTERS);
  const [comparisonPeriod, setComparisonPeriod] = useState('daily');

  useEffect(() => {
    setDraftFilters(EMPTY_FILTERS);
    setAppliedFilters(EMPTY_FILTERS);
  }, [activeDataset?.id]);

  const filteredRecords = useMemo(() => {
    if (!activeDataset) return [];
    return filterRecords(activeDataset.records, appliedFilters);
  }, [activeDataset, appliedFilters]);

  const summary = useMemo(() => computeEnergySummary(filteredRecords), [filteredRecords]);
  const timeSeries = useMemo(
    () =>
      buildTimeSeries(filteredRecords, 'auto').map((d) => ({
        ...d,
        energyDisplay: convertEnergy(d.energyKwh, unit),
        intensityDisplay: convertEnergy(d.energyIntensity, unit),
      })),
    [filteredRecords, unit]
  );

  const comparisonSeries = useMemo(
    () =>
      buildTimeSeries(filteredRecords, comparisonPeriod).map((d) => ({
        ...d,
        energyDisplay: convertEnergy(d.energyKwh, unit),
      })),
    [filteredRecords, comparisonPeriod, unit]
  );

  const peakPeriods = useMemo(
    () =>
      buildPeakDemandPeriods(filteredRecords).map((d) => ({
        ...d,
        peakDisplay: convertEnergy(d.peakKwh, unit),
      })),
    [filteredRecords, unit]
  );

  const equipmentData = useMemo(
    () =>
      buildEquipmentBreakdown(filteredRecords).map((d) => ({
        ...d,
        energyDisplay: convertEnergy(d.energyKwh, unit),
      })),
    [filteredRecords, unit]
  );

  const scatterData = useMemo(
    () =>
      buildProductionScatter(filteredRecords).map((d) => ({
        ...d,
        energyDisplay: convertEnergy(d.energyKwh, unit),
      })),
    [filteredRecords, unit]
  );

  const hasEnergyData = Boolean(summary && summary.validEnergyCount > 0);
  const hasProductionData = Boolean(summary && summary.validProductionCount > 0);
  const hasCostData = Boolean(summary && summary.validCostCount > 0);
  const hasEquipmentData = equipmentData.length > 0;
  const hasCategoryFilter = activeFilterOptions.categories.length > 0;

  const handleApplyFilters = (e) => {
    e.preventDefault();
    if (draftFilters.startDate && draftFilters.endDate && draftFilters.startDate > draftFilters.endDate) {
      pushToast('Start Date must be on or before End Date.', 'warning');
      return;
    }
    const nextFiltered = filterRecords(activeDataset?.records || [], draftFilters);
    setAppliedFilters({ ...draftFilters });
    if (nextFiltered.length === 0) {
      pushToast('No records match the selected filters.', 'warning');
    } else {
      pushToast(`Filters applied — ${nextFiltered.length.toLocaleString()} matching record(s).`, 'info');
    }
  };

  const handleResetFilters = () => {
    setDraftFilters(EMPTY_FILTERS);
    setAppliedFilters(EMPTY_FILTERS);
  };

  const handleExportCsv = () => {
    if (filteredRecords.length === 0) return;
    const headers = [
      'timestamp',
      `energy_${unit.toLowerCase()}`,
      'production_output',
      `energy_intensity_${unit.toLowerCase()}_per_unit`,
      'energy_cost',
      'equipment',
      'shift',
      'category',
    ];
    const rows = filteredRecords.map((r) => ({
      timestamp: r.timestamp || r.rawTimestamp || '',
      [`energy_${unit.toLowerCase()}`]: r.energyKwh !== null ? convertEnergy(r.energyKwh, unit)?.toFixed(4) : '',
      production_output: r.productionOutput ?? '',
      [`energy_intensity_${unit.toLowerCase()}_per_unit`]:
        r.energyIntensity !== null ? convertEnergy(r.energyIntensity, unit)?.toFixed(4) : '',
      energy_cost: r.energyCost !== null ? r.energyCost.toFixed(2) : '',
      equipment: r.equipment || '',
      shift: r.shift || '',
      category: r.category || '',
    }));
    const ok = downloadCsv(headers, rows, `powerwise_energy_analytics_${activeDataset?.name || 'export'}`);
    if (ok) {
      pushToast(`Exported ${rows.length} record(s) to CSV.`, 'success');
    } else {
      pushToast('CSV export could not be started in this browser.', 'warning');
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
      {
        key: 'equipment',
        label: 'Equipment / Machine',
        render: (r) => r.equipment || '—',
      },
      {
        key: 'energyKwh',
        label: `Energy (${unit})`,
        align: 'right',
        render: (r) => (r.energyKwh !== null ? formatEnergyValue(r.energyKwh, unit) : '—'),
      },
      {
        key: 'productionOutput',
        label: 'Output',
        align: 'right',
        render: (r) => (r.productionOutput !== null ? formatNumber(r.productionOutput, 0) : '—'),
      },
      {
        key: 'energyIntensity',
        label: `Intensity (${unit}/unit)`,
        align: 'right',
        render: (r) => (r.energyIntensity !== null ? formatEnergyValue(r.energyIntensity, unit) : '—'),
      },
      ...(hasCostData
        ? [
            {
              key: 'energyCost',
              label: 'Cost ($)',
              align: 'right',
              render: (r) => (r.energyCost !== null ? `$${formatNumber(r.energyCost, 2)}` : '—'),
            },
          ]
        : []),
      {
        key: 'category',
        label: 'Category / Shift',
        render: (r) => r.category || r.shift || '—',
      },
    ],
    [unit, dateFormat, timeFormat, hasCostData]
  );

  const sourceLabel = activeDataset ? activeDataset.name : 'No dataset uploaded';

  return (
    <div className="space-y-6">
      <PageHeader
        title="Energy Analytics"
        description="Analyze historical electricity consumption patterns, compare periods, and evaluate energy efficiency."
        meta={
          <>
            <span>{sourceLabel}</span>
            {activeDataset && (
              <>
                <span aria-hidden="true">·</span>
                <span className="font-mono tabular-nums">
                  {filteredRecords.length.toLocaleString()} of {activeDataset.recordCount.toLocaleString()} records
                </span>
              </>
            )}
          </>
        }
        actions={
          <ExportControls
            onExportCsv={handleExportCsv}
            csvDisabled={!activeDataset || filteredRecords.length === 0}
            disabledTitle="Upload a dataset to export records"
          />
        }
      />

      {/* Filter Panel */}
      <form
        onSubmit={handleApplyFilters}
        className="bg-pw-surface border border-pw-border rounded-lg p-4 sm:p-5"
        aria-label="Energy analytics filters"
      >
        <div className={`grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 ${hasCategoryFilter ? 'xl:grid-cols-5' : 'xl:grid-cols-4'} gap-3.5`}>
          <FormField
            id="ea-start-date"
            label="Start Date"
            type="date"
            value={draftFilters.startDate}
            onChange={(e) => setDraftFilters((f) => ({ ...f, startDate: e.target.value }))}
            disabled={!activeDataset}
          />
          <FormField
            id="ea-end-date"
            label="End Date"
            type="date"
            value={draftFilters.endDate}
            onChange={(e) => setDraftFilters((f) => ({ ...f, endDate: e.target.value }))}
            disabled={!activeDataset}
          />
          <SelectField
            id="ea-equipment"
            label="Equipment / Machine"
            value={draftFilters.equipment}
            onChange={(e) => setDraftFilters((f) => ({ ...f, equipment: e.target.value }))}
            disabled={!activeDataset || activeFilterOptions.equipment.length === 0}
            options={[
              {
                value: 'all',
                label: activeFilterOptions.equipment.length > 0 ? 'All equipment' : 'Not mapped',
              },
              ...activeFilterOptions.equipment.map((eq) => ({ value: eq, label: eq })),
            ]}
          />
          <SelectField
            id="ea-shift"
            label="Production Shift"
            value={draftFilters.shift}
            onChange={(e) => setDraftFilters((f) => ({ ...f, shift: e.target.value }))}
            disabled={!activeDataset || activeFilterOptions.shifts.length === 0}
            options={[
              {
                value: 'all',
                label: activeFilterOptions.shifts.length > 0 ? 'All shifts' : 'Not mapped',
              },
              ...activeFilterOptions.shifts.map((s) => ({ value: s, label: s })),
            ]}
          />
          {hasCategoryFilter && (
            <SelectField
              id="ea-category"
              label="Production Category"
              value={draftFilters.category}
              onChange={(e) => setDraftFilters((f) => ({ ...f, category: e.target.value }))}
              options={[
                { value: 'all', label: 'All categories' },
                ...activeFilterOptions.categories.map((cat) => ({ value: cat, label: cat })),
              ]}
            />
          )}
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2.5">
          <button
            type="submit"
            disabled={!activeDataset}
            className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover disabled:opacity-45 disabled:cursor-not-allowed transition-colors cursor-pointer"
          >
            <Filter className="w-3.5 h-3.5" aria-hidden="true" />
            Apply Filters
          </button>
          <button
            type="button"
            onClick={handleResetFilters}
            disabled={!activeDataset}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle disabled:opacity-45 disabled:cursor-not-allowed transition-colors cursor-pointer"
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            Reset Filters
          </button>
        </div>
      </form>

      {/* KPI Metrics */}
      <div className={`grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 ${hasCostData ? 'xl:grid-cols-4 2xl:grid-cols-7' : '2xl:grid-cols-6'} gap-4`}>
        <KpiCard
          label="Total Consumption"
          value={hasEnergyData ? formatEnergyValue(summary.totalEnergyKwh, unit) : null}
          unit={unit}
          context="Filtered total"
        />
        <KpiCard
          label="Average Consumption"
          value={hasEnergyData ? formatEnergyValue(summary.avgEnergyKwh, unit) : null}
          unit={unit}
          context="Per record mean"
        />
        <KpiCard
          label="Maximum Consumption"
          value={hasEnergyData ? formatEnergyValue(summary.maxEnergyKwh, unit) : null}
          unit={unit}
          context="Highest reading"
        />
        <KpiCard
          label="Minimum Consumption"
          value={hasEnergyData ? formatEnergyValue(summary.minEnergyKwh, unit) : null}
          unit={unit}
          context="Lowest reading"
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
              ? 'Measured demand'
              : summary?.inferredIntervalHours
                ? `Derived (${summary.inferredIntervalHours} h interval)`
                : undefined
          }
          unavailableLabel={activeDataset ? 'Demand or timestamps needed' : 'Dataset required'}
        />
        <KpiCard
          label="Energy Intensity"
          value={
            summary?.energyPerUnitKwh !== null && summary?.energyPerUnitKwh !== undefined
              ? formatEnergyValue(summary.energyPerUnitKwh, unit)
              : null
          }
          unit={`${unit}/unit`}
          context="Per unit ratio"
          unavailableLabel={
            !activeDataset
              ? 'Dataset required'
              : activeDataset.recordCount === 0
                ? 'No data rows in CSV'
                : activeDataset.columnMapping?.production
                  ? 'Valid numeric output needed'
                  : 'Production column needed'
          }
        />
        {hasCostData && (
          <KpiCard
            label="Total Energy Cost"
            value={`$${formatNumber(summary.totalCost, 2)}`}
            context="Filtered period"
            tone="accent"
          />
        )}
      </div>

      {/* Charts & Analysis */}
      <div className="space-y-5">
        {/* Energy Efficiency Overview */}
        <section className="bg-pw-surface border border-pw-border rounded-lg p-5">
          <h2 className="text-sm font-display font-semibold text-pw-ink">
            Energy Efficiency Overview
          </h2>
          <p className="mt-1 text-xs text-pw-ink-secondary">
            {hasProductionData && summary?.pairedCount > 0
              ? `Observed range of energy consumption relative to production output across ${summary.pairedCount.toLocaleString()} paired records.`
              : 'Upload a dataset with paired energy consumption and production output columns to review efficiency ranges.'}
          </p>
          <div className="mt-4 grid grid-cols-1 sm:grid-cols-3 gap-4 text-xs">
            <div className="p-3.5 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Lowest Intensity (Most Efficient Interval)</p>
              <p className="mt-1 font-mono font-semibold text-base text-pw-accent tabular-nums">
                {summary?.bestIntensityKwh !== null && summary?.bestIntensityKwh !== undefined
                  ? `${formatEnergyValue(summary.bestIntensityKwh, unit)} ${unit}/unit`
                  : '—'}
              </p>
            </div>
            <div className="p-3.5 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Weighted Average Intensity</p>
              <p className="mt-1 font-mono font-semibold text-base text-pw-ink tabular-nums">
                {summary?.energyPerUnitKwh !== null && summary?.energyPerUnitKwh !== undefined
                  ? `${formatEnergyValue(summary.energyPerUnitKwh, unit)} ${unit}/unit`
                  : '—'}
              </p>
            </div>
            <div className="p-3.5 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Highest Intensity Interval</p>
              <p className="mt-1 font-mono font-semibold text-base text-pw-warn tabular-nums">
                {summary?.worstIntensityKwh !== null && summary?.worstIntensityKwh !== undefined
                  ? `${formatEnergyValue(summary.worstIntensityKwh, unit)} ${unit}/unit`
                  : '—'}
              </p>
            </div>
          </div>
        </section>

        {/* Disruption, Backup & Production Loss Analysis */}
        <section className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-4">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-sm font-display font-semibold text-pw-ink">
              Disruption, Backup &amp; Production Loss Analysis
            </h2>
            <span className="text-xs text-pw-ink-muted">
              Optional mapped operational fields
            </span>
          </div>
          {!summary?.hasDisruptionData && !summary?.hasBackupData && !summary?.hasProductionLossData ? (
            <p className="text-xs text-pw-ink-muted leading-relaxed">
              No disruption, backup power, or production loss fields are populated in the current dataset. To populate this section, map optional CSV columns such as <span className="font-mono text-pw-ink-secondary">grid_disruption_status, disruption_duration_min, backup_energy_kwh, backup_energy_cost, downtime_duration_min</span>, or <span className="font-mono text-pw-ink-secondary">lost_production_units</span> in Data Management.
            </p>
          ) : null}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6 gap-3.5 text-xs">
            {[
              {
                label: 'Disruption Events',
                value: summary?.disruptionEventCount !== null && summary?.disruptionEventCount !== undefined ? summary.disruptionEventCount.toLocaleString() : '—',
                sub: summary?.hasDisruptionData ? 'Flagged supply events' : 'Column not mapped',
              },
              {
                label: 'Disruption Duration',
                value: summary?.totalDisruptionMinutes !== null && summary?.totalDisruptionMinutes !== undefined ? `${formatNumber(summary.totalDisruptionMinutes, 0)} min` : '—',
                sub: summary?.totalDisruptionMinutes !== null && summary?.totalDisruptionMinutes !== undefined ? `${formatNumber(summary.totalDisruptionMinutes / 60, 1)} hr(s)` : 'Column not mapped',
              },
              {
                label: 'Backup Energy Used',
                value: summary?.totalBackupEnergyKwh !== null && summary?.totalBackupEnergyKwh !== undefined ? `${formatEnergyValue(summary.totalBackupEnergyKwh, unit)} ${unit}` : '—',
                sub: summary?.backupRecordCount ? `${summary.backupRecordCount} backup row(s)` : 'Column not mapped',
              },
              {
                label: 'Backup Energy Cost',
                value: summary?.totalBackupEnergyCost !== null && summary?.totalBackupEnergyCost !== undefined ? `$${formatNumber(summary.totalBackupEnergyCost, 2)}` : '—',
                sub: summary?.totalBackupEnergyCost !== null && summary?.totalBackupEnergyCost !== undefined ? 'Recorded backup cost' : 'Column not mapped',
              },
              {
                label: 'Production Downtime',
                value: summary?.totalDowntimeMinutes !== null && summary?.totalDowntimeMinutes !== undefined ? `${formatNumber(summary.totalDowntimeMinutes, 0)} min` : '—',
                sub: summary?.totalDowntimeMinutes !== null && summary?.totalDowntimeMinutes !== undefined ? `${formatNumber(summary.totalDowntimeMinutes / 60, 1)} hr(s)` : 'Column not mapped',
              },
              {
                label: 'Lost Production Units',
                value: summary?.totalLostUnits !== null && summary?.totalLostUnits !== undefined ? formatNumber(summary.totalLostUnits, 0) : '—',
                sub: summary?.totalLostUnits !== null && summary?.totalLostUnits !== undefined ? 'Reported lost units' : 'Column not mapped',
              },
            ].map((item) => (
              <div key={item.label} className="p-3.5 bg-pw-subtle/60 border border-pw-border rounded-md">
                <p className="text-[11px] font-medium text-pw-ink-muted">{item.label}</p>
                <p className="mt-1 font-mono font-semibold text-base text-pw-ink tabular-nums">{item.value}</p>
                <p className="mt-0.5 text-[11px] text-pw-ink-muted">{item.sub}</p>
              </div>
            ))}
          </div>
        </section>

        <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
          {/* 1. Energy Consumption Trend */}
          <ChartContainer
            title="1. Energy Consumption Trend"
            description="Historical electricity consumption across the selected period (see Chart 5 for energy intensity)."
            unit={unit}
            dataSource={sourceLabel}
          >
            {!activeDataset || !hasEnergyData ? (
              <EmptyState
                icon={BarChart3}
                title="Upload a dataset to view energy analytics."
                description="Historical energy readings and timestamps populate this trend chart."
                actionLabel="Upload Dataset"
                actionTo="/data-management"
                compact
              />
            ) : (
              <div className="h-[260px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={timeSeries} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                    <XAxis dataKey="label" tick={{ fontSize: 11, fill: '#606B63' }} minTickGap={24} />
                    <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={54} />
                    <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                    <Line
                      type="monotone"
                      dataKey="energyDisplay"
                      name={`Energy (${unit})`}
                      stroke="#1B5E42"
                      strokeWidth={2}
                      dot={false}
                      isAnimationActive={false}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </ChartContainer>

          {/* 2. Daily, Weekly, Monthly Comparison */}
          <ChartContainer
            title="2. Period Consumption Comparison"
            unit={unit}
            dataSource={sourceLabel}
            controls={
              <div className="inline-flex items-center p-0.5 bg-pw-subtle border border-pw-border rounded-md">
                {['daily', 'weekly', 'monthly'].map((p) => (
                  <button
                    key={p}
                    type="button"
                    onClick={() => setComparisonPeriod(p)}
                    className={`px-2.5 py-1 text-xs font-medium capitalize rounded transition-colors cursor-pointer ${
                      comparisonPeriod === p
                        ? 'bg-pw-surface text-pw-ink shadow-sm'
                        : 'text-pw-ink-secondary hover:text-pw-ink'
                    }`}
                  >
                    {p}
                  </button>
                ))}
              </div>
            }
          >
            {!activeDataset || !hasEnergyData || comparisonSeries.length === 0 ? (
              <EmptyState
                icon={BarChart3}
                title="No period comparison available"
                description="Upload timestamped energy records to compare daily, weekly, and monthly totals."
                compact
              />
            ) : (
              <div className="h-[260px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={comparisonSeries} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                    <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={16} />
                    <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={52} />
                    <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                    <Bar dataKey="energyDisplay" name={`Energy (${unit})`} fill="#41515B" radius={[3, 3, 0, 0]} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </ChartContainer>

          {/* 3. Peak Interval Analysis */}
          <ChartContainer
            title="3. Peak Interval Analysis"
            description="Top 10 highest observed energy intervals."
            unit={unit}
            dataSource={sourceLabel}
          >
            {!activeDataset || !hasEnergyData || peakPeriods.length === 0 ? (
              <EmptyState
                icon={BarChart3}
                title="No peak interval data available"
                description="Upload energy consumption records to rank the highest usage intervals."
                compact
              />
            ) : (
              <div className="h-[260px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={peakPeriods} layout="vertical" margin={{ top: 8, right: 16, left: 10, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                    <XAxis type="number" tick={{ fontSize: 11, fill: '#606B63' }} />
                    <YAxis type="category" dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} width={88} />
                    <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                    <Bar dataKey="peakDisplay" name={`Energy (${unit})`} fill="#1E6B6B" radius={[0, 3, 3, 0]} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </ChartContainer>

          {/* 4. Equipment-wise Energy Consumption */}
          <ChartContainer
            title="4. Equipment-wise Energy Consumption"
            description="Cumulative consumption grouped by equipment or machine."
            unit={unit}
            dataSource={sourceLabel}
          >
            {!hasEquipmentData ? (
              <EmptyState
                icon={BarChart3}
                title={
                  !activeDataset
                    ? 'No equipment breakdown available'
                    : activeDataset.recordCount === 0
                      ? 'No data records in dataset'
                      : activeDataset.columnMapping?.equipment
                        ? 'No equipment readings matched'
                        : 'Equipment column required'
                }
                description={
                  !activeDataset
                    ? 'Include or map an Equipment / Machine column in Data Management to compare consumption across assets.'
                    : activeDataset.recordCount === 0
                      ? 'The uploaded CSV contains column headers only. Upload populated rows to compare equipment consumption.'
                      : activeDataset.columnMapping?.equipment
                        ? 'The Equipment column is mapped, but no valid energy records matched the current filters.'
                        : 'Include or map an Equipment / Machine column in Data Management to compare consumption across assets.'
                }
                compact
              />
            ) : (
              <div className="h-[260px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={equipmentData} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                    <XAxis dataKey="equipment" tick={{ fontSize: 11, fill: '#606B63' }} />
                    <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={52} />
                    <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                    <Bar dataKey="energyDisplay" name={`Energy (${unit})`} fill="#1B5E42" radius={[3, 3, 0, 0]} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </ChartContainer>

          {/* 5. Energy Intensity Analysis */}
          <ChartContainer
            title="5. Energy Intensity Analysis"
            description="Energy per unit of production output over time."
            unit={`${unit}/unit`}
            dataSource={sourceLabel}
          >
            {!hasProductionData || !timeSeries.some((p) => p.intensityDisplay !== null) ? (
              <EmptyState
                icon={BarChart3}
                title={
                  !activeDataset
                    ? 'No energy intensity data available'
                    : activeDataset.recordCount === 0
                      ? 'No data records in dataset'
                      : activeDataset.columnMapping?.production
                        ? 'No valid paired output values'
                        : 'Production output required'
                }
                description={
                  activeDataset?.recordCount === 0
                    ? 'The uploaded CSV contains column headers only. Upload populated rows to compute energy per unit.'
                    : activeDataset?.columnMapping?.production
                      ? 'The Production Output column is mapped, but no positive paired energy and output readings matched the current filters.'
                      : 'Pair energy readings with numeric production output to track energy consumed per unit.'
                }
                compact
              />
            ) : (
              <div className="h-[260px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={timeSeries} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                    <XAxis dataKey="label" tick={{ fontSize: 11, fill: '#606B63' }} minTickGap={24} />
                    <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={52} />
                    <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                    <Line type="monotone" dataKey="intensityDisplay" name={`Intensity (${unit}/unit)`} stroke="#A14A06" strokeWidth={2} dot={false} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </ChartContainer>

          {/* 6. Energy Cost Analysis */}
          <ChartContainer
            title="6. Energy Cost Analysis"
            description="Electricity cost trend computed from mapped cost or tariff columns."
            unit="USD ($)"
            dataSource={sourceLabel}
          >
            {!hasCostData ? (
              <EmptyState
                icon={BarChart3}
                title={activeDataset ? 'Cost or tariff column required' : 'No energy cost data available'}
                description="Include or map an electricity cost or tariff rate column in Data Management to view cost trends."
                compact
              />
            ) : (
              <div className="h-[260px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={comparisonSeries} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                    <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={16} />
                    <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={54} />
                    <Tooltip
                      contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }}
                      formatter={(val) => [`$${formatNumber(val, 2)}`, 'Cost']}
                    />
                    <Bar dataKey="energyCost" name="Cost ($)" fill="#1B5E42" radius={[3, 3, 0, 0]} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </ChartContainer>
        </div>

        {/* 7. Production vs Energy Consumption */}
        <ChartContainer
          title="7. Production vs. Energy Consumption"
          description="Relationship between production output volume and electricity consumed."
          unit={`${unit} vs units`}
          dataSource={sourceLabel}
        >
          {scatterData.length === 0 ? (
            <EmptyState
              icon={BarChart3}
              title={activeDataset ? 'Paired production records required' : 'No production comparison available'}
              description="Map both energy consumption and production output columns to inspect output versus electricity usage."
              compact
            />
          ) : (
            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <ScatterChart margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis type="number" dataKey="productionOutput" name="Output" tick={{ fontSize: 11, fill: '#606B63' }} />
                  <YAxis type="number" dataKey="energyDisplay" name={`Energy (${unit})`} tick={{ fontSize: 11, fill: '#606B63' }} width={54} />
                  <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                  <Scatter name="Observation" data={scatterData} fill="#1B5E42" isAnimationActive={false} />
                </ScatterChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartContainer>

        {/* Detailed Table */}
        <section className="space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-sm font-display font-semibold text-pw-ink">
              Detailed Consumption Records
            </h2>
            <span className="text-xs text-pw-ink-muted font-mono tabular-nums">
              {filteredRecords.length.toLocaleString()} row(s)
            </span>
          </div>
          <DataTable
            columns={columns}
            rows={filteredRecords}
            pageSize={12}
            initialSortKey="timestamp"
            initialSortDir="asc"
            caption="Detailed historical energy consumption records"
            emptyState={
              <EmptyState
                title={activeDataset ? 'No matching records' : 'No records uploaded yet'}
                description={
                  activeDataset
                    ? 'Adjust or reset your filter parameters to view dataset rows.'
                    : 'Upload a dataset to view detailed consumption records.'
                }
                compact
              />
            }
          />
        </section>
      </div>
    </div>
  );
}

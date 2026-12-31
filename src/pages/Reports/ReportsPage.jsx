import { useState, useMemo, useRef } from 'react';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
} from 'recharts';
import { FileText, Eye, Download, Printer } from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';
import { useDocumentTitle } from '../../hooks/useDocumentTitle.js';
import { PageHeader } from '../../components/common/PageHeader.jsx';
import { EmptyState } from '../../components/common/EmptyState.jsx';
import { Modal } from '../../components/common/Modal.jsx';
import { SelectField } from '../../components/forms/SelectField.jsx';
import { FormField } from '../../components/forms/FormField.jsx';
import { computeEnergySummary, buildTimeSeries } from '../../utils/dataAnalytics.js';
import { downloadCsv } from '../../utils/exportUtils.js';
import { printReportsDocument, captureChartSvg } from '../../utils/printReport.js';
import {
  convertEnergy,
  formatEnergyValue,
  formatNumber,
  formatDateTime,
  formatDateOnly,
} from '../../utils/formatters.js';

export function ReportsPage() {
  useDocumentTitle('Reports');
  const {
    datasets,
    forecastResult,
    anomalyResult,
    productionEvaluations,
    preferences,
    pushToast,
  } = useAppContext();
  const unit = preferences.workspace.energyUnit;
  const dateFormat = preferences.workspace.dateFormat;
  const timeFormat = preferences.workspace.timeFormat;

  const [categoryFilter, setCategoryFilter] = useState('all');
  const [dateFrom, setDateFrom] = useState('');
  const [previewReport, setPreviewReport] = useState(null);
  const [printing, setPrinting] = useState(false);
  const previewBodyRef = useRef(null);

  const dateFilteredReports = useMemo(() => {
    const items = [];

    let hasDatasetDisruptionReport = false;
    datasets.forEach((ds) => {
      const summary = computeEnergySummary(ds.records);
      items.push({
        id: `rep-energy-${ds.id}`,
        title: `Energy Consumption Report — ${ds.name}`,
        category: 'energy',
        categoryLabel: 'Energy Consumption Report',
        generatedAt: ds.uploadedAt,
        source: ds.name,
        summary,
        dataset: ds,
      });

      if (summary && (summary.validCostCount > 0 || summary.pairedCount > 0)) {
        items.push({
          id: `rep-cost-${ds.id}`,
          title: `Energy Cost & Efficiency Report — ${ds.name}`,
          category: 'cost_efficiency',
          categoryLabel: 'Energy Cost and Efficiency Report',
          generatedAt: ds.uploadedAt,
          source: ds.name,
          summary,
          dataset: ds,
        });
      }
      if (
        summary &&
        (summary.hasDisruptionData || summary.hasBackupData || summary.hasProductionLossData)
      ) {
        hasDatasetDisruptionReport = true;
        items.push({
          id: `rep-disrupt-${ds.id}`,
          title: `Disruption & Business Impact Report — ${ds.name}`,
          category: 'disruption_impact',
          categoryLabel: 'Disruption & Business Impact Report',
          generatedAt: ds.uploadedAt,
          source: ds.name,
          summary,
          dataset: ds,
          plans: productionEvaluations,
        });
      }
    });

    if (forecastResult) {
      items.push({
        id: `rep-forecast-${forecastResult.generatedAt}`,
        title: `Energy Forecast Report — ${forecastResult.datasetName}`,
        category: 'forecast',
        categoryLabel: 'Energy Forecast Report',
        generatedAt: forecastResult.generatedAt,
        source: `${forecastResult.datasetName} (${forecastResult.modelName})`,
        forecast: forecastResult,
      });
    }

    if (anomalyResult) {
      items.push({
        id: `rep-anomaly-${anomalyResult.analyzedAt}`,
        title: `Anomaly Detection Report — ${anomalyResult.datasetName}`,
        category: 'anomaly',
        categoryLabel: 'Anomaly Detection Report',
        generatedAt: anomalyResult.analyzedAt,
        source: `${anomalyResult.datasetName} (${anomalyResult.method})`,
        anomaly: anomalyResult,
      });
    }

    productionEvaluations.forEach((plan) => {
      items.push({
        id: `rep-prod-${plan.id}`,
        title: `Production Scheduling Report — ${plan.orderName}`,
        category: 'production',
        categoryLabel: 'Production Scheduling Report',
        generatedAt: plan.evaluatedAt,
        source: plan.orderName,
        plan,
      });
    });

    if (!hasDatasetDisruptionReport && productionEvaluations.length > 0) {
      items.push({
        id: `rep-disrupt-plans-${productionEvaluations[0].id}`,
        title: `Disruption & Business Impact Report — Scheduling Summary`,
        category: 'disruption_impact',
        categoryLabel: 'Disruption & Business Impact Report',
        generatedAt: productionEvaluations[0].evaluatedAt,
        source: `${productionEvaluations.length} evaluated order(s)`,
        summary: null,
        dataset: null,
        plans: productionEvaluations,
      });
    }

    return items.filter((r) => !dateFrom || r.generatedAt.slice(0, 10) >= dateFrom);
  }, [datasets, forecastResult, anomalyResult, productionEvaluations, dateFrom]);

  const reports = useMemo(() => {
    if (categoryFilter === 'all') return dateFilteredReports;
    return dateFilteredReports.filter((r) => r.category === categoryFilter);
  }, [dateFilteredReports, categoryFilter]);

  const previewChartSeries = useMemo(() => {
    if (!previewReport?.dataset) return [];
    return buildTimeSeries(previewReport.dataset.records, 'daily')
      .slice(0, 30)
      .map((d) => ({
        label: d.label,
        energy: convertEnergy(d.energyKwh, unit),
        cost: d.energyCost,
      }));
  }, [previewReport, unit]);

  const handleExportCsv = (report) => {
    if ((report.category === 'energy' || report.category === 'cost_efficiency') && report.summary) {
      const headers = ['metric', 'value', 'unit', 'dataset'];
      const rows = [
        { metric: 'Records Analyzed', value: report.summary.recordCount, unit: 'rows', dataset: report.source },
        { metric: 'Total Energy Consumption', value: formatEnergyValue(report.summary.totalEnergyKwh, unit), unit, dataset: report.source },
        { metric: 'Average Daily Consumption', value: formatEnergyValue(report.summary.avgDailyEnergyKwh, unit), unit, dataset: report.source },
        { metric: 'Peak Interval Energy', value: formatEnergyValue(report.summary.peakDemandKwh, unit), unit, dataset: report.source },
        {
          metric: 'Peak Electrical Demand',
          value: report.summary.peakDemandKw !== null && report.summary.peakDemandKw !== undefined ? formatNumber(report.summary.peakDemandKw, 2) : 'Unavailable',
          unit: 'kW',
          dataset: report.source,
        },
        { metric: 'Energy per Unit', value: report.summary.energyPerUnitKwh !== null ? formatEnergyValue(report.summary.energyPerUnitKwh, unit) : 'Unavailable', unit: `${unit}/unit`, dataset: report.source },
        { metric: 'Total Energy Cost', value: report.summary.totalCost !== null ? `$${formatNumber(report.summary.totalCost, 2)}` : 'Unavailable', unit: 'USD', dataset: report.source },
      ];
      const exported = downloadCsv(headers, rows, `powerwise_report_${report.dataset.name}`);
      if (exported) {
        pushToast('Report exported to CSV.', 'success');
      } else {
        pushToast('Unable to export CSV file in this browser.', 'warning');
      }
    } else if ((report.category === 'energy' || report.category === 'cost_efficiency') && !report.summary) {
      pushToast('No valid records available to export.', 'warning');
    } else if (report.category === 'forecast' && report.forecast) {
      const headers = ['period', `forecast_${unit.toLowerCase()}`, `lower_bound_${unit.toLowerCase()}`, `upper_bound_${unit.toLowerCase()}`];
      const rows = report.forecast.forecastSeries.map((pt) => ({
        period: pt.label,
        [`forecast_${unit.toLowerCase()}`]: convertEnergy(pt.forecastKwh, unit)?.toFixed(4),
        [`lower_bound_${unit.toLowerCase()}`]: report.forecast.hasConfidenceInterval ? convertEnergy(pt.lowerBoundKwh, unit)?.toFixed(4) : '',
        [`upper_bound_${unit.toLowerCase()}`]: report.forecast.hasConfidenceInterval ? convertEnergy(pt.upperBoundKwh, unit)?.toFixed(4) : '',
      }));
      const exported = downloadCsv(headers, rows, `powerwise_forecast_report_${report.forecast.datasetName}`);
      if (exported) {
        pushToast('Forecast report exported to CSV.', 'success');
      } else {
        pushToast('Unable to export CSV file in this browser.', 'warning');
      }
    } else if (report.category === 'anomaly' && report.anomaly) {
      const headers = ['timestamp', 'equipment', `observed_${unit.toLowerCase()}`, `baseline_${unit.toLowerCase()}`, 'anomaly_score', 'severity'];
      const rows = report.anomaly.anomalies.map((a) => ({
        timestamp: a.timestamp || a.rawTimestamp || `Row ${a.rowIndex}`,
        equipment: a.equipment,
        [`observed_${unit.toLowerCase()}`]: convertEnergy(a.observedKwh, unit)?.toFixed(3),
        [`baseline_${unit.toLowerCase()}`]: convertEnergy(a.expectedKwh, unit)?.toFixed(3),
        anomaly_score: a.score,
        severity: a.severity,
      }));
      const exported = downloadCsv(headers, rows, `powerwise_anomaly_report_${report.anomaly.datasetName}`);
      if (exported) {
        pushToast('Anomaly report exported to CSV.', 'success');
      } else {
        pushToast('Unable to export CSV file in this browser.', 'warning');
      }
    } else if (report.category === 'production' && report.plan) {
      const headers = ['strategy', 'feasible', 'est_energy_kwh', 'est_cost_usd', 'peak_kw', 'utilization_pct', 'deadline_compliant'];
      const rows = report.plan.alternatives.map((a) => ({
        strategy: a.name,
        feasible: a.feasible ? 'Yes' : 'No',
        est_energy_kwh: a.totalEnergyKwh ?? '',
        est_cost_usd: a.totalCost ?? '',
        peak_kw: a.peakDemandKw ?? '',
        utilization_pct: a.utilizationPercent.toFixed(1),
        deadline_compliant: a.deadlineCompliant ? 'Yes' : 'No',
      }));
      const exported = downloadCsv(headers, rows, `powerwise_scheduling_report_${report.plan.orderName}`);
      if (exported) {
        pushToast('Scheduling report exported to CSV.', 'success');
      } else {
        pushToast('Unable to export CSV file in this browser.', 'warning');
      }
    } else if (report.category === 'disruption_impact') {
      const headers = ['metric', 'value', 'unit', 'source'];
      const latestPlan = report.plans?.[0] || null;
      const rows = [
        { metric: 'Disruption Events', value: report.summary?.disruptionEventCount ?? 'Unavailable', unit: 'events', source: report.source },
        { metric: 'Disruption Duration', value: report.summary?.totalDisruptionMinutes ?? 'Unavailable', unit: 'min', source: report.source },
        { metric: 'Backup Energy Used', value: report.summary?.totalBackupEnergyKwh !== null && report.summary?.totalBackupEnergyKwh !== undefined ? formatEnergyValue(report.summary.totalBackupEnergyKwh, unit) : 'Unavailable', unit, source: report.source },
        { metric: 'Backup Energy Cost', value: report.summary?.totalBackupEnergyCost !== null && report.summary?.totalBackupEnergyCost !== undefined ? `$${formatNumber(report.summary.totalBackupEnergyCost, 2)}` : 'Unavailable', unit: 'USD', source: report.source },
        { metric: 'Production Downtime', value: report.summary?.totalDowntimeMinutes ?? 'Unavailable', unit: 'min', source: report.source },
        { metric: 'Lost Production Units', value: report.summary?.totalLostUnits ?? 'Unavailable', unit: 'units', source: report.source },
        { metric: 'Latest Schedule Cost Delta (Est.)', value: latestPlan?.businessImpact?.costDelta ?? 'Unavailable', unit: 'USD', source: latestPlan?.orderName || 'No schedule evaluated' },
        { metric: 'Latest Peak Demand Delta (Est.)', value: latestPlan?.businessImpact?.peakDemandDeltaKw ?? 'Unavailable', unit: 'kW', source: latestPlan?.orderName || 'No schedule evaluated' },
      ];
      const exported = downloadCsv(headers, rows, `powerwise_disruption_business_impact_${report.dataset?.name || 'summary'}`);
      if (exported) {
        pushToast('Disruption & Business Impact report exported to CSV.', 'success');
      } else {
        pushToast('Unable to export CSV file in this browser.', 'warning');
      }
    } else {
      pushToast('No exportable data available for this report.', 'warning');
    }
  };

  const handlePrint = async (targetReport = null) => {
    const targets = targetReport ? [targetReport] : reports;
    if (targets.length === 0) {
      pushToast('No generated reports are available to print.', 'warning');
      return;
    }

    setPrinting(true);
    try {
      const chartSvg = targetReport ? captureChartSvg(previewBodyRef.current) : null;
      const result = await printReportsDocument(targets, {
        unit,
        dateFormat,
        timeFormat,
        chartSvg,
        documentTitle: targetReport ? targetReport.title : `PowerWise Reports (${targets.length})`,
      });
      if (!result.ok && result.message) {
        pushToast(result.message, 'warning');
      }
    } catch {
      pushToast('Unable to open the browser print dialog. Use Ctrl+P / Cmd+P in a standalone browser tab.', 'warning');
    } finally {
      setPrinting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className={`space-y-6 ${previewReport ? 'no-print' : ''}`}>
        <PageHeader
          title="Reports and Insights"
          description="Review structured operational summaries and export verified metrics as CSV or PDF."
          meta={
            <span className="font-mono tabular-nums">{reports.length} report(s) available</span>
          }
          actions={
            <button
              type="button"
              onClick={() => handlePrint()}
              disabled={reports.length === 0 || printing}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer no-print"
            >
              <Printer className="w-3.5 h-3.5" aria-hidden="true" />
              {printing ? 'Preparing Print…' : 'Print / Save as PDF'}
            </button>
          }
        />

      {/* Category & Date Filters */}
      <div className="bg-pw-surface border border-pw-border rounded-lg p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 no-print">
        <SelectField
          id="rep-category"
          label="Report Category"
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value)}
          options={[
            { value: 'all', label: 'All report categories' },
            { value: 'energy', label: 'Energy Consumption Report' },
            { value: 'forecast', label: 'Energy Forecast Report' },
            { value: 'anomaly', label: 'Anomaly Detection Report' },
            { value: 'production', label: 'Production Scheduling Report' },
            { value: 'cost_efficiency', label: 'Energy Cost and Efficiency Report' },
            { value: 'disruption_impact', label: 'Disruption & Business Impact Report' },
          ]}
        />
        <FormField
          id="rep-date-from"
          label="Created On or After"
          type="date"
          value={dateFrom}
          onChange={(e) => setDateFrom(e.target.value)}
        />
        {(categoryFilter !== 'all' || dateFrom !== '') && (
          <div className="flex items-end">
            <button
              type="button"
              onClick={() => {
                setCategoryFilter('all');
                setDateFrom('');
              }}
              className="px-3.5 py-2 text-xs font-medium text-pw-ink bg-pw-subtle border border-pw-border rounded-md hover:bg-[#E6EAE6] cursor-pointer"
            >
              Reset Filters
            </button>
          </div>
        )}
      </div>

      {/* Report Categories Overview */}
      <section className="space-y-3 no-print">
        <h2 className="text-sm font-display font-semibold text-pw-ink">
          Report Categories
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6 gap-3">
          {[
            {
              key: 'energy',
              label: 'Energy Consumption',
              desc: 'Total usage, interval peaks, and dataset quality summary.',
              count: dateFilteredReports.filter((r) => r.category === 'energy').length,
            },
            {
              key: 'forecast',
              label: 'Energy Forecast',
              desc: 'Projected consumption, holdout metrics, and prediction bands.',
              count: dateFilteredReports.filter((r) => r.category === 'forecast').length,
            },
            {
              key: 'anomaly',
              label: 'Anomaly Detection',
              desc: 'Flagged consumption deviations and severity counts.',
              count: dateFilteredReports.filter((r) => r.category === 'anomaly').length,
            },
            {
              key: 'production',
              label: 'Production Scheduling',
              desc: 'Recommended schedules, constraints, and strategy comparison.',
              count: dateFilteredReports.filter((r) => r.category === 'production').length,
            },
            {
              key: 'cost_efficiency',
              label: 'Energy Cost & Efficiency',
              desc: 'Electricity cost totals and energy intensity per unit.',
              count: dateFilteredReports.filter((r) => r.category === 'cost_efficiency').length,
            },
            {
              key: 'disruption_impact',
              label: 'Disruption & Business Impact',
              desc: 'Supply disruptions, backup costs, lost output, and estimated deltas.',
              count: dateFilteredReports.filter((r) => r.category === 'disruption_impact').length,
            },
          ].map((cat) => {
            const active = categoryFilter === cat.key;
            return (
              <button
                key={cat.key}
                type="button"
                onClick={() => setCategoryFilter(active ? 'all' : cat.key)}
                className={`text-left p-3.5 rounded-lg border transition-colors cursor-pointer ${
                  active
                    ? 'bg-pw-accent-soft border-pw-accent/60'
                    : 'bg-pw-surface border-pw-border hover:border-pw-border-strong'
                }`}
              >
                <p className="text-xs font-display font-semibold text-pw-ink">{cat.label}</p>
                <p className="mt-1 text-[11px] text-pw-ink-muted leading-snug">{cat.desc}</p>
                <p className={`mt-2 text-xs font-mono tabular-nums ${cat.count > 0 ? 'text-pw-accent font-medium' : 'text-pw-ink-muted'}`}>
                  {cat.count > 0 ? `${cat.count} available` : 'No results yet'}
                </p>
              </button>
            );
          })}
        </div>
      </section>

      {/* Report List & Persistent Preview Area */}
      <div className="grid grid-cols-1 xl:grid-cols-5 gap-5 no-print">
        <section className="xl:col-span-3 space-y-3">
          <h2 className="text-sm font-display font-semibold text-pw-ink">
            Generated Reports
          </h2>
          {reports.length === 0 ? (
            <div className="bg-pw-surface border border-pw-border rounded-lg p-6">
              <EmptyState
                icon={FileText}
                title={
                  categoryFilter === 'forecast'
                    ? 'No forecast generated yet.'
                    : categoryFilter === 'anomaly'
                      ? 'No anomalies analyzed yet.'
                      : 'No reports generated yet'
                }
                description={
                  categoryFilter === 'forecast'
                    ? 'Run a demand forecast to generate an Energy Forecast Report.'
                    : categoryFilter === 'anomaly'
                      ? 'Complete an anomaly detection run to generate an Anomaly Detection Report.'
                      : 'Upload a CSV dataset in Data Management or evaluate a production order to produce exportable reports.'
                }
                actionLabel="Upload Dataset"
                actionTo="/data-management"
                compact
              />
            </div>
          ) : (
            <div className="divide-y divide-pw-border bg-pw-surface border border-pw-border rounded-lg">
              {reports.map((report) => (
                <div
                  key={report.id}
                  className="p-4 sm:p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4 print-break-inside-avoid"
                >
                  <div className="min-w-0">
                    <p className="text-xs text-pw-ink-muted">
                      {report.categoryLabel}
                      <span className="mx-2" aria-hidden="true">·</span>
                      <span className="font-mono">
                        {formatDateTime(report.generatedAt, dateFormat, timeFormat)}
                      </span>
                    </p>
                    <h3 className="mt-1 text-sm font-display font-semibold text-pw-ink truncate">
                      {report.title}
                    </h3>
                    <p className="mt-0.5 text-xs text-pw-ink-secondary">
                      Source: {report.source}
                    </p>
                  </div>

                  <div className="flex items-center gap-2 shrink-0 no-print">
                    <button
                      type="button"
                      onClick={() => setPreviewReport(report)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle cursor-pointer"
                    >
                      <Eye className="w-3.5 h-3.5" aria-hidden="true" />
                      Preview
                    </button>
                    <button
                      type="button"
                      onClick={() => handleExportCsv(report)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle cursor-pointer"
                    >
                      <Download className="w-3.5 h-3.5" aria-hidden="true" />
                      CSV
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="xl:col-span-2 space-y-3">
          <h2 className="text-sm font-display font-semibold text-pw-ink">
            Report Preview Area
          </h2>
          {(() => {
            const spotlight = reports[0] || null;
            let periodLabel = '—';
            let primary = { label: 'Primary Metric', value: '—' };
            let secondary = { label: 'Secondary Metric', value: '—' };
            let coverage = '—';

            if (spotlight?.category === 'energy' && spotlight.summary) {
              periodLabel = spotlight.dataset?.validation?.coverageStart
                ? `${formatDateOnly(spotlight.dataset.validation.coverageStart, dateFormat)} – ${formatDateOnly(spotlight.dataset.validation.coverageEnd, dateFormat)}`
                : 'Undated records';
              primary = { label: 'Total Energy', value: `${formatEnergyValue(spotlight.summary.totalEnergyKwh, unit)} ${unit}` };
              secondary =
                spotlight.summary.peakDemandKw !== null && spotlight.summary.peakDemandKw !== undefined
                  ? { label: 'Peak Demand', value: `${formatNumber(spotlight.summary.peakDemandKw, 2)} kW` }
                  : { label: 'Peak Interval Energy', value: `${formatEnergyValue(spotlight.summary.peakDemandKwh, unit)} ${unit}` };
              coverage = `${spotlight.dataset.validation.completenessPercent.toFixed(1)}%`;
            } else if (spotlight?.category === 'cost_efficiency' && spotlight.summary) {
              periodLabel = spotlight.dataset?.validation?.coverageStart
                ? `${formatDateOnly(spotlight.dataset.validation.coverageStart, dateFormat)} – ${formatDateOnly(spotlight.dataset.validation.coverageEnd, dateFormat)}`
                : 'Undated records';
              primary = {
                label: 'Total Energy Cost',
                value: spotlight.summary.totalCost !== null ? `$${formatNumber(spotlight.summary.totalCost, 2)}` : 'Unavailable',
              };
              secondary = {
                label: 'Energy Intensity',
                value:
                  spotlight.summary.energyPerUnitKwh !== null
                    ? `${formatEnergyValue(spotlight.summary.energyPerUnitKwh, unit)} ${unit}/unit`
                    : 'Unavailable',
              };
              coverage = `${spotlight.dataset.validation.completenessPercent.toFixed(1)}%`;
            } else if (spotlight?.category === 'forecast' && spotlight.forecast) {
              periodLabel = spotlight.forecast.forecastPeriod;
              primary = { label: 'Forecast Total', value: `${formatEnergyValue(spotlight.forecast.totalForecastKwh, unit)} ${unit}` };
              secondary = { label: 'Holdout MAE', value: `${formatEnergyValue(spotlight.forecast.metrics.mae, unit)} ${unit}` };
              coverage = `${spotlight.forecast.historicalCount} intervals`;
            } else if (spotlight?.category === 'anomaly' && spotlight.anomaly) {
              periodLabel = spotlight.anomaly.method;
              primary = { label: 'Flagged Events', value: spotlight.anomaly.detectedCount.toLocaleString() };
              secondary = { label: 'Anomaly Rate', value: `${spotlight.anomaly.anomalyRatePct.toFixed(1)}%` };
              coverage = `${spotlight.anomaly.recordsAnalyzed.toLocaleString()} records`;
            } else if (spotlight?.category === 'production' && spotlight.plan) {
              periodLabel = spotlight.plan.orderStatus;
              primary = {
                label: 'Est. Energy',
                value:
                  spotlight.plan.recommended.totalEnergyKwh !== null
                    ? `${formatEnergyValue(spotlight.plan.recommended.totalEnergyKwh, unit)} ${unit}`
                    : '—',
              };
              secondary = {
                label: 'Peak Demand',
                value:
                  spotlight.plan.recommended.peakDemandKw !== null
                    ? `${formatNumber(spotlight.plan.recommended.peakDemandKw, 2)} kW`
                    : '—',
              };
              coverage = `${spotlight.plan.recommended.utilizationPercent.toFixed(1)}% util.`;
            } else if (spotlight?.category === 'disruption_impact') {
              periodLabel = spotlight.dataset?.validation?.coverageStart
                ? `${formatDateOnly(spotlight.dataset.validation.coverageStart, dateFormat)} – ${formatDateOnly(spotlight.dataset.validation.coverageEnd, dateFormat)}`
                : 'Session summary';
              primary = {
                label: 'Disruption Events',
                value:
                  spotlight.summary?.disruptionEventCount !== null && spotlight.summary?.disruptionEventCount !== undefined
                    ? spotlight.summary.disruptionEventCount.toLocaleString()
                    : '—',
              };
              secondary = {
                label: 'Lost Units',
                value:
                  spotlight.summary?.totalLostUnits !== null && spotlight.summary?.totalLostUnits !== undefined
                    ? formatNumber(spotlight.summary.totalLostUnits, 0)
                    : '—',
              };
              coverage = `${spotlight.plans?.length || 0} order(s)`;
            }

            return (
              <div className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-4 text-xs">
                <div className="space-y-1 pb-3 border-b border-pw-border">
                  <p className="text-[11px] font-medium text-pw-ink-muted">
                    {spotlight ? 'Latest Matching Report' : 'Selected Category'}
                  </p>
                  <p className="text-sm font-display font-semibold text-pw-ink truncate">
                    {spotlight
                      ? spotlight.title
                      : categoryFilter === 'energy'
                        ? 'Energy Consumption Report'
                        : categoryFilter === 'forecast'
                          ? 'Energy Forecast Report'
                          : categoryFilter === 'anomaly'
                            ? 'Anomaly Detection Report'
                            : categoryFilter === 'production'
                              ? 'Production Scheduling Report'
                              : categoryFilter === 'cost_efficiency'
                                ? 'Energy Cost and Efficiency Report'
                                : categoryFilter === 'disruption_impact'
                                  ? 'Disruption & Business Impact Report'
                                  : 'Select a report to preview'}
                  </p>
                  <p className="text-pw-ink-muted">
                    Reporting Period: {periodLabel} · Source: {spotlight ? spotlight.source : 'None'}
                  </p>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  {[
                    primary,
                    secondary,
                    { label: 'Data Coverage', value: coverage },
                    {
                      label: 'Export Status',
                      value: !spotlight
                        ? 'Pending data'
                        : spotlight.dataset?.recordCount === 0
                          ? 'No data rows'
                          : 'Ready',
                    },
                  ].map((cell) => (
                    <div key={cell.label} className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md min-w-0">
                      <p className="text-[11px] text-pw-ink-muted truncate">{cell.label}</p>
                      <p className="mt-1 font-mono font-semibold text-sm text-pw-ink truncate">{cell.value}</p>
                    </div>
                  ))}
                </div>

                {spotlight ? (
                  <div className="flex flex-wrap items-center gap-2 pt-1 no-print">
                    <button
                      type="button"
                      onClick={() => setPreviewReport(spotlight)}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover cursor-pointer"
                    >
                      <Eye className="w-3.5 h-3.5" aria-hidden="true" />
                      Open Full Preview
                    </button>
                    <button
                      type="button"
                      onClick={() => handleExportCsv(spotlight)}
                      className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle cursor-pointer"
                    >
                      <Download className="w-3.5 h-3.5" aria-hidden="true" />
                      Export CSV
                    </button>
                  </div>
                ) : (
                  <div className="p-4 border border-dashed border-pw-border-strong rounded-md text-center text-pw-ink-muted leading-relaxed">
                    No generated results are available to display. Upload a dataset or run forecasting, anomaly detection, or scheduling to populate this report preview.
                  </div>
                )}
              </div>
            );
          })()}
        </section>
      </div>

        {/* Direct browser print fallback (Ctrl+P / Cmd+P) when modal is closed */}
        {reports.length > 0 && (
          <div className="print-only space-y-6">
            {reports.map((report, index) => (
              <article
                key={report.id}
                className={`space-y-3 text-xs ${index > 0 ? 'print-page-break' : ''}`}
              >
                <div className="border-b-2 border-pw-accent pb-2.5">
                  <p className="text-[10px] font-semibold uppercase tracking-wide text-pw-accent">
                    PowerWise · {report.categoryLabel}
                  </p>
                  <h2 className="mt-1 text-base font-display font-bold text-pw-ink">
                    {report.title}
                  </h2>
                  <p className="mt-1 text-[11px] text-pw-ink-secondary">
                    Source: {report.source} · Generated: {formatDateTime(report.generatedAt, dateFormat, timeFormat)}
                  </p>
                </div>

                {(report.category === 'energy' || report.category === 'cost_efficiency') && report.summary && (
                  <div className="space-y-3">
                    <p className="text-pw-ink-secondary leading-relaxed">
                      Dataset {report.dataset?.name || report.source} contains {report.summary.recordCount.toLocaleString()} analyzed record(s)
                      with {report.dataset?.validation ? `${report.dataset.validation.completenessPercent.toFixed(1)}%` : '—'} cell completeness.
                    </p>
                    <table className="w-full text-left border-collapse border border-pw-border">
                      <thead>
                        <tr className="bg-pw-subtle">
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold">Metric</th>
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold text-right">Value</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Total Energy Consumption</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{formatEnergyValue(report.summary.totalEnergyKwh, unit)} {unit}</td></tr>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Average Daily Consumption</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{formatEnergyValue(report.summary.avgDailyEnergyKwh, unit)} {unit}</td></tr>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Peak Interval Energy</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{formatEnergyValue(report.summary.peakDemandKwh, unit)} {unit}</td></tr>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Peak Electrical Demand</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{report.summary.peakDemandKw !== null && report.summary.peakDemandKw !== undefined ? `${formatNumber(report.summary.peakDemandKw, 2)} kW` : 'Unavailable'}</td></tr>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Energy Intensity</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{report.summary.energyPerUnitKwh !== null ? `${formatEnergyValue(report.summary.energyPerUnitKwh, unit)} ${unit}/unit` : 'Unavailable'}</td></tr>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Total Energy Cost</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{report.summary.totalCost !== null ? `$${formatNumber(report.summary.totalCost, 2)}` : 'Unavailable'}</td></tr>
                      </tbody>
                    </table>
                  </div>
                )}

                {report.category === 'forecast' && report.forecast && (
                  <div className="space-y-3">
                    <p className="text-pw-ink-secondary">
                      Model: {report.forecast.modelName} ({report.forecast.paramsDescription}) · {report.forecast.historicalCount} historical {report.forecast.interval} interval(s) · Total Forecast: {formatEnergyValue(report.forecast.totalForecastKwh, unit)} {unit}.
                    </p>
                    <table className="w-full text-left border-collapse border border-pw-border">
                      <thead>
                        <tr className="bg-pw-subtle">
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold">Period</th>
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold text-right">Forecast ({unit})</th>
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold text-right">Lower ({unit})</th>
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold text-right">Upper ({unit})</th>
                        </tr>
                      </thead>
                      <tbody>
                        {report.forecast.forecastSeries.slice(0, 90).map((pt) => (
                          <tr key={pt.label}>
                            <td className="px-2.5 py-1 border border-pw-border">{pt.label}</td>
                            <td className="px-2.5 py-1 border border-pw-border text-right font-mono">{formatEnergyValue(pt.forecastKwh, unit)}</td>
                            <td className="px-2.5 py-1 border border-pw-border text-right font-mono">{report.forecast.hasConfidenceInterval && pt.lowerBoundKwh !== null ? formatEnergyValue(pt.lowerBoundKwh, unit) : '—'}</td>
                            <td className="px-2.5 py-1 border border-pw-border text-right font-mono">{report.forecast.hasConfidenceInterval && pt.upperBoundKwh !== null ? formatEnergyValue(pt.upperBoundKwh, unit) : '—'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {report.category === 'anomaly' && report.anomaly && (
                  <div className="space-y-3">
                    <p className="text-pw-ink-secondary">
                      Method: {report.anomaly.method} (|z| ≥ {report.anomaly.threshold}) · Analyzed {report.anomaly.recordsAnalyzed.toLocaleString()} records · Flagged {report.anomaly.detectedCount} event(s) ({report.anomaly.anomalyRatePct.toFixed(1)}%).
                    </p>
                    {report.anomaly.anomalies.length > 0 && (
                      <table className="w-full text-left border-collapse border border-pw-border">
                        <thead>
                          <tr className="bg-pw-subtle">
                            <th className="px-2.5 py-1.5 border border-pw-border font-semibold">Timestamp / Row</th>
                            <th className="px-2.5 py-1.5 border border-pw-border font-semibold">Equipment</th>
                            <th className="px-2.5 py-1.5 border border-pw-border font-semibold text-right">Observed ({unit})</th>
                            <th className="px-2.5 py-1.5 border border-pw-border font-semibold text-right">Score</th>
                            <th className="px-2.5 py-1.5 border border-pw-border font-semibold">Severity</th>
                          </tr>
                        </thead>
                        <tbody>
                          {report.anomaly.anomalies.slice(0, 100).map((a) => (
                            <tr key={a.id}>
                              <td className="px-2.5 py-1 border border-pw-border">{a.timestamp || a.rawTimestamp || `Row ${a.rowIndex}`}</td>
                              <td className="px-2.5 py-1 border border-pw-border">{a.equipment}</td>
                              <td className="px-2.5 py-1 border border-pw-border text-right font-mono">{formatEnergyValue(a.observedKwh, unit)}</td>
                              <td className="px-2.5 py-1 border border-pw-border text-right font-mono">{formatNumber(a.score, 2)}</td>
                              <td className="px-2.5 py-1 border border-pw-border">{a.severity}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </div>
                )}

                {report.category === 'production' && report.plan && (
                  <div className="space-y-3">
                    <p className="text-pw-ink-secondary">
                      Order {report.plan.orderName} ({report.plan.equipment}) — Recommended: {report.plan.recommended.name}. {report.plan.selectionReason}
                    </p>
                    <table className="w-full text-left border-collapse border border-pw-border">
                      <thead>
                        <tr className="bg-pw-subtle">
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold">Strategy</th>
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold text-right">Energy ({unit})</th>
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold text-right">Cost ($)</th>
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold text-right">Peak (kW)</th>
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold">Deadline</th>
                        </tr>
                      </thead>
                      <tbody>
                        {report.plan.alternatives.map((a) => (
                          <tr key={a.key}>
                            <td className="px-2.5 py-1 border border-pw-border">{a.name}</td>
                            <td className="px-2.5 py-1 border border-pw-border text-right font-mono">{a.totalEnergyKwh !== null ? formatEnergyValue(a.totalEnergyKwh, unit) : '—'}</td>
                            <td className="px-2.5 py-1 border border-pw-border text-right font-mono">{a.totalCost !== null ? `$${formatNumber(a.totalCost, 2)}` : '—'}</td>
                            <td className="px-2.5 py-1 border border-pw-border text-right font-mono">{a.peakDemandKw !== null ? formatNumber(a.peakDemandKw, 2) : '—'}</td>
                            <td className="px-2.5 py-1 border border-pw-border">{a.deadlineCompliant ? 'Compliant' : 'At Risk'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {report.category === 'disruption_impact' && (
                  <div className="space-y-3">
                    <table className="w-full text-left border-collapse border border-pw-border">
                      <thead>
                        <tr className="bg-pw-subtle">
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold">Metric</th>
                          <th className="px-2.5 py-1.5 border border-pw-border font-semibold text-right">Value</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Disruption Events</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{report.summary?.disruptionEventCount ?? '—'}</td></tr>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Disruption Duration</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{report.summary?.totalDisruptionMinutes !== null && report.summary?.totalDisruptionMinutes !== undefined ? `${formatNumber(report.summary.totalDisruptionMinutes, 0)} min` : '—'}</td></tr>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Backup Energy Used</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{report.summary?.totalBackupEnergyKwh !== null && report.summary?.totalBackupEnergyKwh !== undefined ? `${formatEnergyValue(report.summary.totalBackupEnergyKwh, unit)} ${unit}` : '—'}</td></tr>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Backup Energy Cost</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{report.summary?.totalBackupEnergyCost !== null && report.summary?.totalBackupEnergyCost !== undefined ? `$${formatNumber(report.summary.totalBackupEnergyCost, 2)}` : '—'}</td></tr>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Production Downtime</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{report.summary?.totalDowntimeMinutes !== null && report.summary?.totalDowntimeMinutes !== undefined ? `${formatNumber(report.summary.totalDowntimeMinutes, 0)} min` : '—'}</td></tr>
                        <tr><td className="px-2.5 py-1 border border-pw-border">Lost Production Units</td><td className="px-2.5 py-1 border border-pw-border text-right font-mono">{report.summary?.totalLostUnits !== null && report.summary?.totalLostUnits !== undefined ? formatNumber(report.summary.totalLostUnits, 0) : '—'}</td></tr>
                      </tbody>
                    </table>
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
      </div>

      {/* Structured Report Preview Modal */}
      <Modal
        open={Boolean(previewReport)}
        title={previewReport?.title || 'Report Preview'}
        description={previewReport ? `${previewReport.categoryLabel} · Source: ${previewReport.source}` : ''}
        onClose={() => setPreviewReport(null)}
        maxWidth="max-w-3xl"
        bodyRef={previewBodyRef}
        footer={
          <>
            <button
              type="button"
              onClick={() => previewReport && handleExportCsv(previewReport)}
              className="px-3.5 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle cursor-pointer"
            >
              Download CSV
            </button>
            <button
              type="button"
              onClick={() => handlePrint(previewReport)}
              disabled={!previewReport || printing}
              className="px-3.5 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer"
            >
              {printing ? 'Preparing Print…' : 'Print / Save as PDF'}
            </button>
            <button
              type="button"
              onClick={() => setPreviewReport(null)}
              className="px-4 py-2 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover cursor-pointer"
            >
              Close
            </button>
          </>
        }
      >
        {(previewReport?.category === 'energy' || previewReport?.category === 'cost_efficiency') &&
          previewReport.summary && (
            <div className="space-y-4 text-xs">
              <div>
                <h3 className="text-sm font-display font-semibold text-pw-ink">Executive Summary</h3>
                <p className="mt-1 text-pw-ink-secondary leading-relaxed">
                  Dataset <span className="font-medium text-pw-ink">{previewReport.dataset.name}</span> contains{' '}
                  <span className="font-mono">{previewReport.summary.recordCount.toLocaleString()}</span> records with{' '}
                  <span className="font-mono">{previewReport.dataset.validation.completenessPercent.toFixed(1)}%</span> cell completeness.
                  {previewReport.dataset.validation.coverageStart
                    ? ` Reporting period spans ${formatDateOnly(previewReport.dataset.validation.coverageStart, dateFormat)} to ${formatDateOnly(previewReport.dataset.validation.coverageEnd, dateFormat)}.`
                    : ''}
                </p>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-3">
                <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                  <p className="text-pw-ink-muted">Total Energy</p>
                  <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                    {formatEnergyValue(previewReport.summary.totalEnergyKwh, unit)} {unit}
                  </p>
                </div>
                <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                  <p className="text-pw-ink-muted">Peak Interval Energy</p>
                  <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                    {formatEnergyValue(previewReport.summary.peakDemandKwh, unit)} {unit}
                  </p>
                </div>
                <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                  <p className="text-pw-ink-muted">Peak Electrical Demand</p>
                  <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                    {previewReport.summary.peakDemandKw !== null && previewReport.summary.peakDemandKw !== undefined
                      ? `${formatNumber(previewReport.summary.peakDemandKw, 2)} kW`
                      : 'Unavailable'}
                  </p>
                </div>
                <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                  <p className="text-pw-ink-muted">Energy Intensity</p>
                  <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                    {previewReport.summary.energyPerUnitKwh !== null
                      ? `${formatEnergyValue(previewReport.summary.energyPerUnitKwh, unit)} ${unit}/unit`
                      : 'Unavailable'}
                  </p>
                </div>
                <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                  <p className="text-pw-ink-muted">Total Energy Cost</p>
                  <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                    {previewReport.summary.totalCost !== null
                      ? `$${formatNumber(previewReport.summary.totalCost, 2)}`
                      : 'Unavailable'}
                  </p>
                </div>
              </div>

              {previewChartSeries.length > 0 && (
                <div className="h-[190px] w-full pt-2">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={previewChartSeries}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                      <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={16} />
                      <YAxis tick={{ fontSize: 10, fill: '#606B63' }} width={48} />
                      <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                      <Bar
                        dataKey={previewReport.category === 'cost_efficiency' && previewReport.summary.validCostCount > 0 ? 'cost' : 'energy'}
                        fill="#1B5E42"
                        radius={[2, 2, 0, 0]}
                        isAnimationActive={false}
                      />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}

              <div className="pt-2 border-t border-pw-border space-y-1.5">
                <h3 className="text-xs font-semibold text-pw-ink">Key Observations &amp; Next Steps</h3>
                <ul className="list-disc pl-4 text-pw-ink-secondary space-y-1">
                  <li>Forecast summary and anomaly summary are excluded until corresponding analyses are executed.</li>
                  {previewReport.dataset.validation.issues.length > 0 && (
                    <li>Resolve {previewReport.dataset.validation.issues.length} data quality notice(s) in Data Management before forecasting.</li>
                  )}
                  {previewReport.summary.energyPerUnitKwh !== null && (
                    <li>
                      Observed intensity ranges from {formatEnergyValue(previewReport.summary.bestIntensityKwh, unit)} to {formatEnergyValue(previewReport.summary.worstIntensityKwh, unit)} {unit}/unit.
                    </li>
                  )}
                </ul>
              </div>
            </div>
          )}

        {previewReport?.category === 'forecast' && previewReport.forecast && (
          <div className="space-y-4 text-xs">
            <div>
              <h3 className="text-sm font-display font-semibold text-pw-ink">Executive Summary</h3>
              <p className="mt-1 text-pw-ink-secondary leading-relaxed">
                Generated using <span className="font-medium text-pw-ink">{previewReport.forecast.modelName}</span> ({previewReport.forecast.paramsDescription}) on{' '}
                <span className="font-mono">{previewReport.forecast.historicalCount}</span> historical {previewReport.forecast.interval} interval(s). Forecast covers{' '}
                <span className="font-mono">{previewReport.forecast.forecastPeriod}</span>.
              </p>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                <p className="text-pw-ink-muted">Forecast Total</p>
                <p className="mt-1 font-mono font-semibold text-sm text-pw-ink">{formatEnergyValue(previewReport.forecast.totalForecastKwh, unit)} {unit}</p>
              </div>
              <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                <p className="text-pw-ink-muted">MAE</p>
                <p className="mt-1 font-mono font-semibold text-sm text-pw-ink">{formatEnergyValue(previewReport.forecast.metrics.mae, unit)} {unit}</p>
              </div>
              <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                <p className="text-pw-ink-muted">RMSE</p>
                <p className="mt-1 font-mono font-semibold text-sm text-pw-ink">{formatEnergyValue(previewReport.forecast.metrics.rmse, unit)} {unit}</p>
              </div>
              <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                <p className="text-pw-ink-muted">MAPE</p>
                <p className="mt-1 font-mono font-semibold text-sm text-pw-ink">
                  {previewReport.forecast.metrics.mape !== null ? `${formatNumber(previewReport.forecast.metrics.mape, 2)}%` : 'N/A'}
                </p>
              </div>
            </div>
            <div className="h-[190px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={previewReport.forecast.forecastSeries.map((pt) => ({
                    label: pt.label,
                    forecast: convertEnergy(pt.forecastKwh, unit),
                  }))}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                  <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={16} />
                  <YAxis tick={{ fontSize: 10, fill: '#606B63' }} width={48} />
                  <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                  <Bar dataKey="forecast" name={`Forecast (${unit})`} fill="#1B5E42" radius={[2, 2, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        )}

        {previewReport?.category === 'anomaly' && previewReport.anomaly && (
          <div className="space-y-4 text-xs">
            <div>
              <h3 className="text-sm font-display font-semibold text-pw-ink">Executive Summary</h3>
              <p className="mt-1 text-pw-ink-secondary leading-relaxed">
                Statistical scan using <span className="font-medium text-pw-ink">{previewReport.anomaly.method}</span> (threshold |z| &ge; {previewReport.anomaly.threshold}) reviewed{' '}
                <span className="font-mono">{previewReport.anomaly.recordsAnalyzed.toLocaleString()}</span> records and flagged{' '}
                <span className="font-mono">{previewReport.anomaly.detectedCount}</span> unusual observation(s) ({previewReport.anomaly.anomalyRatePct.toFixed(1)}%).
              </p>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                <p className="text-pw-ink-muted">Records Analyzed</p>
                <p className="mt-1 font-mono font-semibold text-sm text-pw-ink">{previewReport.anomaly.recordsAnalyzed.toLocaleString()}</p>
              </div>
              <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                <p className="text-pw-ink-muted">Flagged Events</p>
                <p className="mt-1 font-mono font-semibold text-sm text-pw-warn">{previewReport.anomaly.detectedCount}</p>
              </div>
              <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                <p className="text-pw-ink-muted">High Severity</p>
                <p className="mt-1 font-mono font-semibold text-sm text-pw-danger">{previewReport.anomaly.highSeverityCount}</p>
              </div>
              <div className="p-3 bg-pw-subtle border border-pw-border rounded">
                <p className="text-pw-ink-muted">Normal Records</p>
                <p className="mt-1 font-mono font-semibold text-sm text-pw-ink">{previewReport.anomaly.normalCount.toLocaleString()}</p>
              </div>
            </div>
            <p className="text-[11px] text-pw-ink-muted">
              Statistical deviations indicate intervals requiring operational verification; they do not confirm equipment failure or theft.
            </p>
          </div>
        )}

        {previewReport?.category === 'production' && previewReport.plan && (
          <div className="space-y-4 text-xs">
            <p className="text-pw-ink-secondary leading-relaxed">
              Order <span className="font-semibold text-pw-ink">{previewReport.plan.orderName}</span> ({previewReport.plan.equipment}) — Recommended schedule:{' '}
              <span className="font-semibold text-pw-accent">{previewReport.plan.recommended.name}</span>. {previewReport.plan.selectionReason}
            </p>
            <div className="overflow-x-auto border border-pw-border rounded">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="bg-pw-subtle border-b border-pw-border font-semibold text-pw-ink-secondary">
                    <th className="px-3 py-2">Strategy</th>
                    <th className="px-3 py-2 text-right">Energy ({unit})</th>
                    <th className="px-3 py-2 text-right">Cost ($)</th>
                    <th className="px-3 py-2 text-right">Peak (kW)</th>
                    <th className="px-3 py-2 text-right">Utilization</th>
                    <th className="px-3 py-2">Deadline</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-pw-border">
                  {previewReport.plan.alternatives.map((a) => (
                    <tr key={a.key}>
                      <td className="px-3 py-2 font-medium text-pw-ink">{a.name}</td>
                      <td className="px-3 py-2 text-right font-mono">{a.totalEnergyKwh !== null ? formatEnergyValue(a.totalEnergyKwh, unit) : '—'}</td>
                      <td className="px-3 py-2 text-right font-mono">{a.totalCost !== null ? `$${formatNumber(a.totalCost, 2)}` : '—'}</td>
                      <td className="px-3 py-2 text-right font-mono">{a.peakDemandKw !== null ? formatNumber(a.peakDemandKw, 2) : '—'}</td>
                      <td className="px-3 py-2 text-right font-mono">{a.utilizationPercent.toFixed(1)}%</td>
                      <td className="px-3 py-2">{a.deadlineCompliant ? 'Compliant' : 'At Risk'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
        {previewReport?.category === 'disruption_impact' && (
          <div className="space-y-4 text-xs">
            <div>
              <h3 className="text-sm font-display font-semibold text-pw-ink">Disruption &amp; Business Impact Summary</h3>
              <p className="mt-1 text-pw-ink-secondary leading-relaxed">
                Compiled strictly from mapped operational columns and session scheduling evaluations. Estimated schedule deltas are not actual realized savings.
              </p>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
              {[
                { label: 'Disruption Events', value: previewReport.summary?.disruptionEventCount ?? '—' },
                { label: 'Disruption Duration', value: previewReport.summary?.totalDisruptionMinutes !== null && previewReport.summary?.totalDisruptionMinutes !== undefined ? `${formatNumber(previewReport.summary.totalDisruptionMinutes, 0)} min` : '—' },
                { label: 'Backup Energy Used', value: previewReport.summary?.totalBackupEnergyKwh !== null && previewReport.summary?.totalBackupEnergyKwh !== undefined ? `${formatEnergyValue(previewReport.summary.totalBackupEnergyKwh, unit)} ${unit}` : '—' },
                { label: 'Backup Energy Cost', value: previewReport.summary?.totalBackupEnergyCost !== null && previewReport.summary?.totalBackupEnergyCost !== undefined ? `$${formatNumber(previewReport.summary.totalBackupEnergyCost, 2)}` : '—' },
                { label: 'Production Downtime', value: previewReport.summary?.totalDowntimeMinutes !== null && previewReport.summary?.totalDowntimeMinutes !== undefined ? `${formatNumber(previewReport.summary.totalDowntimeMinutes, 0)} min` : '—' },
                { label: 'Lost Production Units', value: previewReport.summary?.totalLostUnits !== null && previewReport.summary?.totalLostUnits !== undefined ? formatNumber(previewReport.summary.totalLostUnits, 0) : '—' },
              ].map((cell) => (
                <div key={cell.label} className="p-3 bg-pw-subtle border border-pw-border rounded">
                  <p className="text-pw-ink-muted">{cell.label}</p>
                  <p className="mt-1 font-mono font-semibold text-sm text-pw-ink">{cell.value}</p>
                </div>
              ))}
            </div>
            {previewReport.plans?.length > 0 && (
              <div className="space-y-2 pt-2 border-t border-pw-border">
                <h4 className="font-semibold text-pw-ink">Estimated Schedule Impact vs. Earliest Baseline</h4>
                <div className="overflow-x-auto border border-pw-border rounded">
                  <table className="w-full text-left border-collapse">
                    <thead>
                      <tr className="bg-pw-subtle border-b border-pw-border font-semibold text-pw-ink-secondary">
                        <th className="px-3 py-2">Order</th>
                        <th className="px-3 py-2">Recommended</th>
                        <th className="px-3 py-2 text-right">Est. Cost Delta</th>
                        <th className="px-3 py-2 text-right">Peak Delta (kW)</th>
                        <th className="px-3 py-2">Deadline</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-pw-border">
                      {previewReport.plans.map((p) => (
                        <tr key={p.id}>
                          <td className="px-3 py-2 font-medium text-pw-ink">{p.orderName}</td>
                          <td className="px-3 py-2">{p.recommended.name}</td>
                          <td className="px-3 py-2 text-right font-mono">
                            {p.businessImpact?.costDelta !== null && p.businessImpact?.costDelta !== undefined
                              ? `${p.businessImpact.costDelta < 0 ? '-' : p.businessImpact.costDelta > 0 ? '+' : ''}$${formatNumber(Math.abs(p.businessImpact.costDelta), 2)}`
                              : '—'}
                          </td>
                          <td className="px-3 py-2 text-right font-mono">
                            {p.businessImpact?.peakDemandDeltaKw !== null && p.businessImpact?.peakDemandDeltaKw !== undefined
                              ? `${p.businessImpact.peakDemandDeltaKw > 0 ? '+' : ''}${formatNumber(p.businessImpact.peakDemandDeltaKw, 2)}`
                              : '—'}
                          </td>
                          <td className="px-3 py-2">{p.recommended.deadlineCompliant ? 'Compliant' : 'At Risk'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}

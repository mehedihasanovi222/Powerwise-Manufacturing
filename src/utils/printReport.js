/**
 * Client-side printable report builder and safe browser print/PDF trigger.
 * Builds a clean, self-contained HTML document (HTML-escaped) containing report titles,
 * summaries, KPI metrics, tables, and optional chart SVG snapshots, excluding all app UI.
 */

import {
  formatEnergyValue,
  formatNumber,
  formatDateTime,
  formatDateOnly,
} from './formatters.js';

const PRINT_FRAME_ID = 'pw-print-frame';

export function escapeHtml(value) {
  if (value === null || value === undefined) return '';
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function sanitizeFilenameTitle(title) {
  const cleaned = String(title || 'PowerWise Report')
    .replace(/[\r\n\t]+/g, ' ')
    .trim();
  return cleaned || 'PowerWise Report';
}

/**
 * Safely clones a rendered Recharts SVG from a container element and serializes it
 * into a static print-safe inline SVG string.
 */
export function captureChartSvg(containerEl) {
  if (!containerEl || typeof containerEl.querySelector !== 'function') return null;
  const svgEl = containerEl.querySelector('.recharts-wrapper svg') || containerEl.querySelector('svg');
  if (!svgEl || typeof XMLSerializer === 'undefined') return null;

  try {
    const rect = typeof svgEl.getBoundingClientRect === 'function'
      ? svgEl.getBoundingClientRect()
      : { width: 0, height: 0 };
    const clone = svgEl.cloneNode(true);

    // Strip any active elements or inline event handlers defensively
    clone.querySelectorAll('script, foreignObject').forEach((node) => node.remove());
    clone.querySelectorAll('*').forEach((el) => {
      Array.from(el.attributes || []).forEach((attr) => {
        if (/^on/i.test(attr.name)) el.removeAttribute(attr.name);
      });
    });

    const width = Math.max(Math.round(rect.width || Number(svgEl.getAttribute('width')) || 640), 320);
    const height = Math.max(Math.round(rect.height || Number(svgEl.getAttribute('height')) || 190), 140);

    clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
    if (!clone.getAttribute('viewBox')) {
      clone.setAttribute('viewBox', `0 0 ${width} ${height}`);
    }
    clone.setAttribute('width', '100%');
    clone.setAttribute('height', String(height));
    clone.style.maxWidth = '100%';
    clone.style.height = 'auto';
    clone.style.display = 'block';

    return new XMLSerializer().serializeToString(clone);
  } catch {
    return null;
  }
}

function renderKpiGrid(cards) {
  const valid = (cards || []).filter(Boolean);
  if (!valid.length) return '';
  return `
    <div class="kpi-grid">
      ${valid
        .map(
          (card) => `
        <div class="kpi-card">
          <div class="kpi-label">${escapeHtml(card.label)}</div>
          <div class="kpi-value">${escapeHtml(card.value)}</div>
        </div>`
        )
        .join('')}
    </div>
  `;
}

function renderTable(headers, rows, numericCols = []) {
  if (!rows || rows.length === 0) return '';
  const numSet = new Set(numericCols);
  return `
    <table class="data-table">
      <thead>
        <tr>
          ${headers
            .map(
              (h, idx) =>
                `<th class="${numSet.has(idx) ? 'num' : ''}">${escapeHtml(h)}</th>`
            )
            .join('')}
        </tr>
      </thead>
      <tbody>
        ${rows
          .map(
            (row) => `
          <tr>
            ${row
              .map(
                (cell, idx) =>
                  `<td class="${numSet.has(idx) ? 'num mono' : ''}">${escapeHtml(cell)}</td>`
              )
              .join('')}
          </tr>`
          )
          .join('')}
      </tbody>
    </table>
  `;
}

function renderSingleReportSection(report, { unit, dateFormat, timeFormat, chartSvg, isFirst }) {
  const pageBreakClass = isFirst ? '' : 'page-break';
  let periodLabel = '—';
  let bodyHtml = '';

  if ((report.category === 'energy' || report.category === 'cost_efficiency') && report.summary) {
    const s = report.summary;
    const validation = report.dataset?.validation;
    periodLabel = validation?.coverageStart
      ? `${formatDateOnly(validation.coverageStart, dateFormat)} – ${formatDateOnly(validation.coverageEnd, dateFormat)}`
      : 'Undated records';

    const peakDemandStr =
      s.peakDemandKw !== null && s.peakDemandKw !== undefined
        ? `${formatNumber(s.peakDemandKw, 2)} kW`
        : 'Unavailable';
    const intensityStr =
      s.energyPerUnitKwh !== null
        ? `${formatEnergyValue(s.energyPerUnitKwh, unit)} ${unit}/unit`
        : 'Unavailable';
    const costStr = s.totalCost !== null ? `$${formatNumber(s.totalCost, 2)}` : 'Unavailable';

    const observations = [
      'Forecast summary and anomaly summary are excluded unless the corresponding analyses have been run.',
    ];
    if (validation?.issues?.length > 0) {
      observations.push(
        `Resolve ${validation.issues.length} data quality notice(s) in Data Management before running downstream analyses.`
      );
    }
    if (s.energyPerUnitKwh !== null) {
      observations.push(
        `Observed energy intensity ranges from ${formatEnergyValue(s.bestIntensityKwh, unit)} to ${formatEnergyValue(s.worstIntensityKwh, unit)} ${unit}/unit.`
      );
    }

    bodyHtml = `
      <div class="section">
        <h3>Executive Summary</h3>
        <p>
          Dataset <strong>${escapeHtml(report.dataset?.name || report.source)}</strong> contains
          <span class="mono">${escapeHtml(s.recordCount.toLocaleString())}</span> analyzed record(s) with
          <span class="mono">${escapeHtml(validation ? `${validation.completenessPercent.toFixed(1)}%` : '—')}</span> cell completeness.
          ${validation?.coverageStart ? `Reporting period spans ${escapeHtml(periodLabel)}.` : ''}
        </p>
      </div>
      ${renderKpiGrid([
        { label: 'Total Energy', value: `${formatEnergyValue(s.totalEnergyKwh, unit)} ${unit}` },
        { label: 'Peak Interval Energy', value: `${formatEnergyValue(s.peakDemandKwh, unit)} ${unit}` },
        { label: 'Peak Electrical Demand', value: peakDemandStr },
        { label: 'Energy Intensity', value: intensityStr },
        { label: 'Total Energy Cost', value: costStr },
      ])}
      ${chartSvg ? `<div class="section chart-block"><h3>${report.category === 'cost_efficiency' && s.validCostCount > 0 ? 'Energy Cost Trend' : `Daily Energy Consumption (${escapeHtml(unit)})`}</h3>${chartSvg}</div>` : ''}
      <div class="section">
        <h3>Summary Metrics Table</h3>
        ${renderTable(
          ['Metric', 'Value', 'Unit'],
          [
            ['Records Analyzed', s.recordCount.toLocaleString(), 'rows'],
            ['Data Completeness', validation ? `${validation.completenessPercent.toFixed(1)}%` : '—', '%'],
            ['Total Energy Consumption', formatEnergyValue(s.totalEnergyKwh, unit), unit],
            ['Average Daily Consumption', formatEnergyValue(s.avgDailyEnergyKwh, unit), unit],
            ['Peak Interval Energy', formatEnergyValue(s.peakDemandKwh, unit), unit],
            ['Peak Electrical Demand', peakDemandStr === 'Unavailable' ? 'Unavailable' : formatNumber(s.peakDemandKw, 2), 'kW'],
            ['Energy per Unit', s.energyPerUnitKwh !== null ? formatEnergyValue(s.energyPerUnitKwh, unit) : 'Unavailable', `${unit}/unit`],
            ['Total Energy Cost', s.totalCost !== null ? `$${formatNumber(s.totalCost, 2)}` : 'Unavailable', 'USD'],
          ],
          [1]
        )}
      </div>
      <div class="section">
        <h3>Key Observations &amp; Next Steps</h3>
        <ul>
          ${observations.map((item) => `<li>${escapeHtml(item)}</li>`).join('')}
        </ul>
      </div>
    `;
  } else if ((report.category === 'energy' || report.category === 'cost_efficiency') && !report.summary) {
    bodyHtml = `
      <div class="section">
        <h3>Executive Summary</h3>
        <p>No valid data rows are available in <strong>${escapeHtml(report.source)}</strong> to summarize.</p>
      </div>
    `;
  } else if (report.category === 'forecast' && report.forecast) {
    const f = report.forecast;
    periodLabel = f.forecastPeriod || '—';
    const maxRows = 90;
    const rows = (f.forecastSeries || []).slice(0, maxRows).map((pt) => [
      pt.label,
      formatEnergyValue(pt.forecastKwh, unit),
      f.hasConfidenceInterval && pt.lowerBoundKwh !== null ? formatEnergyValue(pt.lowerBoundKwh, unit) : '—',
      f.hasConfidenceInterval && pt.upperBoundKwh !== null ? formatEnergyValue(pt.upperBoundKwh, unit) : '—',
    ]);

    bodyHtml = `
      <div class="section">
        <h3>Executive Summary</h3>
        <p>
          Generated using <strong>${escapeHtml(f.modelName)}</strong> (${escapeHtml(f.paramsDescription)}) on
          <span class="mono">${escapeHtml(f.historicalCount)}</span> historical ${escapeHtml(f.interval)} interval(s).
          Forecast covers <span class="mono">${escapeHtml(f.forecastPeriod)}</span>.
        </p>
      </div>
      ${renderKpiGrid([
        { label: 'Forecast Total', value: `${formatEnergyValue(f.totalForecastKwh, unit)} ${unit}` },
        { label: 'MAE', value: `${formatEnergyValue(f.metrics.mae, unit)} ${unit}` },
        { label: 'RMSE', value: `${formatEnergyValue(f.metrics.rmse, unit)} ${unit}` },
        { label: 'MAPE', value: f.metrics.mape !== null ? `${formatNumber(f.metrics.mape, 2)}%` : 'N/A' },
      ])}
      ${chartSvg ? `<div class="section chart-block"><h3>Forecast Trajectory (${escapeHtml(unit)})</h3>${chartSvg}</div>` : ''}
      <div class="section">
        <h3>Forecast Schedule (${escapeHtml(unit)})</h3>
        ${renderTable(
          ['Period', `Forecast (${unit})`, `Lower Bound (${unit})`, `Upper Bound (${unit})`],
          rows,
          [1, 2, 3]
        )}
        <p class="note">${escapeHtml(f.intervalMethod || '')}</p>
      </div>
    `;
  } else if (report.category === 'anomaly' && report.anomaly) {
    const a = report.anomaly;
    periodLabel = a.method || '—';
    const maxRows = 100;
    const allAnoms = a.anomalies || [];
    const rows = allAnoms.slice(0, maxRows).map((item) => [
      item.timestamp || item.rawTimestamp || `Row ${item.rowIndex}`,
      item.equipment || 'Unspecified',
      formatEnergyValue(item.observedKwh, unit),
      formatEnergyValue(item.expectedKwh, unit),
      formatNumber(item.score, 2),
      item.severity || 'Flagged',
    ]);

    bodyHtml = `
      <div class="section">
        <h3>Executive Summary</h3>
        <p>
          Statistical scan using <strong>${escapeHtml(a.method)}</strong> (threshold |z| &ge; ${escapeHtml(a.threshold)})
          reviewed <span class="mono">${escapeHtml(a.recordsAnalyzed.toLocaleString())}</span> record(s) and flagged
          <span class="mono">${escapeHtml(a.detectedCount)}</span> unusual observation(s)
          (${escapeHtml(a.anomalyRatePct.toFixed(1))}%).
        </p>
      </div>
      ${renderKpiGrid([
        { label: 'Records Analyzed', value: a.recordsAnalyzed.toLocaleString() },
        { label: 'Flagged Events', value: a.detectedCount.toLocaleString() },
        { label: 'High Severity', value: a.highSeverityCount.toLocaleString() },
        { label: 'Normal Records', value: a.normalCount.toLocaleString() },
      ])}
      <div class="section">
        <h3>Flagged Observations</h3>
        ${
          rows.length > 0
            ? renderTable(
                ['Timestamp / Row', 'Equipment', `Observed (${unit})`, `Baseline (${unit})`, 'Score', 'Severity'],
                rows,
                [2, 3, 4]
              )
            : '<p class="note">No unusual observations exceeded the configured threshold.</p>'
        }
        ${
          allAnoms.length > maxRows
            ? `<p class="note">Showing the first ${maxRows} of ${allAnoms.length} flagged observations. Export CSV for the complete record list.</p>`
            : ''
        }
        <p class="note">Statistical deviations indicate intervals requiring operational verification; they do not confirm equipment failure or theft.</p>
      </div>
    `;
  } else if (report.category === 'production' && report.plan) {
    const p = report.plan;
    periodLabel = p.orderStatus || '—';
    const rows = (p.alternatives || []).map((alt) => [
      alt.name,
      alt.feasible ? 'Yes' : 'No',
      alt.totalEnergyKwh !== null ? formatEnergyValue(alt.totalEnergyKwh, unit) : '—',
      alt.totalCost !== null ? `$${formatNumber(alt.totalCost, 2)}` : '—',
      alt.peakDemandKw !== null ? formatNumber(alt.peakDemandKw, 2) : '—',
      `${alt.utilizationPercent.toFixed(1)}%`,
      alt.deadlineCompliant ? 'Compliant' : 'At Risk',
    ]);

    bodyHtml = `
      <div class="section">
        <h3>Executive Summary</h3>
        <p>
          Order <strong>${escapeHtml(p.orderName)}</strong> (${escapeHtml(p.equipment || 'Unspecified equipment')})
          — Status: <strong>${escapeHtml(p.orderStatus)}</strong>.
          Recommended schedule: <strong>${escapeHtml(p.recommended?.name || '—')}</strong>.
          ${escapeHtml(p.selectionReason || '')}
        </p>
      </div>
      ${renderKpiGrid([
        { label: 'Est. Energy', value: p.recommended?.totalEnergyKwh !== null ? `${formatEnergyValue(p.recommended.totalEnergyKwh, unit)} ${unit}` : '—' },
        { label: 'Est. Cost', value: p.recommended?.totalCost !== null ? `$${formatNumber(p.recommended.totalCost, 2)}` : '—' },
        { label: 'Peak Demand', value: p.recommended?.peakDemandKw !== null ? `${formatNumber(p.recommended.peakDemandKw, 2)} kW` : '—' },
        { label: 'Utilization', value: p.recommended ? `${p.recommended.utilizationPercent.toFixed(1)}%` : '—' },
      ])}
      <div class="section">
        <h3>Scheduling Strategy Comparison</h3>
        ${renderTable(
          ['Strategy', 'Feasible', `Energy (${unit})`, 'Cost ($)', 'Peak (kW)', 'Utilization', 'Deadline'],
          rows,
          [2, 3, 4, 5]
        )}
        ${
          p.recommended?.violations?.length > 0
            ? `<div class="alert-box"><strong>Constraint Violations:</strong><ul>${p.recommended.violations
                .map((v) => `<li>${escapeHtml(v)}</li>`)
                .join('')}</ul></div>`
            : ''
        }
      </div>
    `;
  } else if (report.category === 'disruption_impact') {
    const s = report.summary;
    const validation = report.dataset?.validation;
    periodLabel = validation?.coverageStart
      ? `${formatDateOnly(validation.coverageStart, dateFormat)} – ${formatDateOnly(validation.coverageEnd, dateFormat)}`
      : 'Session summary';

    const planRows = (report.plans || []).map((p) => {
      const cd = p.businessImpact?.costDelta;
      const pd = p.businessImpact?.peakDemandDeltaKw;
      const costDeltaText =
        cd !== null && cd !== undefined
          ? `${cd < 0 ? '-' : cd > 0 ? '+' : ''}$${formatNumber(Math.abs(cd), 2)}`
          : '—';
      const peakDeltaText =
        pd !== null && pd !== undefined ? `${pd > 0 ? '+' : ''}${formatNumber(pd, 2)}` : '—';
      return [
        p.orderName,
        p.recommended?.name || '—',
        costDeltaText,
        peakDeltaText,
        p.recommended?.deadlineCompliant ? 'Compliant' : 'At Risk',
      ];
    });

    bodyHtml = `
      <div class="section">
        <h3>Disruption &amp; Business Impact Summary</h3>
        <p>
          Compiled strictly from mapped operational columns and session scheduling evaluations.
          Estimated schedule deltas are not actual realized savings.
        </p>
      </div>
      ${renderKpiGrid([
        { label: 'Disruption Events', value: s?.disruptionEventCount ?? '—' },
        {
          label: 'Disruption Duration',
          value: s?.totalDisruptionMinutes !== null && s?.totalDisruptionMinutes !== undefined ? `${formatNumber(s.totalDisruptionMinutes, 0)} min` : '—',
        },
        {
          label: 'Backup Energy Used',
          value: s?.totalBackupEnergyKwh !== null && s?.totalBackupEnergyKwh !== undefined ? `${formatEnergyValue(s.totalBackupEnergyKwh, unit)} ${unit}` : '—',
        },
        {
          label: 'Backup Energy Cost',
          value: s?.totalBackupEnergyCost !== null && s?.totalBackupEnergyCost !== undefined ? `$${formatNumber(s.totalBackupEnergyCost, 2)}` : '—',
        },
        {
          label: 'Production Downtime',
          value: s?.totalDowntimeMinutes !== null && s?.totalDowntimeMinutes !== undefined ? `${formatNumber(s.totalDowntimeMinutes, 0)} min` : '—',
        },
        {
          label: 'Lost Production Units',
          value: s?.totalLostUnits !== null && s?.totalLostUnits !== undefined ? formatNumber(s.totalLostUnits, 0) : '—',
        },
      ])}
      ${
        planRows.length > 0
          ? `<div class="section">
              <h3>Estimated Schedule Impact vs. Earliest Baseline</h3>
              ${renderTable(['Order', 'Recommended', 'Est. Cost Delta', 'Peak Delta (kW)', 'Deadline'], planRows, [2, 3])}
            </div>`
          : ''
      }
    `;
  } else {
    bodyHtml = `
      <div class="section">
        <p>No structured summary data available for this report.</p>
      </div>
    `;
  }

  return `
    <article class="report-doc ${pageBreakClass}">
      <div class="report-header">
        <div class="brand-row">
          <span class="brand-mark">PowerWise</span>
          <span class="brand-tag">${escapeHtml(report.categoryLabel)}</span>
        </div>
        <h2>${escapeHtml(report.title)}</h2>
        <div class="meta-row">
          <span><strong>Source:</strong> ${escapeHtml(report.source)}</span>
          <span><strong>Reporting Period:</strong> ${escapeHtml(periodLabel)}</span>
          <span><strong>Generated:</strong> ${escapeHtml(formatDateTime(report.generatedAt, dateFormat, timeFormat))}</span>
        </div>
      </div>
      ${bodyHtml}
    </article>
  `;
}

export function buildReportPrintHtml(
  reports,
  {
    unit = 'kWh',
    dateFormat = 'YYYY-MM-DD',
    timeFormat = '24h',
    chartSvg = null,
    documentTitle = null,
  } = {}
) {
  const list = Array.isArray(reports) ? reports.filter(Boolean) : [];
  const docTitle = sanitizeFilenameTitle(
    documentTitle || (list.length === 1 ? list[0].title : `PowerWise Reports (${list.length})`)
  );
  const printedAt = new Date().toLocaleString();

  const sections = list
    .map((report, index) =>
      renderSingleReportSection(report, {
        unit,
        dateFormat,
        timeFormat,
        chartSvg: list.length === 1 ? chartSvg : null,
        isFirst: index === 0,
      })
    )
    .join('\n');

  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>${escapeHtml(docTitle)}</title>
  <style>
    @page {
      size: auto;
      margin: 14mm;
    }
    * {
      box-sizing: border-box;
      -webkit-print-color-adjust: exact !important;
      print-color-adjust: exact !important;
    }
    html, body {
      margin: 0;
      padding: 0;
      background: #ffffff;
      color: #181c19;
      font-family: "Public Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
      font-size: 11px;
      line-height: 1.45;
    }
    .doc-footer {
      margin-top: 20px;
      padding-top: 8px;
      border-top: 1px solid #dce0dc;
      font-size: 9.5px;
      color: #606b63;
      display: flex;
      justify-content: space-between;
      gap: 12px;
    }
    .report-doc {
      width: 100%;
    }
    .page-break {
      page-break-before: always;
      break-before: page;
    }
    .report-header {
      border-bottom: 2px solid #1b5e42;
      padding-bottom: 10px;
      margin-bottom: 16px;
      break-inside: avoid;
    }
    .brand-row {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 6px;
    }
    .brand-mark {
      font-size: 12px;
      font-weight: 700;
      letter-spacing: 0.01em;
      color: #1b5e42;
    }
    .brand-tag {
      font-size: 10px;
      font-weight: 600;
      color: #49524c;
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }
    h2 {
      margin: 0 0 6px;
      font-size: 18px;
      font-weight: 700;
      color: #181c19;
      line-height: 1.25;
    }
    h3 {
      margin: 0 0 6px;
      font-size: 12px;
      font-weight: 700;
      color: #181c19;
    }
    .meta-row {
      display: flex;
      flex-wrap: wrap;
      gap: 6px 18px;
      font-size: 10px;
      color: #49524c;
    }
    .section {
      margin-bottom: 14px;
      break-inside: avoid;
    }
    .section p {
      margin: 0;
      color: #363e38;
    }
    .section ul {
      margin: 4px 0 0;
      padding-left: 18px;
      color: #363e38;
    }
    .section li {
      margin-bottom: 3px;
    }
    .kpi-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
      gap: 8px;
      margin-bottom: 14px;
      break-inside: avoid;
    }
    .kpi-card {
      border: 1px solid #dce0dc;
      background: #f5f7f5;
      border-radius: 4px;
      padding: 8px 10px;
      break-inside: avoid;
    }
    .kpi-label {
      font-size: 9.5px;
      color: #606b63;
    }
    .kpi-value {
      margin-top: 3px;
      font-family: "IBM Plex Mono", ui-monospace, SFMono-Regular, monospace;
      font-size: 12.5px;
      font-weight: 600;
      color: #181c19;
      font-variant-numeric: tabular-nums;
    }
    .chart-block {
      border: 1px solid #dce0dc;
      border-radius: 4px;
      padding: 10px;
      background: #ffffff;
    }
    .data-table {
      width: 100%;
      border-collapse: collapse;
      margin-top: 6px;
      font-size: 10px;
    }
    .data-table thead {
      display: table-header-group;
    }
    .data-table tr {
      break-inside: avoid;
    }
    .data-table th {
      text-align: left;
      padding: 6px 8px;
      background: #f0f2f0;
      border: 1px solid #dce0dc;
      color: #363e38;
      font-weight: 600;
    }
    .data-table td {
      padding: 5px 8px;
      border: 1px solid #dce0dc;
      color: #181c19;
    }
    .data-table th.num,
    .data-table td.num {
      text-align: right;
    }
    .mono {
      font-family: "IBM Plex Mono", ui-monospace, SFMono-Regular, monospace;
      font-variant-numeric: tabular-nums;
    }
    .note {
      margin-top: 6px !important;
      font-size: 9.5px;
      color: #606b63;
    }
    .alert-box {
      margin-top: 8px;
      padding: 8px 10px;
      border: 1px solid #e6c1c1;
      background: #fbf1f1;
      border-radius: 4px;
      color: #991b1b;
      font-size: 10px;
    }
    .alert-box ul {
      margin: 4px 0 0;
      padding-left: 16px;
      color: #991b1b;
    }
  </style>
</head>
<body>
  ${sections}
  <div class="doc-footer">
    <span>PowerWise — Energy Intelligence &amp; Production Optimization Platform</span>
    <span>Printed ${escapeHtml(printedAt)} · Display Unit: ${escapeHtml(unit)}</span>
  </div>
</body>
</html>`;
}

/**
 * Triggers printing of a dedicated formatted report document via a hidden same-origin iframe
 * with fallback to window.print() and honest blocked-dialog detection for sandboxed previews.
 */
export function printReportsDocument(reports, options = {}) {
  const list = Array.isArray(reports) ? reports.filter(Boolean) : [];
  if (list.length === 0) {
    return Promise.resolve({
      ok: false,
      method: 'empty',
      message: 'No generated reports are available to print.',
    });
  }

  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return Promise.resolve({
      ok: false,
      method: 'error',
      message: 'Printing is unavailable in this environment.',
    });
  }

  const html = buildReportPrintHtml(list, options);
  const inEmbeddedFrame = (() => {
    try {
      return window.self !== window.top;
    } catch {
      return true;
    }
  })();

  const tryWindowPrintFallback = () => {
    let fallbackBeforePrint = false;
    const onBeforePrint = () => {
      fallbackBeforePrint = true;
    };
    try {
      window.addEventListener('beforeprint', onBeforePrint, { once: true });
      window.focus?.();
      window.print();
      window.removeEventListener('beforeprint', onBeforePrint);
      if (inEmbeddedFrame && !fallbackBeforePrint) {
        return {
          ok: false,
          method: 'blocked',
          message:
            'Print dialog appears blocked in this embedded preview. Open PowerWise in a new browser tab and click Print / Save as PDF (or press Ctrl+P / Cmd+P).',
        };
      }
      return { ok: true, method: 'window' };
    } catch {
      window.removeEventListener('beforeprint', onBeforePrint);
      return {
        ok: false,
        method: 'error',
        message: 'Unable to open the browser print dialog. Use Ctrl+P / Cmd+P in a standalone browser tab.',
      };
    }
  };

  return new Promise((resolve) => {
    let settled = false;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      resolve(result);
    };

    try {
      // Remove any previous print frame so each print reflects fresh report content
      const existing = document.getElementById(PRINT_FRAME_ID);
      if (existing && existing.parentNode) {
        existing.parentNode.removeChild(existing);
      }

      const iframe = document.createElement('iframe');
      iframe.id = PRINT_FRAME_ID;
      iframe.title = 'PowerWise Printable Report';
      iframe.setAttribute('aria-hidden', 'true');
      iframe.style.position = 'fixed';
      iframe.style.right = '0';
      iframe.style.bottom = '0';
      iframe.style.width = '0';
      iframe.style.height = '0';
      iframe.style.border = '0';
      iframe.style.opacity = '0';
      iframe.style.pointerEvents = 'none';

      let invoked = false;
      const invokePrint = () => {
        if (invoked) return;
        invoked = true;
        const win = iframe.contentWindow;
        if (!win || typeof win.print !== 'function') {
          finish(tryWindowPrintFallback());
          return;
        }

        let beforePrintFired = false;
        const onBeforePrint = () => {
          beforePrintFired = true;
        };
        const onAfterPrint = () => {
          try {
            win.removeEventListener('beforeprint', onBeforePrint);
            win.removeEventListener('afterprint', onAfterPrint);
          } catch {
            // Ignore cleanup errors
          }
        };

        try {
          win.addEventListener('beforeprint', onBeforePrint);
          win.addEventListener('afterprint', onAfterPrint);
          win.focus?.();
          win.print();
        } catch {
          onAfterPrint();
          finish(tryWindowPrintFallback());
          return;
        }

        // Wait briefly to detect silent iframe print suppression (e.g. missing allow-modals)
        setTimeout(() => {
          if (beforePrintFired || !inEmbeddedFrame) {
            finish({ ok: true, method: 'iframe' });
          } else {
            finish({
              ok: false,
              method: 'blocked',
              message:
                'Print dialog appears blocked in this embedded preview. Open PowerWise in a new browser tab and click Print / Save as PDF (or press Ctrl+P / Cmd+P).',
            });
          }
        }, 350);
      };

      iframe.onload = () => {
        // Give layout a tick to settle SVG/table metrics before invoking print
        setTimeout(invokePrint, 50);
      };
      iframe.onerror = () => {
        finish(tryWindowPrintFallback());
      };

      iframe.srcdoc = html;
      document.body.appendChild(iframe);

      // Fallback safety if onload does not fire within 1.5s
      setTimeout(() => {
        if (!invoked) {
          invokePrint();
        }
      }, 1500);
    } catch {
      finish(tryWindowPrintFallback());
    }
  });
}

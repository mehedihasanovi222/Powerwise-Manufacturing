/**
 * Real statistical anomaly detection engine running on actual uploaded datasets.
 * Uses Modified Z-Score (Median & MAD), with Z-Score fallback when MAD is zero.
 * Groups baselines by equipment when equipment identifiers are mapped and have sufficient history.
 * Highlights statistical deviations for review — never asserts equipment failure or theft.
 */

function median(values) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0 ? (sorted[mid - 1] + sorted[mid]) / 2 : sorted[mid];
}

function computeGroupStats(values) {
  const med = median(values);
  const absDevs = values.map((v) => Math.abs(v - med));
  const mad = median(absDevs);
  const mean = values.reduce((a, b) => a + b, 0) / values.length;
  const variance = values.reduce((a, b) => a + (b - mean) ** 2, 0) / values.length;
  const std = Math.sqrt(variance);

  const method = mad > 0 ? 'Modified Z-Score (MAD)' : std > 0 ? 'Standard Z-Score' : 'Constant Baseline';
  return { median: med, mad, mean, std, method, count: values.length };
}

function classifySeverity(absScore) {
  if (absScore >= 3.5) return 'High';
  if (absScore >= 2.5) return 'Moderate';
  return 'Low';
}

export function runAnomalyDetection({ dataset, threshold = 2.0 }) {
  if (!dataset || !Array.isArray(dataset.records)) {
    return { ok: false, error: 'Upload a dataset with numeric energy consumption values before running anomaly detection.' };
  }
  if (dataset.records.length === 0) {
    return {
      ok: false,
      error: dataset.headers?.length
        ? 'The selected dataset contains only column headers and no data records. Upload a populated CSV before running anomaly detection.'
        : 'Upload a dataset with numeric energy consumption values before running anomaly detection.',
    };
  }

  const valid = dataset.records.filter((r) => r.energyKwh !== null && Number.isFinite(r.energyKwh));
  if (valid.length < 5) {
    return {
      ok: false,
      error: `At least 5 numeric energy consumption records are required to establish a statistical baseline. Found ${valid.length}.`,
    };
  }

  const safeThreshold = Math.max(1.5, Math.min(5, Number(threshold) || 2.0));
  const globalStats = computeGroupStats(valid.map((r) => r.energyKwh));

  // Build equipment-specific baselines when >= 5 samples exist for an asset
  const equipmentGroups = new Map();
  valid.forEach((r) => {
    if (!r.equipment) return;
    if (!equipmentGroups.has(r.equipment)) equipmentGroups.set(r.equipment, []);
    equipmentGroups.get(r.equipment).push(r.energyKwh);
  });

  const equipmentStatsMap = new Map();
  equipmentGroups.forEach((vals, eq) => {
    if (vals.length >= 5) {
      equipmentStatsMap.set(eq, computeGroupStats(vals));
    }
  });

  const analyzedRecords = valid.map((rec, idx) => {
    const stats = (rec.equipment && equipmentStatsMap.get(rec.equipment)) || globalStats;
    const baseline = stats.mad > 0 ? stats.median : stats.mean;
    const deviation = rec.energyKwh - baseline;
    const deviationPct = baseline > 0 ? (deviation / baseline) * 100 : null;

    let score = 0;
    if (stats.mad > 0) {
      score = (0.6745 * Math.abs(rec.energyKwh - stats.median)) / stats.mad;
    } else if (stats.std > 0) {
      score = Math.abs(rec.energyKwh - stats.mean) / stats.std;
    }

    const isAnomaly = score >= safeThreshold;
    const severity = isAnomaly ? classifySeverity(score) : 'Normal';
    const isZeroConsumption = rec.energyKwh === 0;
    const prevRec = idx > 0 ? valid[idx - 1] : null;
    const nextRec = idx < valid.length - 1 ? valid[idx + 1] : null;
    const isSuddenDrop = Boolean(
      prevRec && prevRec.energyKwh > 0 && rec.energyKwh <= prevRec.energyKwh * 0.25
    );
    const direction = !isAnomaly ? 'normal' : deviation < 0 || isZeroConsumption ? 'low' : 'high';
    const isPotentialDisruption = Boolean((isAnomaly && direction === 'low') || isZeroConsumption || (isAnomaly && isSuddenDrop));

    return {
      id: `anom-${rec.id}`,
      rowIndex: rec.rowIndex,
      timestamp: rec.timestamp,
      timestampMs: rec.timestampMs,
      rawTimestamp: rec.rawTimestamp,
      label: rec.timestamp ? rec.timestamp.slice(5, 16).replace('T', ' ') : `Row ${rec.rowIndex}`,
      equipment: rec.equipment || 'Unspecified',
      shift: rec.shift || 'Unspecified',
      category: rec.category || null,
      observedKwh: rec.energyKwh,
      expectedKwh: baseline,
      deviationKwh: deviation,
      deviationPct,
      score: Number(score.toFixed(2)),
      severity,
      direction,
      isZeroConsumption,
      isSuddenDrop,
      isPotentialDisruption,
      status: isAnomaly ? 'Flagged' : 'Normal',
      isAnomaly,
      productionOutput: rec.productionOutput,
      methodUsed: stats.method,
      baselineSampleCount: stats.count,
      prevObservedKwh: prevRec?.energyKwh ?? null,
      nextObservedKwh: nextRec?.energyKwh ?? null,
    };
  });

  const anomalies = analyzedRecords.filter((r) => r.isAnomaly);
  const normalCount = analyzedRecords.length - anomalies.length;
  const highSeverityCount = anomalies.filter((r) => r.severity === 'High').length;
  const highSpikeCount = anomalies.filter((r) => r.direction === 'high').length;
  const lowDropCount = anomalies.filter((r) => r.direction === 'low').length;
  const zeroConsumptionCount = analyzedRecords.filter((r) => r.isZeroConsumption).length;
  const potentialDisruptionCount = analyzedRecords.filter((r) => r.isPotentialDisruption).length;
  const anomalyRatePct = (anomalies.length / analyzedRecords.length) * 100;

  // Daily frequency of flagged anomalies
  const freqMap = new Map();
  anomalies.forEach((a) => {
    const key = a.timestamp ? a.timestamp.slice(0, 10) : `Row ${a.rowIndex}`;
    freqMap.set(key, (freqMap.get(key) || 0) + 1);
  });
  const frequencySeries = Array.from(freqMap.entries())
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([date, count]) => ({ date, count }));

  // Equipment-wise anomaly distribution
  const eqMap = new Map();
  anomalies.forEach((a) => {
    const eq = a.equipment || 'Unspecified';
    eqMap.set(eq, (eqMap.get(eq) || 0) + 1);
  });
  const equipmentDistribution = Array.from(eqMap.entries())
    .map(([equipment, count]) => ({ equipment, count }))
    .sort((a, b) => b.count - a.count);

  const distribution = [
    { category: 'Normal Records', count: normalCount },
    { category: 'High Spikes', count: highSpikeCount },
    { category: 'Low / Zero Drops', count: lowDropCount },
  ];

  return {
    ok: true,
    datasetId: dataset.id,
    datasetName: dataset.name,
    analyzedAt: new Date().toISOString(),
    threshold: safeThreshold,
    method: globalStats.method,
    recordsAnalyzed: analyzedRecords.length,
    detectedCount: anomalies.length,
    normalCount,
    anomalyRatePct,
    highSeverityCount,
    highSpikeCount,
    lowDropCount,
    zeroConsumptionCount,
    potentialDisruptionCount,
    records: analyzedRecords,
    anomalies,
    distribution,
    frequencySeries,
    equipmentDistribution,
  };
}

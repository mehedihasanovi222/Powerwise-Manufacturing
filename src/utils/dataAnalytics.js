/**
 * Real descriptive analytics computed purely from user-uploaded CSV datasets.
 * Never fabricates measurements when no dataset or column is available.
 */

export function getFilterOptions(dataset) {
  if (!dataset || !dataset.records?.length) {
    return { shifts: [], equipment: [], categories: [], minDate: null, maxDate: null };
  }

  const shifts = new Set();
  const equipment = new Set();
  const categories = new Set();

  dataset.records.forEach((r) => {
    if (r.shift) shifts.add(r.shift);
    if (r.equipment) equipment.add(r.equipment);
    if (r.category) categories.add(r.category);
  });

  return {
    shifts: Array.from(shifts).sort(),
    equipment: Array.from(equipment).sort(),
    categories: Array.from(categories).sort(),
    minDate: dataset.validation?.coverageStart || null,
    maxDate: dataset.validation?.coverageEnd || null,
  };
}

export function filterRecords(records = [], filters = {}) {
  if (!Array.isArray(records) || records.length === 0) return [];

  return records.filter((rec) => {
    const recDate = rec.timestamp ? rec.timestamp.slice(0, 10) : null;
    if (filters.startDate && recDate !== null && recDate < filters.startDate) return false;
    if (filters.endDate && recDate !== null && recDate > filters.endDate) return false;
    if (filters.shift && filters.shift !== 'all' && rec.shift !== filters.shift) return false;
    if (filters.equipment && filters.equipment !== 'all' && rec.equipment !== filters.equipment) return false;
    if (filters.category && filters.category !== 'all' && rec.category !== filters.category) return false;
    return true;
  });
}

export function computeEnergySummary(records = []) {
  if (!Array.isArray(records) || records.length === 0) {
    return null;
  }

  const energyValues = records
    .map((r) => r.energyKwh)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));

  const productionValues = records
    .map((r) => r.productionOutput)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));

  const costValues = records
    .map((r) => r.energyCost)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));

  const tariffValues = records
    .map((r) => r.tariffRate)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v) && v >= 0);

  const totalEnergyKwh = energyValues.length > 0 ? energyValues.reduce((a, b) => a + b, 0) : null;
  const avgEnergyKwh = energyValues.length > 0 ? totalEnergyKwh / energyValues.length : null;
  const maxEnergyKwh = energyValues.length > 0 ? Math.max(...energyValues) : null;
  const minEnergyKwh = energyValues.length > 0 ? Math.min(...energyValues) : null;
  const totalProduction = productionValues.length > 0 ? productionValues.reduce((a, b) => a + b, 0) : null;
  const totalCost = costValues.length > 0 ? costValues.reduce((a, b) => a + b, 0) : null;
  const avgTariffRate =
    tariffValues.length > 0 ? tariffValues.reduce((a, b) => a + b, 0) / tariffValues.length : null;

  let avgDailyEnergyKwh = null;
  const dayBuckets = new Map();
  records.forEach((r) => {
    if (r.timestamp && r.energyKwh !== null) {
      const dayKey = r.timestamp.slice(0, 10);
      dayBuckets.set(dayKey, (dayBuckets.get(dayKey) || 0) + r.energyKwh);
    }
  });
  if (dayBuckets.size > 0) {
    const dayTotals = Array.from(dayBuckets.values());
    avgDailyEnergyKwh = dayTotals.reduce((a, b) => a + b, 0) / dayTotals.length;
  }

  let energyPerUnitKwh = null;
  let bestIntensityKwh = null;
  let worstIntensityKwh = null;
  const paired = records.filter(
    (r) => r.energyKwh !== null && r.productionOutput !== null && r.productionOutput > 0
  );
  if (paired.length > 0) {
    const pairedEnergy = paired.reduce((sum, r) => sum + r.energyKwh, 0);
    const pairedProd = paired.reduce((sum, r) => sum + r.productionOutput, 0);
    if (pairedProd > 0) {
      energyPerUnitKwh = pairedEnergy / pairedProd;
    }
    const intensities = paired.map((r) => r.energyKwh / r.productionOutput);
    bestIntensityKwh = Math.min(...intensities);
    worstIntensityKwh = Math.max(...intensities);
  }

  // Detect valid median positive interval duration (hours) from sorted unique timestamps
  const uniqueTs = Array.from(
    new Set(records.map((r) => r.timestampMs).filter((ms) => ms !== null && Number.isFinite(ms)))
  ).sort((a, b) => a - b);

  let inferredIntervalHours = null;
  if (uniqueTs.length >= 2) {
    const deltas = [];
    for (let i = 1; i < uniqueTs.length; i++) {
      const diffHours = (uniqueTs[i] - uniqueTs[i - 1]) / 3600000;
      if (diffHours > 0 && diffHours <= 744) {
        deltas.push(diffHours);
      }
    }
    if (deltas.length > 0) {
      deltas.sort((a, b) => a - b);
      const mid = Math.floor(deltas.length / 2);
      inferredIntervalHours = deltas.length % 2 === 0 ? (deltas[mid - 1] + deltas[mid]) / 2 : deltas[mid];
    }
  }

  const measuredDemandValues = records
    .map((r) => r.demandKw)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));

  let peakDemandKw = null;
  let peakDemandSource = null;
  if (measuredDemandValues.length > 0) {
    peakDemandKw = Math.max(...measuredDemandValues);
    peakDemandSource = 'measured';
  } else if (maxEnergyKwh !== null && inferredIntervalHours !== null && inferredIntervalHours > 0) {
    peakDemandKw = maxEnergyKwh / inferredIntervalHours;
    peakDemandSource = 'derived';
  }

  const hasEquipment = records.some((r) => r.equipment !== null && r.equipment !== undefined);

  // Disruption, Backup & Production Loss analytics (strictly from mapped optional columns)
  const hasDisruptionData = records.some(
    (r) =>
      (r.gridDisruptionStatus !== null && r.gridDisruptionStatus !== undefined && r.gridDisruptionStatus !== '') ||
      (r.disruptionDurationMin !== null && r.disruptionDurationMin !== undefined)
  );
  const disruptionEvents = records.filter((r) => r.isDisruptionEvent);
  const disruptionDurationVals = records
    .map((r) => r.disruptionDurationMin)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));

  const backupEnergyVals = records
    .map((r) => r.backupEnergyKwh)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));
  const backupCostVals = records
    .map((r) => r.backupEnergyCost)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));
  const backupSourceRecords = records.filter(
    (r) => r.energySource && /backup|generator|diesel|battery|ups/i.test(r.energySource)
  );
  const hasBackupData = backupEnergyVals.length > 0 || backupCostVals.length > 0 || backupSourceRecords.length > 0;

  const downtimeVals = records
    .map((r) => r.downtimeDurationMin)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));
  const lostUnitsVals = records
    .map((r) => r.lostProductionUnits)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));
  const hasProductionLossData = downtimeVals.length > 0 || lostUnitsVals.length > 0;

  const orderMap = new Map();
  records.forEach((r) => {
    if (r.productionOrderId || r.productionDeadline) {
      const key = r.productionOrderId || `deadline-${r.productionDeadline}`;
      if (!orderMap.has(key)) {
        orderMap.set(key, {
          orderId: r.productionOrderId || 'Mapped Order',
          deadline: r.productionDeadline || '',
          equipment: r.equipment || '',
        });
      }
    }
  });
  const mappedOrders = Array.from(orderMap.values());

  return {
    recordCount: records.length,
    validEnergyCount: energyValues.length,
    validProductionCount: productionValues.length,
    validCostCount: costValues.length,
    pairedCount: paired.length,
    distinctDays: dayBuckets.size,
    totalEnergyKwh,
    avgEnergyKwh,
    avgDailyEnergyKwh,
    maxEnergyKwh,
    minEnergyKwh,
    peakDemandKwh: maxEnergyKwh,
    peakDemandKw,
    peakDemandSource,
    inferredIntervalHours,
    totalProduction,
    totalCost,
    validTariffCount: tariffValues.length,
    avgTariffRate,
    energyPerUnitKwh,
    bestIntensityKwh,
    worstIntensityKwh,
    hasEquipment,
    hasDisruptionData,
    disruptionEventCount: hasDisruptionData ? disruptionEvents.length : null,
    totalDisruptionMinutes: disruptionDurationVals.length > 0 ? disruptionDurationVals.reduce((a, b) => a + b, 0) : null,
    hasBackupData,
    backupRecordCount: backupSourceRecords.length,
    totalBackupEnergyKwh: backupEnergyVals.length > 0 ? backupEnergyVals.reduce((a, b) => a + b, 0) : null,
    totalBackupEnergyCost: backupCostVals.length > 0 ? backupCostVals.reduce((a, b) => a + b, 0) : null,
    hasProductionLossData,
    totalDowntimeMinutes: downtimeVals.length > 0 ? downtimeVals.reduce((a, b) => a + b, 0) : null,
    totalLostUnits: lostUnitsVals.length > 0 ? lostUnitsVals.reduce((a, b) => a + b, 0) : null,
    hasOrderData: mappedOrders.length > 0,
    mappedOrders,
  };
}

function getIsoWeekKey(isoString) {
  const d = new Date(isoString);
  if (Number.isNaN(d.getTime())) return isoString.slice(0, 10);
  const target = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()));
  const dayNum = target.getUTCDay() || 7;
  target.setUTCDate(target.getUTCDate() + 4 - dayNum);
  const yearStart = new Date(Date.UTC(target.getUTCFullYear(), 0, 1));
  const weekNo = Math.ceil(((target - yearStart) / 86400000 + 1) / 7);
  return `${target.getUTCFullYear()}-W${String(weekNo).padStart(2, '0')}`;
}

export function buildTimeSeries(records = [], interval = 'auto') {
  if (!Array.isArray(records) || records.length === 0) return [];

  const usable = records.filter((r) => r.energyKwh !== null || r.productionOutput !== null || r.energyCost !== null);
  if (usable.length === 0) return [];

  const effectiveInterval =
    interval === 'auto'
      ? usable.length > 180
        ? 'daily'
        : 'raw'
      : interval;

  if (effectiveInterval === 'raw') {
    return usable.slice(0, 500).map((r) => ({
      label: r.timestamp ? r.timestamp.slice(5, 16).replace('T', ' ') : `Row ${r.rowIndex}`,
      timestamp: r.timestamp,
      energyKwh: r.energyKwh,
      peakKwh: r.energyKwh,
      productionOutput: r.productionOutput,
      energyIntensity: r.energyIntensity,
      energyCost: r.energyCost,
    }));
  }

  const buckets = new Map();
  usable.forEach((r) => {
    let key = `Row ${r.rowIndex}`;
    if (r.timestamp) {
      if (effectiveInterval === 'hourly') key = `${r.timestamp.slice(0, 13)}:00`;
      else if (effectiveInterval === 'daily') key = r.timestamp.slice(0, 10);
      else if (effectiveInterval === 'weekly') key = getIsoWeekKey(r.timestamp);
      else if (effectiveInterval === 'monthly') key = r.timestamp.slice(0, 7);
    }

    if (!buckets.has(key)) {
      buckets.set(key, {
        label: key,
        timestamp: r.timestamp || key,
        energySum: 0,
        energyCount: 0,
        energyPeak: 0,
        productionSum: 0,
        productionCount: 0,
        costSum: 0,
        costCount: 0,
      });
    }
    const b = buckets.get(key);
    if (r.energyKwh !== null) {
      b.energySum += r.energyKwh;
      b.energyCount += 1;
      b.energyPeak = Math.max(b.energyPeak, r.energyKwh);
    }
    if (r.productionOutput !== null) {
      b.productionSum += r.productionOutput;
      b.productionCount += 1;
    }
    if (r.energyCost !== null) {
      b.costSum += r.energyCost;
      b.costCount += 1;
    }
  });

  return Array.from(buckets.values()).map((b) => ({
    label: b.label,
    timestamp: b.timestamp,
    energyKwh: b.energyCount > 0 ? b.energySum : null,
    peakKwh: b.energyCount > 0 ? b.energyPeak : null,
    productionOutput: b.productionCount > 0 ? b.productionSum : null,
    energyCost: b.costCount > 0 ? b.costSum : null,
    energyIntensity:
      b.energyCount > 0 && b.productionCount > 0 && b.productionSum > 0
        ? b.energySum / b.productionSum
        : null,
  }));
}

export function buildEquipmentBreakdown(records = []) {
  const buckets = new Map();
  records.forEach((r) => {
    if (!r.equipment || r.energyKwh === null) return;
    if (!buckets.has(r.equipment)) {
      buckets.set(r.equipment, { equipment: r.equipment, energyKwh: 0, cost: 0, count: 0, production: 0 });
    }
    const b = buckets.get(r.equipment);
    b.energyKwh += r.energyKwh;
    b.count += 1;
    if (r.energyCost !== null) b.cost += r.energyCost;
    if (r.productionOutput !== null) b.production += r.productionOutput;
  });

  return Array.from(buckets.values())
    .sort((a, b) => b.energyKwh - a.energyKwh)
    .slice(0, 12);
}

export function buildDistributionHistogram(records = [], binCount = 8) {
  const values = records.map((r) => r.energyKwh).filter((v) => v !== null && Number.isFinite(v));
  if (values.length < 2) return [];

  const min = Math.min(...values);
  const max = Math.max(...values);
  if (min === max) {
    return [{ range: `${min.toFixed(1)}`, count: values.length }];
  }

  const step = (max - min) / binCount;
  const bins = Array.from({ length: binCount }, (_, idx) => {
    const start = min + idx * step;
    const end = idx === binCount - 1 ? max : start + step;
    return {
      start,
      end,
      range: `${start.toFixed(0)}–${end.toFixed(0)}`,
      count: 0,
    };
  });

  values.forEach((v) => {
    const idx = Math.min(Math.floor((v - min) / step), binCount - 1);
    bins[idx].count += 1;
  });

  return bins.map(({ range, count }) => ({ range, count }));
}

export function buildPeakDemandPeriods(records = []) {
  return records
    .filter((r) => r.energyKwh !== null && Number.isFinite(r.energyKwh))
    .sort((a, b) => b.energyKwh - a.energyKwh)
    .slice(0, 10)
    .map((r) => ({
      label: r.timestamp ? r.timestamp.slice(5, 16).replace('T', ' ') : `Row ${r.rowIndex}`,
      peakKwh: r.energyKwh,
      equipment: r.equipment || '—',
      productionOutput: r.productionOutput,
    }));
}

export function buildProductionScatter(records = []) {
  return records
    .filter((r) => r.energyKwh !== null && r.productionOutput !== null && Number.isFinite(r.energyKwh) && Number.isFinite(r.productionOutput))
    .slice(0, 300)
    .map((r) => ({
      productionOutput: r.productionOutput,
      energyKwh: r.energyKwh,
      label: r.timestamp ? r.timestamp.slice(0, 16).replace('T', ' ') : `Row ${r.rowIndex}`,
    }));
}

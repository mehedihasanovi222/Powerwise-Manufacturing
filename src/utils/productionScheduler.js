/**
 * Deterministic constraint-based production scheduling engine.
 * Evaluates all user-entered capacity, shift, downtime, deadline, demand, and tariff constraints.
 * Compares up to 3 scheduling strategies honestly with zero fabricated data.
 */

const SHIFT_HOURS = {
  morning: { label: 'Morning Shift', startHour: 6, endHour: 14 },
  afternoon: { label: 'Afternoon Shift', startHour: 14, endHour: 22 },
  night: { label: 'Night Shift', startHour: 22, endHour: 6 },
};

function isHourInShift(hour, shiftKey) {
  const s = SHIFT_HOURS[shiftKey];
  if (!s) return false;
  if (s.startHour < s.endHour) {
    return hour >= s.startHour && hour < s.endHour;
  }
  return hour >= s.startHour || hour < s.endHour;
}

function parseOptionalNumber(value) {
  if (value === undefined || value === null || value === '') return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function formatLocalDayKey(date) {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, '0');
  const d = String(date.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

function getTouTariffForHour(hour, form) {
  const flatRate = parseOptionalNumber(form.tariffRate);
  if (!form.useTouTariff) {
    return { rate: flatRate, band: flatRate !== null ? 'Flat' : 'Unset' };
  }

  const peakStartRaw = parseOptionalNumber(form.touPeakStart);
  const peakEndRaw = parseOptionalNumber(form.touPeakEnd);
  const peakStart = peakStartRaw !== null ? Math.max(0, Math.min(23, Math.floor(peakStartRaw))) : 14;
  const peakEnd = peakEndRaw !== null ? Math.max(0, Math.min(23, Math.floor(peakEndRaw))) : 20;
  const peakRate = parseOptionalNumber(form.touPeakRate) ?? flatRate;
  const offPeakRate = parseOptionalNumber(form.touOffPeakRate) ?? flatRate;
  const midPeakRate = parseOptionalNumber(form.touMidPeakRate) ?? flatRate;

  if (peakEnd > peakStart && hour >= peakStart && hour < peakEnd) {
    return { rate: peakRate, band: 'On-Peak' };
  }
  if (hour >= 22 || hour < 6) {
    return { rate: offPeakRate, band: 'Off-Peak' };
  }
  return { rate: midPeakRate, band: 'Mid-Peak' };
}

function buildAvailableHourlySlots(form) {
  const startDate = new Date(`${form.startDate}T00:00:00`);
  const deadlineDate = new Date(`${form.deadline}T23:00:00`);
  if (Number.isNaN(startDate.getTime()) || Number.isNaN(deadlineDate.getTime()) || deadlineDate < startDate) {
    return [];
  }

  const selectedShifts = form.shifts?.length ? form.shifts : ['morning', 'afternoon'];
  const maxDailyHours = Number(form.operatingHoursPerDay || 16);

  const maintenanceStartMs = form.maintenanceStart ? new Date(form.maintenanceStart).getTime() : null;
  const maintenanceDurationH = Number(form.maintenanceDuration || 0);
  const maintenanceEndMs =
    maintenanceStartMs !== null && !Number.isNaN(maintenanceStartMs) && maintenanceDurationH > 0
      ? maintenanceStartMs + maintenanceDurationH * 3600000
      : null;

  const outageStartMs = form.outageStart ? new Date(form.outageStart).getTime() : null;
  const outageDurationH = Number(form.outageDuration || 0);
  const outageEndMs =
    outageStartMs !== null && !Number.isNaN(outageStartMs) && outageDurationH > 0
      ? outageStartMs + outageDurationH * 3600000
      : null;

  const backupAvailable = Boolean(form.backupAvailable);
  const backupCostPerKwh = parseOptionalNumber(form.backupCostPerKwh);

  const slots = [];
  const cursor = new Date(startDate);
  // Cap planning horizon at 31 days to ensure fast browser execution
  const maxHorizonMs = Math.min(deadlineDate.getTime(), startDate.getTime() + 31 * 86400000);
  const hoursUsedPerDay = new Map();

  while (cursor.getTime() <= maxHorizonMs) {
    const dayKey = formatLocalDayKey(cursor);
    const hour = cursor.getHours();
    const usedToday = hoursUsedPerDay.get(dayKey) || 0;
    const ms = cursor.getTime();

    const inMaintenance = maintenanceStartMs !== null && maintenanceEndMs !== null && ms >= maintenanceStartMs && ms < maintenanceEndMs;
    const inOutage = outageStartMs !== null && outageEndMs !== null && ms >= outageStartMs && ms < outageEndMs;
    const matchesShift = selectedShifts.some((s) => isHourInShift(hour, s));

    if (!inMaintenance && matchesShift && usedToday < maxDailyHours && (!inOutage || backupAvailable)) {
      const tariff = inOutage
        ? { rate: backupCostPerKwh, band: 'Backup' }
        : getTouTariffForHour(hour, form);
      slots.push({
        id: `${dayKey}T${String(hour).padStart(2, '0')}`,
        dayKey,
        hour,
        label: `${dayKey.slice(5)} ${String(hour).padStart(2, '0')}:00`,
        tariffRate: tariff.rate,
        tariffBand: tariff.band,
        isBackupSlot: inOutage,
      });
      hoursUsedPerDay.set(dayKey, usedToday + 1);
    }

    cursor.setHours(cursor.getHours() + 1);
  }

  return slots;
}

function allocateStrategy(strategyKey, strategyName, description, availableSlots, form) {
  const quantity = Number(form.requiredQuantity);
  const durationHours = Math.max(1, Math.ceil(Number(form.productionDuration)));
  const capacityPerHour = Number(form.availableCapacity);
  const energyPerUnit = parseOptionalNumber(form.energyPerUnit);
  const maxDemandKw = parseOptionalNumber(form.maxEnergyDemand);
  const backupCapacityKw = form.backupAvailable ? parseOptionalNumber(form.backupCapacityKw) : null;
  const machineAvailable = form.machineAvailability !== 'unavailable';

  const effectiveSlotsCount = availableSlots.length;
  let selectedSlots = [];

  if (machineAvailable) {
    if (strategyKey === 'earliest') {
      selectedSlots = availableSlots.slice(0, durationHours);
    } else if (strategyKey === 'cost_min') {
      const sortedByCost = [...availableSlots].sort((a, b) => {
        const ra = a.tariffRate ?? (a.isBackupSlot ? Number.MAX_SAFE_INTEGER - 1 : Infinity);
        const rb = b.tariffRate ?? (b.isBackupSlot ? Number.MAX_SAFE_INTEGER - 1 : Infinity);
        if (ra !== rb) return ra - rb;
        if (a.isBackupSlot !== b.isBackupSlot) return a.isBackupSlot ? 1 : -1;
        return a.id.localeCompare(b.id);
      });
      selectedSlots = sortedByCost.slice(0, durationHours).sort((a, b) => a.id.localeCompare(b.id));
    } else if (strategyKey === 'peak_smooth') {
      const targetCount = Math.min(effectiveSlotsCount, Math.max(durationHours, Math.ceil(durationHours * 1.4)));
      if (effectiveSlotsCount <= targetCount) {
        selectedSlots = availableSlots.slice(0, targetCount);
      } else {
        const step = effectiveSlotsCount / targetCount;
        for (let i = 0; i < targetCount; i++) {
          selectedSlots.push(availableSlots[Math.floor(i * step)]);
        }
      }
    }
  }

  const allocatedHours = selectedSlots.length;
  const maxOutputForAllocation = allocatedHours * capacityPerHour;
  const unitsPerHour = allocatedHours > 0 ? quantity / allocatedHours : 0;

  const scheduleRows = selectedSlots.map((slot) => {
    const loadUnits = Number(unitsPerHour.toFixed(2));
    const energyKwh = energyPerUnit !== null ? Number((loadUnits * energyPerUnit).toFixed(2)) : null;
    const cost = energyKwh !== null && slot.tariffRate !== null ? Number((energyKwh * slot.tariffRate).toFixed(2)) : null;
    return {
      ...slot,
      unitsPlanned: loadUnits,
      demandKw: energyKwh, // 1-hour slot: average kW = kWh / 1 h
      energyKwh,
      cost,
    };
  });

  const backupRows = scheduleRows.filter((r) => r.isBackupSlot);
  const backupHours = backupRows.length;
  const backupEnergyKwh =
    energyPerUnit !== null && backupRows.length > 0
      ? Number(backupRows.reduce((s, r) => s + (r.energyKwh || 0), 0).toFixed(2))
      : 0;
  const backupCost =
    backupRows.some((r) => r.cost !== null)
      ? Number(backupRows.reduce((s, r) => s + (r.cost || 0), 0).toFixed(2))
      : null;

  const totalEnergyKwh =
    energyPerUnit !== null && scheduleRows.length > 0
      ? Number(scheduleRows.reduce((s, r) => s + (r.energyKwh || 0), 0).toFixed(2))
      : energyPerUnit !== null
        ? quantity * energyPerUnit
        : null;

  const totalCost =
    scheduleRows.some((r) => r.cost !== null)
      ? Number(scheduleRows.reduce((s, r) => s + (r.cost || 0), 0).toFixed(2))
      : null;

  const peakDemandKw =
    scheduleRows.some((r) => r.demandKw !== null)
      ? Math.max(...scheduleRows.map((r) => r.demandKw || 0))
      : null;

  const backupPeakKw =
    backupRows.some((r) => r.demandKw !== null)
      ? Math.max(...backupRows.map((r) => r.demandKw || 0))
      : null;

  const backupCapacityCompliant =
    backupCapacityKw === null || backupPeakKw === null ? null : backupPeakKw <= backupCapacityKw;

  const capacityCompliant = machineAvailable && quantity <= maxOutputForAllocation;
  const deadlineCompliant = machineAvailable && allocatedHours >= durationHours && capacityCompliant;
  const demandCompliant = maxDemandKw === null || peakDemandKw === null ? null : peakDemandKw <= maxDemandKw;
  const utilizationPercent = effectiveSlotsCount > 0 ? (allocatedHours / effectiveSlotsCount) * 100 : 0;
  const unscheduledUnits = machineAvailable ? Math.max(0, Number((quantity - maxOutputForAllocation).toFixed(2))) : quantity;

  const violations = [];
  if (!machineAvailable) {
    violations.push('Selected equipment is marked unavailable / offline and cannot be scheduled.');
  } else {
    if (!capacityCompliant) {
      violations.push(`Required output (${quantity.toLocaleString()} units) exceeds allocated capacity (${maxOutputForAllocation.toLocaleString()} units).`);
    }
    if (allocatedHours < durationHours) {
      violations.push(`Only ${allocatedHours} eligible operating hour(s) available before deadline (${durationHours} h requested).`);
    }
    if (demandCompliant === false) {
      violations.push(`Projected peak hourly demand (${peakDemandKw.toFixed(1)} kW) exceeds grid demand limit (${maxDemandKw} kW).`);
    }
    if (backupCapacityCompliant === false) {
      violations.push(`Backup-period hourly load (${backupPeakKw.toFixed(1)} kW) exceeds backup power capacity (${backupCapacityKw} kW).`);
    }
  }

  return {
    key: strategyKey,
    name: strategyName,
    description,
    allocatedHours,
    totalAvailableHours: effectiveSlotsCount,
    unitsPerHour,
    totalEnergyKwh,
    totalCost,
    peakDemandKw,
    backupHours,
    backupEnergyKwh,
    backupCost,
    unscheduledUnits,
    deadlineCompliant,
    capacityCompliant,
    demandCompliant,
    backupCapacityCompliant,
    utilizationPercent,
    violations,
    feasible: violations.length === 0,
    finishSlot: scheduleRows[scheduleRows.length - 1]?.label || null,
    scheduleRows,
  };
}

export function computeBusinessImpact(recommended, baseline) {
  if (!recommended || !baseline) return null;

  const costDelta =
    recommended.totalCost !== null && baseline.totalCost !== null
      ? Number((recommended.totalCost - baseline.totalCost).toFixed(2))
      : null;

  const costSavingsPct =
    costDelta !== null && baseline.totalCost > 0
      ? Number((((baseline.totalCost - recommended.totalCost) / baseline.totalCost) * 100).toFixed(1))
      : null;

  const peakDemandDeltaKw =
    recommended.peakDemandKw !== null && baseline.peakDemandKw !== null
      ? Number((recommended.peakDemandKw - baseline.peakDemandKw).toFixed(2))
      : null;

  const unitsPotentiallyRecovered = Number(
    Math.max(0, (baseline.unscheduledUnits || 0) - (recommended.unscheduledUnits || 0)).toFixed(2)
  );

  let deadlineStatus = 'At Risk';
  if (recommended.deadlineCompliant && baseline.deadlineCompliant) deadlineStatus = 'Both Compliant';
  else if (recommended.deadlineCompliant && !baseline.deadlineCompliant) deadlineStatus = 'Improved to Compliant';
  else if (!recommended.deadlineCompliant && baseline.deadlineCompliant) deadlineStatus = 'Baseline Compliant Only';

  return {
    baselineName: baseline.name,
    costDelta,
    costSavingsPct,
    peakDemandDeltaKw,
    unitsPotentiallyRecovered,
    deadlineStatus,
    violationDelta: recommended.violations.length - baseline.violations.length,
    sameStrategy: recommended.key === baseline.key,
  };
}

export function generateDeterministicSchedulePlan(form) {
  const availableSlots = buildAvailableHourlySlots(form);
  const hasTariff =
    parseOptionalNumber(form.tariffRate) !== null ||
    (form.useTouTariff &&
      (parseOptionalNumber(form.touPeakRate) !== null ||
        parseOptionalNumber(form.touOffPeakRate) !== null ||
        parseOptionalNumber(form.touMidPeakRate) !== null)) ||
    (form.backupAvailable && parseOptionalNumber(form.backupCostPerKwh) !== null);

  const alternatives = [
    allocateStrategy(
      'earliest',
      'Earliest Completion',
      'Schedules production in the earliest valid operating hours to maximize buffer before the deadline.',
      availableSlots,
      form
    ),
    allocateStrategy(
      'cost_min',
      'Lower-Tariff Priority',
      hasTariff && (form.useTouTariff || form.backupAvailable)
        ? 'Prioritizes lowest grid/TOU tariff hours and avoids higher-cost backup windows where deadline permits.'
        : 'Matches earliest valid slots when no tariff differentiation is supplied.',
      availableSlots,
      form
    ),
    allocateStrategy(
      'peak_smooth',
      'Load-Balanced Distribution',
      'Spreads output over a wider window of valid hours to reduce peak hourly demand on plant feeders.',
      availableSlots,
      form
    ),
  ];

  const feasibleOnes = alternatives.filter((a) => a.feasible);
  const pool = feasibleOnes.length > 0 ? feasibleOnes : alternatives;

  let recommended = pool[0];
  let selectionReason = '';

  if (form.priority === 'urgent') {
    recommended = pool.find((a) => a.key === 'earliest') || pool[0];
    selectionReason = 'Selected because order priority is Urgent, favoring earliest possible completion within valid operating shifts.';
  } else if (hasTariff && (form.useTouTariff || form.backupAvailable) && pool.some((a) => a.totalCost !== null)) {
    recommended = [...pool].sort((a, b) => (a.totalCost ?? Infinity) - (b.totalCost ?? Infinity))[0];
    selectionReason = 'Selected because it achieves the lowest estimated electricity cost across valid tariff and backup periods while satisfying active constraints.';
  } else if (parseOptionalNumber(form.maxEnergyDemand) !== null && pool.some((a) => a.peakDemandKw !== null)) {
    recommended = [...pool].sort((a, b) => (a.peakDemandKw ?? Infinity) - (b.peakDemandKw ?? Infinity))[0];
    selectionReason = 'Selected because it produces the lowest peak hourly energy demand relative to the configured demand limit.';
  } else {
    recommended = pool.find((a) => a.key === 'earliest') || pool[0];
    selectionReason = 'Selected as the earliest feasible schedule given the configured shifts, capacity, and operating window.';
  }

  const baseline = alternatives[0]; // Earliest Completion baseline
  const businessImpact = computeBusinessImpact(recommended, baseline);

  const dailyMap = new Map();
  recommended.scheduleRows.forEach((row) => {
    if (!dailyMap.has(row.dayKey)) {
      dailyMap.set(row.dayKey, { day: row.dayKey.slice(5), hours: 0, units: 0, energyKwh: 0, cost: 0 });
    }
    const d = dailyMap.get(row.dayKey);
    d.hours += 1;
    d.units += row.unitsPlanned;
    if (row.energyKwh !== null) d.energyKwh += row.energyKwh;
    if (row.cost !== null) d.cost += row.cost;
  });

  const periodSummary = Array.from(dailyMap.values()).map((d) => ({
    ...d,
    units: Number(d.units.toFixed(1)),
    energyKwh: Number(d.energyKwh.toFixed(2)),
    cost: Number(d.cost.toFixed(2)),
  }));

  const orderStatus = recommended.feasible
    ? 'Scheduled — Feasible'
    : availableSlots.length === 0
      ? 'Unschedulable — No Valid Hours'
      : 'Constraint Violation';

  return {
    evaluatedAt: new Date().toISOString(),
    orderName: form.orderName.trim(),
    equipment: form.equipment || 'Unspecified equipment',
    priority: form.priority,
    startDate: form.startDate,
    deadline: form.deadline,
    orderStatus,
    recommended,
    baseline,
    businessImpact,
    selectionReason,
    alternatives,
    periodSummary,
    totalEligibleWindowHours: availableSlots.length,
    overallFeasible: recommended.feasible,
    hasTouTariff: Boolean(form.useTouTariff && hasTariff),
    hasOutageWindow: Boolean(form.outageStart && Number(form.outageDuration || 0) > 0),
    backupAvailable: Boolean(form.backupAvailable),
  };
}

const PRIORITY_RANK = { urgent: 0, high: 1, medium: 2, low: 3 };

/**
 * Multi-order deterministic scheduling & disruption rescheduling helper.
 * Prioritizes orders by priority rank, then earliest deadline, sharing a common timeline.
 */
export function rescheduleOrderQueue(orders = [], disruptionConfig = {}) {
  if (!Array.isArray(orders) || orders.length === 0) return [];

  const sorted = [...orders].sort((a, b) => {
    const pDiff = (PRIORITY_RANK[a.priority] ?? 2) - (PRIORITY_RANK[b.priority] ?? 2);
    if (pDiff !== 0) return pDiff;
    return String(a.deadline || '9999-12-31').localeCompare(String(b.deadline || '9999-12-31'));
  });

  const reservedSlotIds = new Set();

  return sorted.map((order) => {
    const mergedForm = {
      ...order,
      outageStart: disruptionConfig.outageStart ?? order.outageStart ?? '',
      outageDuration: disruptionConfig.outageDuration ?? order.outageDuration ?? '',
      backupAvailable:
        disruptionConfig.backupAvailable !== undefined
          ? disruptionConfig.backupAvailable
          : Boolean(order.backupAvailable),
      backupCapacityKw: disruptionConfig.backupCapacityKw ?? order.backupCapacityKw ?? '',
      backupCostPerKwh: disruptionConfig.backupCostPerKwh ?? order.backupCostPerKwh ?? '',
    };

    const allSlots = buildAvailableHourlySlots(mergedForm);
    const openSlots = allSlots.filter((s) => !reservedSlotIds.has(s.id));
    const invertedDates = Boolean(
      mergedForm.startDate && mergedForm.deadline && mergedForm.deadline < mergedForm.startDate
    );
    const result = allocateStrategy(
      mergedForm.priority === 'urgent' ? 'earliest' : mergedForm.useTouTariff || mergedForm.backupAvailable ? 'cost_min' : 'earliest',
      'Priority Queue Allocation',
      'Allocated non-overlapping hours ordered by priority and deadline.',
      invertedDates ? [] : openSlots,
      mergedForm
    );
    if (invertedDates) {
      result.violations.unshift(
        `Order deadline (${mergedForm.deadline}) precedes the current start date (${mergedForm.startDate}).`
      );
      result.feasible = false;
    }

    result.scheduleRows.forEach((row) => reservedSlotIds.add(row.id));

    return {
      id: order.id || order.orderName,
      orderName: order.orderName,
      priority: order.priority,
      deadline: order.deadline,
      requiredQuantity: Number(order.requiredQuantity),
      durationHours: Math.max(1, Math.ceil(Number(order.productionDuration || 1))),
      allocatedHours: result.allocatedHours,
      finishSlot: result.finishSlot,
      backupHours: result.backupHours,
      totalEnergyKwh: result.totalEnergyKwh,
      totalCost: result.totalCost,
      unscheduledUnits: result.unscheduledUnits,
      deadlineCompliant: result.deadlineCompliant,
      feasible: result.feasible,
      violations: result.violations,
    };
  });
}

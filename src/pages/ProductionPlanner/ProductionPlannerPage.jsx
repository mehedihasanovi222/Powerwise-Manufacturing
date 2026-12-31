import { useState } from 'react';
import { useOutletContext } from 'react-router-dom';
import {
  ResponsiveContainer,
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
  CalendarClock,
  RotateCcw,
  CheckCircle2,
  AlertTriangle,
  Calculator,
  Plus,
  Trash2,
  Download,
  ArrowDownToLine,
  Zap,
} from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';
import { useAuth } from '../../context/AuthContext.jsx';
import { useDocumentTitle } from '../../hooks/useDocumentTitle.js';
import { productionService } from '../../services/productionService.js';
import { isAuthenticatedApiReady } from '../../services/api.js';
import { validateProductionPlan } from '../../utils/validators.js';
import {
  generateDeterministicSchedulePlan,
  rescheduleOrderQueue,
} from '../../utils/productionScheduler.js';
import { downloadCsv } from '../../utils/exportUtils.js';
import { formatNumber, formatEnergyValue, toInputDate } from '../../utils/formatters.js';
import { PageHeader } from '../../components/common/PageHeader.jsx';
import { EmptyState } from '../../components/common/EmptyState.jsx';
import { ExportControls } from '../../components/common/ExportControls.jsx';
import { ChartContainer } from '../../components/charts/ChartContainer.jsx';
import { FormField } from '../../components/forms/FormField.jsx';
import { SelectField } from '../../components/forms/SelectField.jsx';
import { AdvisorInsightCard } from '../../components/advisor/AdvisorInsightCard.jsx';

function safeScheduleDecimal(value, decimals = 4, { nonNegative = false, absLimit = 999999999 } = {}) {
  if (value === null || value === undefined || value === '') return null;
  const num = Number(value);
  if (!Number.isFinite(num) || Math.abs(num) > absLimit) return null;
  const clamped = nonNegative ? Math.max(0, num) : num;
  return Number(clamped.toFixed(decimals));
}

const todayStr = toInputDate(new Date());
const defaultDeadlineStr = toInputDate(new Date(Date.now() + 3 * 86400000));

const INITIAL_FORM = {
  orderName: '',
  requiredQuantity: '',
  startDate: todayStr,
  deadline: defaultDeadlineStr,
  productionDuration: '',
  priority: 'medium',
  availableCapacity: '',
  equipment: '',
  machineAvailability: 'available',
  operatingHoursPerDay: '16',
  maintenanceStart: '',
  maintenanceDuration: '',
  outageStart: '',
  outageDuration: '',
  backupAvailable: false,
  backupCapacityKw: '',
  backupCostPerKwh: '',
  energyPerUnit: '',
  maxEnergyDemand: '',
  tariffRate: '',
  useTouTariff: false,
  touOffPeakRate: '',
  touMidPeakRate: '',
  touPeakRate: '',
  touPeakStart: '14',
  touPeakEnd: '20',
  shifts: ['morning', 'afternoon'],
};

const SHIFT_OPTIONS = [
  { key: 'morning', label: 'Morning (06:00–14:00)' },
  { key: 'afternoon', label: 'Afternoon (14:00–22:00)' },
  { key: 'night', label: 'Night (22:00–06:00)' },
];

export function ProductionPlannerPage() {
  useDocumentTitle('Production Planner');
  const {
    activeDataset,
    activeSummary,
    activeFilterOptions,
    forecastResult,
    preferences,
    addProductionEvaluation,
    setLatestScheduleRunId,
    pushToast,
  } = useAppContext();
  const { isAuthenticated, activeOrganizationId, activeFacilityId } = useAuth();
  const outletContext = useOutletContext() || {};
  const apiReady = isAuthenticated && Boolean(activeOrganizationId) && isAuthenticatedApiReady();
  const unit = preferences.workspace.energyUnit;
  const workspaceDemandLimit = preferences.workspace.demandLimitKw;

  const [form, setForm] = useState(INITIAL_FORM);
  const [errors, setErrors] = useState({});
  const [plan, setPlan] = useState(null);
  const [selectedStrategyKey, setSelectedStrategyKey] = useState(null);
  const [queuedOrders, setQueuedOrders] = useState([]);
  const [queueSchedule, setQueueSchedule] = useState([]);
  const [evaluating, setEvaluating] = useState(false);

  const handleChange = (field) => (e) => {
    const val = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
    setForm((prev) => ({ ...prev, [field]: val }));
    if (errors[field]) setErrors((prev) => ({ ...prev, [field]: undefined }));
  };

  const toggleShift = (shiftKey) => {
    setForm((prev) => {
      const exists = prev.shifts.includes(shiftKey);
      const next = exists ? prev.shifts.filter((s) => s !== shiftKey) : [...prev.shifts, shiftKey];
      return { ...prev, shifts: next };
    });
    if (errors.shifts) setErrors((prev) => ({ ...prev, shifts: undefined }));
  };

  const handleGenerate = async (e) => {
    e.preventDefault();
    if (evaluating) return;
    const validationErrors = validateProductionPlan(form);
    setErrors(validationErrors);
    if (Object.keys(validationErrors).length > 0) return;

    const result = generateDeterministicSchedulePlan(form);
    const matchingDatasetId =
      activeDataset?.backendId &&
      (!activeDataset.backendFacilityId || activeDataset.backendFacilityId === activeFacilityId)
        ? activeDataset.backendId
        : null;
    const matchingForecastRunId =
      forecastResult?.forecastRunId &&
      (!forecastResult.backendFacilityId || forecastResult.backendFacilityId === activeFacilityId)
        ? forecastResult.forecastRunId
        : null;

    let finalPlan = {
      ...result,
      scheduleRunId: null,
      backendFacilityId: activeFacilityId || null,
      backendDatasetId: matchingDatasetId,
    };

    if (apiReady && activeFacilityId) {
      setEvaluating(true);
      try {
        const alternativesPayload = result.alternatives.map((alt) => ({
          strategy_key: alt.key,
          label: String(alt.name || alt.key).slice(0, 120),
          is_recommended: alt.key === result.recommended.key,
          is_feasible: Boolean(alt.feasible),
          meets_deadline: Boolean(alt.deadlineCompliant),
          deadline_risk_level: alt.deadlineCompliant
            ? 'low'
            : alt.unscheduledUnits > 0
              ? 'high'
              : 'medium',
          estimated_energy_kwh: safeScheduleDecimal(alt.totalEnergyKwh, 4, { nonNegative: true }),
          estimated_peak_kw: safeScheduleDecimal(alt.peakDemandKw, 4, { nonNegative: true }),
          estimated_total_cost: safeScheduleDecimal(alt.totalCost, 4, { nonNegative: true }),
          currency_code: 'USD',
          rationale: alt.description || null,
          metrics_json: {
            allocated_hours: alt.allocatedHours,
            total_available_hours: alt.totalAvailableHours,
            utilization_percent: safeScheduleDecimal(alt.utilizationPercent, 2, { nonNegative: true }),
            backup_hours: alt.backupHours,
            backup_energy_kwh: safeScheduleDecimal(alt.backupEnergyKwh, 4, { nonNegative: true }),
            backup_cost: safeScheduleDecimal(alt.backupCost, 4, { nonNegative: true }),
            unscheduled_units: safeScheduleDecimal(alt.unscheduledUnits, 2, { nonNegative: true }),
            violations: alt.violations,
          },
        }));

        const energyDelta =
          result.recommended.totalEnergyKwh !== null &&
          result.baseline.totalEnergyKwh !== null
            ? safeScheduleDecimal(result.recommended.totalEnergyKwh - result.baseline.totalEnergyKwh, 4)
            : null;

        const impactPayload =
          result.businessImpact &&
          !result.businessImpact.sameStrategy &&
          result.baseline.key !== result.recommended.key
            ? [
                {
                  baseline_strategy_key: result.baseline.key,
                  recommended_strategy_key: result.recommended.key,
                  baseline_label: String(result.baseline.name).slice(0, 120),
                  recommended_label: String(result.recommended.name).slice(0, 120),
                  currency_code: 'USD',
                  estimated_cost_delta: safeScheduleDecimal(result.businessImpact.costDelta, 4),
                  estimated_cost_delta_pct: safeScheduleDecimal(
                    result.businessImpact.costSavingsPct !== null
                      ? -result.businessImpact.costSavingsPct
                      : null,
                    4,
                    { absLimit: 9999 }
                  ),
                  estimated_peak_kw_delta: safeScheduleDecimal(result.businessImpact.peakDemandDeltaKw, 4),
                  estimated_energy_kwh_delta: energyDelta,
                  is_realized_actual: false,
                  estimation_method: 'deterministic_schedule_comparison',
                  assumptions_json: {
                    deadline_status: result.businessImpact.deadlineStatus,
                    units_potentially_recovered: result.businessImpact.unitsPotentiallyRecovered,
                    violation_delta: result.businessImpact.violationDelta,
                  },
                },
              ]
            : undefined;

        const savedRun = await productionService.createScheduleRun({
          facility_id: activeFacilityId,
          ...(matchingDatasetId ? { source_dataset_id: matchingDatasetId } : {}),
          ...(matchingForecastRunId ? { forecast_run_id: matchingForecastRunId } : {}),
          name: String(result.orderName || 'Production Schedule').slice(0, 200),
          mode: 'single_order',
          status: 'completed',
          engine_version: 'js-stage3',
          recommended_strategy_key: result.recommended.key,
          inputs_snapshot_json: {
            order_name: result.orderName,
            required_quantity: form.requiredQuantity,
            start_date: form.startDate,
            deadline: form.deadline,
            production_duration_hours: form.productionDuration,
            priority: form.priority,
            equipment: form.equipment || null,
            operating_hours_per_day: form.operatingHoursPerDay,
            shifts: form.shifts,
            use_tou_tariff: Boolean(form.useTouTariff),
            backup_available: Boolean(form.backupAvailable),
          },
          alternatives: alternativesPayload,
          ...(impactPayload ? { impact_comparisons: impactPayload } : {}),
        });

        finalPlan = {
          ...finalPlan,
          scheduleRunId: savedRun?.id || null,
          backendFacilityId: savedRun?.facility_id || activeFacilityId,
          backendDatasetId: savedRun?.source_dataset_id || matchingDatasetId,
        };
        if (savedRun?.id && setLatestScheduleRunId) {
          setLatestScheduleRunId(savedRun.id);
        }
      } catch (err) {
        pushToast(
          `Schedule evaluated locally, but could not be saved to backend: ${err?.message || 'Unknown error'}`,
          'warning'
        );
      } finally {
        setEvaluating(false);
      }
    }

    setPlan(finalPlan);
    setSelectedStrategyKey(finalPlan.recommended.key);
    addProductionEvaluation(finalPlan);
    pushToast(
      finalPlan.scheduleRunId
        ? `Evaluated and saved ${finalPlan.alternatives.length} schedule alternatives for ${finalPlan.orderName}.`
        : `Evaluated ${finalPlan.alternatives.length} schedule alternatives for ${finalPlan.orderName}.`,
      'success'
    );
  };

  const handleReset = () => {
    setForm(INITIAL_FORM);
    setErrors({});
    setPlan(null);
    setSelectedStrategyKey(null);
  };

  const hasPrefillValues = Boolean(
    (activeSummary?.energyPerUnitKwh !== null && activeSummary?.energyPerUnitKwh !== undefined) ||
      (workspaceDemandLimit !== undefined && workspaceDemandLimit !== '') ||
      (activeSummary?.peakDemandKw !== null && activeSummary?.peakDemandKw !== undefined) ||
      (activeSummary?.avgTariffRate !== null && activeSummary?.avgTariffRate !== undefined)
  );

  const handleLoadDatasetDefaults = () => {
    const updates = {};
    const appliedLabels = [];
    if (activeSummary?.energyPerUnitKwh !== null && activeSummary?.energyPerUnitKwh !== undefined) {
      updates.energyPerUnit = Number(activeSummary.energyPerUnitKwh.toFixed(4)).toString();
      appliedLabels.push('energy per unit');
    }
    if (workspaceDemandLimit !== undefined && workspaceDemandLimit !== '') {
      updates.maxEnergyDemand = String(workspaceDemandLimit);
      appliedLabels.push('contracted demand limit');
    } else if (activeSummary?.peakDemandKw !== null && activeSummary?.peakDemandKw !== undefined) {
      updates.maxEnergyDemand = Number(activeSummary.peakDemandKw.toFixed(2)).toString();
      appliedLabels.push('observed peak demand');
    }
    if (activeSummary?.avgTariffRate !== null && activeSummary?.avgTariffRate !== undefined) {
      updates.tariffRate = Number(activeSummary.avgTariffRate.toFixed(4)).toString();
      appliedLabels.push('observed mean tariff rate');
    }
    if (appliedLabels.length === 0) return;
    setForm((prev) => ({ ...prev, ...updates }));
    setErrors((prev) => ({
      ...prev,
      energyPerUnit: updates.energyPerUnit ? undefined : prev.energyPerUnit,
      maxEnergyDemand: updates.maxEnergyDemand ? undefined : prev.maxEnergyDemand,
      tariffRate: updates.tariffRate ? undefined : prev.tariffRate,
    }));
    pushToast(
      `Loaded ${appliedLabels.join(', ')}. Enter Order Name, Quantity, Duration, and Capacity manually before evaluating.`,
      'info'
    );
  };

  const handleAddOrderToQueue = () => {
    const validationErrors = validateProductionPlan(form);
    const coreFields = ['orderName', 'requiredQuantity', 'productionDuration', 'startDate', 'deadline', 'availableCapacity', 'operatingHoursPerDay', 'shifts'];
    const queueErrors = {};
    coreFields.forEach((key) => {
      if (validationErrors[key]) queueErrors[key] = validationErrors[key];
    });
    if (Object.keys(queueErrors).length > 0) {
      setErrors((prev) => ({ ...prev, ...queueErrors }));
      pushToast('Complete required order fields before adding to the queue.', 'warning');
      return;
    }
    const newOrder = {
      ...form,
      id: `ord-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
      orderName: form.orderName.trim(),
    };
    setQueuedOrders((prev) => [...prev, newOrder]);
    setQueueSchedule([]);
    pushToast(`Added ${newOrder.orderName} to the scheduling queue.`, 'success');
  };

  const isOrderIncomplete = (o) =>
    !o.requiredQuantity ||
    Number(o.requiredQuantity) <= 0 ||
    !(o.durationHours ?? o.productionDuration) ||
    Number(o.durationHours ?? o.productionDuration) <= 0 ||
    !o.availableCapacity ||
    Number(o.availableCapacity) <= 0;

  const handleImportOrdersFromDataset = () => {
    const mapped = activeSummary?.mappedOrders || [];
    if (mapped.length === 0) return;
    const existingNames = new Set(queuedOrders.map((o) => o.orderName));
    const imported = mapped
      .filter((m) => !existingNames.has(m.orderId))
      .map((m, idx) => ({
        ...INITIAL_FORM,
        id: `imp-${Date.now()}-${idx}`,
        orderName: m.orderId,
        startDate: form.startDate || todayStr,
        deadline: m.deadline ? m.deadline.slice(0, 10) : form.deadline || defaultDeadlineStr,
        equipment: m.equipment || form.equipment || '',
        requiredQuantity: form.requiredQuantity || '',
        productionDuration: form.productionDuration || '',
        availableCapacity: form.availableCapacity || '',
        energyPerUnit: form.energyPerUnit || '',
        maxEnergyDemand: form.maxEnergyDemand || '',
        tariffRate: form.tariffRate || '',
        shifts: form.shifts.length ? form.shifts : ['morning', 'afternoon'],
        operatingHoursPerDay: form.operatingHoursPerDay || '16',
      }));
    if (imported.length === 0) {
      pushToast('All mapped dataset orders are already in the queue.', 'info');
      return;
    }
    setQueuedOrders((prev) => [...prev, ...imported]);
    setQueueSchedule([]);
    const missingCount = imported.filter(isOrderIncomplete).length;
    if (missingCount > 0) {
      pushToast(
        `Imported ${imported.length} order(s) from ${activeDataset?.name || 'dataset'}. ${missingCount} need positive Quantity, Duration, and Capacity entered above before rescheduling.`,
        'warning'
      );
    } else {
      pushToast(`Imported ${imported.length} order(s) from ${activeDataset?.name || 'dataset'} using current form defaults.`, 'info');
    }
  };

  const handleApplyFormDefaultsToIncomplete = () => {
    const qty = Number(form.requiredQuantity);
    const dur = Number(form.productionDuration);
    const cap = Number(form.availableCapacity);
    if (!qty || qty <= 0 || !dur || dur <= 0 || !cap || cap <= 0) {
      setErrors((prev) => ({
        ...prev,
        requiredQuantity: !qty || qty <= 0 ? 'Enter a production quantity greater than 0.' : prev.requiredQuantity,
        productionDuration: !dur || dur <= 0 ? 'Enter a production duration in hours greater than 0.' : prev.productionDuration,
        availableCapacity: !cap || cap <= 0 ? 'Enter available capacity (units/hour) greater than 0.' : prev.availableCapacity,
      }));
      pushToast('Enter positive Quantity, Duration, and Capacity in the form above first.', 'warning');
      return;
    }
    let updatedCount = 0;
    setQueuedOrders((prev) =>
      prev.map((o) => {
        if (!isOrderIncomplete(o)) return o;
        updatedCount += 1;
        return {
          ...o,
          requiredQuantity: o.requiredQuantity && Number(o.requiredQuantity) > 0 ? o.requiredQuantity : form.requiredQuantity,
          productionDuration: o.productionDuration && Number(o.productionDuration) > 0 ? o.productionDuration : form.productionDuration,
          availableCapacity: o.availableCapacity && Number(o.availableCapacity) > 0 ? o.availableCapacity : form.availableCapacity,
          energyPerUnit: o.energyPerUnit !== '' ? o.energyPerUnit : form.energyPerUnit,
          maxEnergyDemand: o.maxEnergyDemand !== '' ? o.maxEnergyDemand : form.maxEnergyDemand,
          tariffRate: o.tariffRate !== '' ? o.tariffRate : form.tariffRate,
          shifts: o.shifts?.length ? o.shifts : form.shifts,
          operatingHoursPerDay: o.operatingHoursPerDay || form.operatingHoursPerDay,
        };
      })
    );
    setQueueSchedule([]);
    if (updatedCount > 0) {
      pushToast(`Applied form defaults to ${updatedCount} incomplete queued order(s).`, 'success');
    }
  };

  const handleRemoveIncompleteOrders = () => {
    const incompleteIds = new Set(queuedOrders.filter(isOrderIncomplete).map((o) => o.id));
    if (incompleteIds.size === 0) return;
    setQueuedOrders((prev) => prev.filter((o) => !incompleteIds.has(o.id)));
    setQueueSchedule((prev) => prev.filter((s) => !incompleteIds.has(s.id)));
    pushToast(`Removed ${incompleteIds.size} incomplete order(s) from the queue.`, 'info');
  };

  const handleRemoveQueuedOrder = (orderId) => {
    setQueuedOrders((prev) => prev.filter((o) => o.id !== orderId));
    setQueueSchedule((prev) => prev.filter((s) => s.id !== orderId));
  };

  const handleRescheduleQueue = () => {
    if (queuedOrders.length === 0) return;
    const incomplete = queuedOrders.filter(isOrderIncomplete);
    if (incomplete.length > 0) {
      pushToast(`Cannot reschedule: ${incomplete.length} queued order(s) are missing positive Quantity, Duration, or Capacity. Apply form defaults or remove incomplete orders first.`, 'warning');
      return;
    }
    const results = rescheduleOrderQueue(queuedOrders, {
      outageStart: form.outageStart,
      outageDuration: form.outageDuration,
      backupAvailable: form.backupAvailable,
      backupCapacityKw: form.backupCapacityKw,
      backupCostPerKwh: form.backupCostPerKwh,
    });
    setQueueSchedule(results);
    pushToast(`Rescheduled ${results.length} queued order(s) under active disruption constraints.`, 'success');
  };

  const activeStrategy = plan
    ? plan.alternatives.find((a) => a.key === selectedStrategyKey) || plan.recommended
    : null;

  const handleExportSchedule = () => {
    if (!activeStrategy) return;
    const headers = ['period', 'supply_source', 'tariff_band', 'units_planned', 'energy_kwh', 'demand_kw', 'estimated_cost'];
    const rows = activeStrategy.scheduleRows.map((r) => ({
      period: r.label,
      supply_source: r.isBackupSlot ? 'Backup' : 'Grid',
      tariff_band: r.tariffBand,
      units_planned: r.unitsPlanned,
      energy_kwh: r.energyKwh ?? '',
      demand_kw: r.demandKw ?? '',
      estimated_cost: r.cost ?? '',
    }));
    const exported = downloadCsv(headers, rows, `powerwise_schedule_${plan.orderName}_${activeStrategy.key}`);
    if (exported) {
      pushToast(`Exported ${activeStrategy.name} schedule CSV.`, 'success');
    } else {
      pushToast('Unable to export CSV file in this browser.', 'warning');
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Production Scheduling Planner"
        description="Plan manufacturing orders using deterministic constraint-based scheduling across capacity, shifts, maintenance windows, peak demand limits, and electricity tariffs."
        actions={
          <ExportControls
            onExportCsv={handleExportSchedule}
            csvLabel="Export Schedule CSV"
            csvDisabled={!activeStrategy || activeStrategy.scheduleRows.length === 0}
            disabledTitle="Generate a production schedule first"
          />
        }
      />

      {/* Planning Inputs Form */}
      <form
        onSubmit={handleGenerate}
        noValidate
        className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-6"
        aria-label="Production scheduling configuration"
      >
        {/* Cross-Module Context & Prefill */}
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 p-3.5 bg-pw-subtle/60 border border-pw-border rounded-md">
          <div className="space-y-1 text-xs text-pw-ink-secondary">
            <p className="font-semibold text-pw-ink">Active Context &amp; Planning Reference</p>
            <div className="flex flex-wrap gap-x-5 gap-y-1 font-mono text-[11px] tabular-nums">
              <span>
                Intensity:{' '}
                <strong className="text-pw-ink">
                  {activeSummary?.energyPerUnitKwh !== null && activeSummary?.energyPerUnitKwh !== undefined
                    ? `${formatNumber(activeSummary.energyPerUnitKwh, 3)} kWh/unit`
                    : '—'}
                </strong>
              </span>
              <span>
                Peak Demand:{' '}
                <strong className="text-pw-ink">
                  {activeSummary?.peakDemandKw !== null && activeSummary?.peakDemandKw !== undefined
                    ? `${formatNumber(activeSummary.peakDemandKw, 2)} kW`
                    : '—'}
                </strong>
              </span>
              <span>
                Contracted Limit:{' '}
                <strong className="text-pw-ink">
                  {workspaceDemandLimit ? `${formatNumber(Number(workspaceDemandLimit), 1)} kW` : '—'}
                </strong>
              </span>
              <span>
                Avg Tariff:{' '}
                <strong className="text-pw-ink">
                  {activeSummary?.avgTariffRate !== null && activeSummary?.avgTariffRate !== undefined
                    ? `$${formatNumber(activeSummary.avgTariffRate, 3)}/kWh`
                    : '—'}
                </strong>
              </span>
              <span>
                Forecast Peak:{' '}
                <strong className="text-pw-ink">
                  {forecastResult
                    ? `${formatEnergyValue(forecastResult.peakForecastKwh, unit)} ${unit}/${forecastResult.interval}`
                    : '—'}
                </strong>
              </span>
            </div>
            <p className="text-[11px] text-pw-ink-muted">
              Dataset defaults populate only observed reference metrics (energy per unit, peak demand/limit, and mean tariff). Order Name, Quantity (units), Duration (hours), and Machine Capacity (units/hr) are not stored in interval logs and must be entered manually.
            </p>
          </div>
          <button
            type="button"
            onClick={handleLoadDatasetDefaults}
            disabled={!hasPrefillValues}
            title={
              hasPrefillValues
                ? 'Populate energy per unit, demand limit, and observed mean tariff rate from active dataset or workspace settings'
                : 'Upload a dataset with energy intensity, peak demand, or tariff rate, or configure a demand limit in Settings first'
            }
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
          >
            <ArrowDownToLine className="w-3.5 h-3.5" aria-hidden="true" />
            Load Dataset Defaults
          </button>
        </div>

        {Object.keys(errors).some((k) => errors[k]) && (
          <div className="p-3 bg-pw-danger-soft border border-pw-danger-border rounded-md text-xs text-pw-danger" role="alert">
            <p className="font-semibold">Complete the highlighted required scheduling fields before evaluating:</p>
            <p className="mt-0.5 text-pw-ink-secondary">
              {Object.values(errors).filter(Boolean).join(' ')}
            </p>
          </div>
        )}

        <div>
          <h2 className="text-sm font-display font-semibold text-pw-ink">
            Order &amp; Schedule Parameters
          </h2>
          <div className="mt-3.5 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            <FormField
              id="pp-order-name"
              label="Production Order Name"
              value={form.orderName}
              onChange={handleChange('orderName')}
              placeholder="e.g. Order A-204"
              hint="Identifier for this order or batch"
              error={errors.orderName}
              required
            />
            <FormField
              id="pp-quantity"
              label="Required Production Quantity"
              type="number"
              min="1"
              step="any"
              unit="units"
              value={form.requiredQuantity}
              onChange={handleChange('requiredQuantity')}
              hint="Total finished units required (must be > 0)"
              error={errors.requiredQuantity}
              required
            />
            <SelectField
              id="pp-priority"
              label="Production Priority"
              value={form.priority}
              onChange={handleChange('priority')}
              options={[
                { value: 'low', label: 'Low' },
                { value: 'medium', label: 'Standard' },
                { value: 'high', label: 'High' },
                { value: 'urgent', label: 'Urgent' },
              ]}
            />
            <FormField
              id="pp-start-date"
              label="Production Start Date"
              type="date"
              value={form.startDate}
              onChange={handleChange('startDate')}
              error={errors.startDate}
              required
            />
            <FormField
              id="pp-deadline"
              label="Production Deadline"
              type="date"
              value={form.deadline}
              onChange={handleChange('deadline')}
              error={errors.deadline}
              required
            />
            <FormField
              id="pp-duration"
              label="Production Duration"
              type="number"
              min="1"
              step="1"
              unit="hours"
              value={form.productionDuration}
              onChange={handleChange('productionDuration')}
              hint="Estimated run hours needed (must be > 0)"
              error={errors.productionDuration}
              required
            />
          </div>
        </div>

        <div className="pt-4 border-t border-pw-border">
          <h3 className="text-sm font-display font-semibold text-pw-ink">
            Equipment, Capacity &amp; Maintenance
          </h3>
          <div className="mt-3.5 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {activeFilterOptions.equipment.length > 0 ? (
              <SelectField
                id="pp-equipment"
                label="Machine / Equipment Selection"
                value={form.equipment}
                onChange={handleChange('equipment')}
                options={[
                  { value: '', label: 'Select equipment' },
                  ...activeFilterOptions.equipment.map((eq) => ({ value: eq, label: eq })),
                ]}
              />
            ) : (
              <FormField
                id="pp-equipment"
                label="Machine / Equipment"
                value={form.equipment}
                onChange={handleChange('equipment')}
                placeholder="e.g. Line 1 / CNC Press"
              />
            )}
            <SelectField
              id="pp-availability"
              label="Machine Availability"
              value={form.machineAvailability}
              onChange={handleChange('machineAvailability')}
              options={[
                { value: 'available', label: 'Available' },
                { value: 'limited', label: 'Limited Window' },
                { value: 'unavailable', label: 'Unavailable / Offline' },
              ]}
            />
            <FormField
              id="pp-capacity"
              label="Available Production Capacity"
              type="number"
              min="0.1"
              step="any"
              unit="units/hr"
              value={form.availableCapacity}
              onChange={handleChange('availableCapacity')}
              hint="Hourly output rate of selected machine (> 0)"
              error={errors.availableCapacity}
              required
            />
            <FormField
              id="pp-op-hours"
              label="Available Operating Hours / Day"
              type="number"
              min="1"
              max="24"
              step="1"
              unit="hrs/d"
              value={form.operatingHoursPerDay}
              onChange={handleChange('operatingHoursPerDay')}
              hint="Maximum active hours per calendar day (1–24)"
              error={errors.operatingHoursPerDay}
              required
            />
            <FormField
              id="pp-maint-start"
              label="Maintenance / Downtime Start"
              type="datetime-local"
              value={form.maintenanceStart}
              onChange={handleChange('maintenanceStart')}
              error={errors.maintenanceStart}
              hint="Optional excluded downtime window"
            />
            <FormField
              id="pp-maint-dur"
              label="Maintenance Duration"
              type="number"
              min="0"
              step="1"
              unit="hours"
              value={form.maintenanceDuration}
              onChange={handleChange('maintenanceDuration')}
              error={errors.maintenanceDuration}
            />
          </div>

          <div className="mt-4">
            <p className="text-xs font-medium text-pw-ink mb-2">
              Available Production Shifts <span className="text-pw-danger">*</span>
            </p>
            <div className="flex flex-wrap gap-4">
              {SHIFT_OPTIONS.map((shift) => (
                <label key={shift.key} className="inline-flex items-center gap-2 text-xs text-pw-ink-secondary cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={form.shifts.includes(shift.key)}
                    onChange={() => toggleShift(shift.key)}
                    className="w-4 h-4 rounded border-pw-border accent-[#1B5E42] cursor-pointer"
                  />
                  <span>{shift.label}</span>
                </label>
              ))}
            </div>
            {errors.shifts && (
              <p className="mt-1.5 text-xs text-pw-danger" role="alert">{errors.shifts}</p>
            )}
          </div>
        </div>

        <div className="pt-4 border-t border-pw-border space-y-4">
          <div>
            <h3 className="text-sm font-display font-semibold text-pw-ink flex items-center gap-1.5">
              <Zap className="w-4 h-4 text-pw-warn" aria-hidden="true" />
              Power Disruption / Outage &amp; Backup Power
            </h3>
            <p className="mt-0.5 text-xs text-pw-ink-muted">
              Optional grid outage window. When backup power is enabled, outage hours remain schedulable at the configured backup capacity and cost.
            </p>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            <FormField
              id="pp-outage-start"
              label="Grid Outage Start"
              type="datetime-local"
              value={form.outageStart}
              onChange={handleChange('outageStart')}
              error={errors.outageStart}
              hint="Optional supply disruption start"
            />
            <FormField
              id="pp-outage-duration"
              label="Outage Duration"
              type="number"
              min="0"
              step="1"
              unit="hours"
              value={form.outageDuration}
              onChange={handleChange('outageDuration')}
              error={errors.outageDuration}
              hint="Excluded unless backup is enabled"
            />
            <div className="flex items-end pb-2">
              <label className="inline-flex items-center gap-2 text-xs font-medium text-pw-ink cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={form.backupAvailable}
                  onChange={handleChange('backupAvailable')}
                  className="w-4 h-4 rounded border-pw-border accent-[#1B5E42] cursor-pointer"
                />
                <span>Backup Power Available During Outage</span>
              </label>
            </div>
          </div>
          {form.backupAvailable && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5 p-4 bg-pw-subtle/60 border border-pw-border rounded-md">
              <FormField
                id="pp-backup-cap"
                label="Backup Power Capacity"
                type="number"
                min="0.1"
                step="any"
                unit="kW"
                value={form.backupCapacityKw}
                onChange={handleChange('backupCapacityKw')}
                error={errors.backupCapacityKw}
                hint="Optional max hourly backup load"
              />
              <FormField
                id="pp-backup-cost"
                label="Backup Energy Cost"
                type="number"
                min="0"
                step="any"
                unit="$/kWh"
                value={form.backupCostPerKwh}
                onChange={handleChange('backupCostPerKwh')}
                error={errors.backupCostPerKwh}
                hint="Optional generator/battery rate"
              />
            </div>
          )}
        </div>

        <div className="pt-4 border-t border-pw-border space-y-4">
          <h3 className="text-sm font-display font-semibold text-pw-ink">
            Energy &amp; Tariff Constraints
          </h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            <FormField
              id="pp-energy-per-unit"
              label="Energy Consumption per Unit"
              type="number"
              min="0"
              step="any"
              unit="kWh/unit"
              value={form.energyPerUnit}
              onChange={handleChange('energyPerUnit')}
              error={errors.energyPerUnit}
              hint="Optional — estimates energy & hourly demand"
            />
            <FormField
              id="pp-max-demand"
              label="Maximum Energy Demand Limit"
              type="number"
              min="0.1"
              step="any"
              unit="kW"
              value={form.maxEnergyDemand}
              onChange={handleChange('maxEnergyDemand')}
              error={errors.maxEnergyDemand}
              hint="Optional hourly peak cap"
            />
            <FormField
              id="pp-tariff"
              label="Flat Electricity Tariff Rate"
              type="number"
              min="0"
              step="any"
              unit="$/kWh"
              value={form.tariffRate}
              onChange={handleChange('tariffRate')}
              error={errors.tariffRate}
              hint="Optional — estimates total cost"
            />
          </div>

          <label className="inline-flex items-center gap-2 text-xs font-medium text-pw-ink cursor-pointer select-none">
            <input
              type="checkbox"
              checked={form.useTouTariff}
              onChange={handleChange('useTouTariff')}
              className="w-4 h-4 rounded border-pw-border accent-[#1B5E42] cursor-pointer"
            />
            <span>Apply Time-of-Use (TOU) Electricity Tariff</span>
          </label>

          {form.useTouTariff && (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-3.5 p-4 bg-pw-subtle/60 border border-pw-border rounded-md">
              <FormField
                id="pp-tou-off"
                label="Off-Peak Rate"
                type="number"
                min="0"
                step="any"
                unit="$/kWh"
                value={form.touOffPeakRate}
                onChange={handleChange('touOffPeakRate')}
                error={errors.touOffPeakRate}
                hint="22:00–06:00"
              />
              <FormField
                id="pp-tou-mid"
                label="Mid-Peak Rate"
                type="number"
                min="0"
                step="any"
                unit="$/kWh"
                value={form.touMidPeakRate}
                onChange={handleChange('touMidPeakRate')}
                error={errors.touMidPeakRate}
                hint="Standard daytime"
              />
              <FormField
                id="pp-tou-peak"
                label="On-Peak Rate"
                type="number"
                min="0"
                step="any"
                unit="$/kWh"
                value={form.touPeakRate}
                onChange={handleChange('touPeakRate')}
                error={errors.touPeakRate}
              />
              <FormField
                id="pp-tou-start"
                label="On-Peak Start Hour"
                type="number"
                min="0"
                max="23"
                step="1"
                value={form.touPeakStart}
                onChange={handleChange('touPeakStart')}
                error={errors.touPeakStart}
                hint="Whole hour 0–23"
                unit="hr"
              />
              <FormField
                id="pp-tou-end"
                label="On-Peak End Hour"
                type="number"
                min="0"
                max="23"
                step="1"
                value={form.touPeakEnd}
                onChange={handleChange('touPeakEnd')}
                error={errors.touPeakEnd}
                hint="Whole hour 0–23 (after start)"
                unit="hr"
              />
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2.5 pt-1">
          <button
            type="submit"
            disabled={evaluating}
            className="inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover disabled:opacity-45 disabled:cursor-not-allowed transition-colors cursor-pointer"
          >
            <Calculator className="w-3.5 h-3.5" aria-hidden="true" />
            {evaluating
              ? 'Saving Schedule…'
              : plan
                ? 'Recalculate Schedule'
                : 'Evaluate & Compare Schedules'}
          </button>
          <button
            type="button"
            onClick={handleAddOrderToQueue}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle transition-colors cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" aria-hidden="true" />
            Add Current Order to Queue
          </button>
          <button
            type="button"
            onClick={handleReset}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle transition-colors cursor-pointer"
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            Reset Inputs
          </button>
        </div>
      </form>

      {/* Scheduling Results & Alternative Comparison */}
      <div className="space-y-5">
        {/* Recommended Summary */}
        <section className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3">
            <div>
              <p className="text-xs font-medium text-pw-accent">
                {plan ? `Recommended Schedule · ${plan.orderStatus}` : 'Recommended Schedule'}
              </p>
              <h2 className="mt-0.5 text-lg font-display font-semibold text-pw-ink">
                {plan ? `${plan.orderName} — ${plan.recommended.name}` : 'No production schedule evaluated yet'}
              </h2>
              <p className="mt-1 text-xs text-pw-ink-secondary max-w-2xl leading-relaxed">
                {plan
                  ? plan.selectionReason
                  : 'Complete the order parameters above and evaluate to inspect schedule recommendations, energy usage, cost estimates, and constraint compliance.'}
              </p>
            </div>
            <div className="text-xs font-mono text-pw-ink-muted shrink-0">
              {plan ? `Eligible window: ${plan.totalEligibleWindowHours} hr(s)` : 'Eligible window: —'}
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-3.5 text-xs">
            <div className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Estimated Energy</p>
              <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                {activeStrategy?.totalEnergyKwh !== null && activeStrategy?.totalEnergyKwh !== undefined
                  ? `${formatEnergyValue(activeStrategy.totalEnergyKwh, unit)} ${unit}`
                  : '—'}
              </p>
            </div>
            <div className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Estimated Cost</p>
              <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                {activeStrategy?.totalCost !== null && activeStrategy?.totalCost !== undefined
                  ? `$${formatNumber(activeStrategy.totalCost, 2)}`
                  : '—'}
              </p>
            </div>
            <div className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Peak Demand Impact</p>
              <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                {activeStrategy?.peakDemandKw !== null && activeStrategy?.peakDemandKw !== undefined
                  ? `${formatNumber(activeStrategy.peakDemandKw, 2)} kW`
                  : '—'}
              </p>
            </div>
            <div className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Machine Utilization</p>
              <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                {activeStrategy ? `${activeStrategy.utilizationPercent.toFixed(1)}%` : '—'}
              </p>
            </div>
            <div className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Deadline Compliance</p>
              <p className={`mt-1 font-semibold text-sm ${activeStrategy ? (activeStrategy.deadlineCompliant ? 'text-pw-accent' : 'text-pw-danger') : 'text-pw-ink-muted'}`}>
                {activeStrategy ? (activeStrategy.deadlineCompliant ? 'Compliant' : 'At Risk') : '—'}
              </p>
            </div>
          </div>

          <div className="pt-1 space-y-3">
            {activeStrategy && activeStrategy.backupHours > 0 && (
              <div className="p-3 bg-pw-warn-soft/50 border border-pw-border rounded-md text-xs text-pw-ink-secondary flex flex-wrap gap-x-5 gap-y-1">
                <span className="font-semibold text-pw-ink">Backup Power Allocation ({activeStrategy.name}):</span>
                <span className="font-mono tabular-nums">{activeStrategy.backupHours} hr(s)</span>
                <span className="font-mono tabular-nums">
                  {activeStrategy.backupEnergyKwh !== null && activeStrategy.backupEnergyKwh !== undefined
                    ? `${formatEnergyValue(activeStrategy.backupEnergyKwh, unit)} ${unit}`
                    : '—'}
                </span>
                <span className="font-mono tabular-nums">
                  Est. backup cost:{' '}
                  {activeStrategy.backupCost !== null && activeStrategy.backupCost !== undefined
                    ? `$${formatNumber(activeStrategy.backupCost, 2)}`
                    : 'Rate not supplied'}
                </span>
              </div>
            )}

            {!activeStrategy ? (
              <div className="p-3.5 bg-pw-subtle/50 border border-pw-border rounded-md text-xs text-pw-ink-muted">
                Constraint Violations: No schedule evaluated yet. Capacity, shift, maintenance, outage, backup capacity, deadline, and demand limits are checked after evaluation.
              </div>
            ) : activeStrategy.violations.length > 0 ? (
              <div className="p-3.5 bg-pw-danger-soft border border-pw-danger-border rounded-md space-y-1 text-xs">
                <p className="font-semibold text-pw-danger flex items-center gap-1.5">
                  <AlertTriangle className="w-4 h-4" aria-hidden="true" />
                  Constraint Violations ({activeStrategy.name})
                </p>
                <ul className="list-disc pl-5 text-pw-ink-secondary space-y-0.5">
                  {activeStrategy.violations.map((v, i) => (
                    <li key={i}>{v}</li>
                  ))}
                </ul>
              </div>
            ) : (
              <p className="text-xs font-medium text-pw-accent flex items-center gap-1.5">
                <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
                All evaluated constraints are satisfied by {activeStrategy.name}.
              </p>
            )}
          </div>
        </section>

        {/* Estimated Business Impact Comparison */}
        <section className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-3.5">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-display font-semibold text-pw-ink">
                Estimated Business Impact vs. Baseline
              </h2>
              <p className="text-xs text-pw-ink-muted mt-0.5">
                {plan?.businessImpact
                  ? `Comparing recommended schedule (${plan.recommended.name}) against ${plan.businessImpact.baselineName} baseline. All figures are deterministic estimates based on your inputs, not realized savings.`
                  : 'Evaluate a production order to estimate cost, peak demand, recovery, and deadline differences against the Earliest Completion baseline.'}
              </p>
            </div>
            {plan?.businessImpact?.sameStrategy && (
              <span className="text-[11px] font-medium text-pw-ink-secondary bg-pw-subtle border border-pw-border px-2.5 py-1 rounded shrink-0">
                Recommended matches baseline
              </span>
            )}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6 gap-3 text-xs">
            <div className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Est. Cost Difference</p>
              <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                {plan?.businessImpact && plan.businessImpact.costDelta !== null
                  ? `${plan.businessImpact.costDelta > 0 ? '+' : ''}$${formatNumber(plan.businessImpact.costDelta, 2)}`
                  : '—'}
              </p>
              {plan?.businessImpact && plan.businessImpact.costDelta === null && (
                <p className="text-[11px] text-pw-ink-muted mt-0.5">Needs tariff &amp; kWh/unit</p>
              )}
            </div>
            <div className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Est. Cost Savings %</p>
              <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                {plan?.businessImpact && plan.businessImpact.costSavingsPct !== null
                  ? `${formatNumber(plan.businessImpact.costSavingsPct, 1)}%`
                  : '—'}
              </p>
            </div>
            <div className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Peak Demand Delta</p>
              <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                {plan?.businessImpact && plan.businessImpact.peakDemandDeltaKw !== null
                  ? `${plan.businessImpact.peakDemandDeltaKw > 0 ? '+' : ''}${formatNumber(plan.businessImpact.peakDemandDeltaKw, 2)} kW`
                  : '—'}
              </p>
            </div>
            <div className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Units Potentially Recovered</p>
              <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                {plan?.businessImpact
                  ? `${formatNumber(plan.businessImpact.unitsPotentiallyRecovered, 1)} units`
                  : '—'}
              </p>
            </div>
            <div className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Deadline Comparison</p>
              <p className="mt-1 font-semibold text-sm text-pw-ink">
                {plan?.businessImpact ? plan.businessImpact.deadlineStatus : '—'}
              </p>
            </div>
            <div className="p-3 bg-pw-subtle/60 border border-pw-border rounded-md">
              <p className="text-pw-ink-muted">Violation Delta</p>
              <p className="mt-1 font-mono font-semibold text-sm text-pw-ink tabular-nums">
                {plan?.businessImpact
                  ? `${plan.businessImpact.violationDelta > 0 ? '+' : ''}${plan.businessImpact.violationDelta}`
                  : '—'}
              </p>
            </div>
          </div>
        </section>

        {/* Alternative Schedule Comparison */}
        {plan && (
          <AdvisorInsightCard
            insightType="schedule"
            triggerKey={`${plan.scheduleRunId || plan.orderName}:${plan.recommended?.key}:${plan.overallFeasible}`}
            contextRefs={{
              facility_id: plan.backendFacilityId || activeFacilityId,
              dataset_id: plan.backendDatasetId || undefined,
              schedule_run_id: plan.scheduleRunId,
            }}
            heading="AI Advisor — Schedule Trade-off Explanation"
            onAskFollowUp={outletContext.openAdvisor}
          />
        )}

        <section className="space-y-3">
          <h2 className="text-sm font-display font-semibold text-pw-ink">
            Alternative Schedule Comparison
          </h2>
          <div className="overflow-x-auto bg-pw-surface border border-pw-border rounded-lg">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="bg-pw-subtle/80 border-b border-pw-border text-pw-ink-secondary font-semibold">
                  <th className="px-4 py-2.5">Strategy</th>
                  <th className="px-4 py-2.5 text-right">Est. Energy ({unit})</th>
                  <th className="px-4 py-2.5 text-right">Est. Cost ($)</th>
                  <th className="px-4 py-2.5 text-right">Peak (kW)</th>
                  <th className="px-4 py-2.5 text-right">Utilization</th>
                  <th className="px-4 py-2.5">Deadline</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-4 py-2.5 text-right">Inspect</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-pw-border">
                {!plan ? (
                  <tr>
                    <td colSpan={8} className="px-4 py-8 text-center text-pw-ink-muted">
                      No alternative schedules evaluated yet. Evaluate a production order to compare scheduling strategies.
                    </td>
                  </tr>
                ) : (
                  plan.alternatives.map((alt) => {
                    const isRecommended = alt.key === plan.recommended.key;
                    const isSelected = alt.key === activeStrategy.key;
                    return (
                      <tr key={alt.key} className={isSelected ? 'bg-pw-accent-soft/60' : 'hover:bg-pw-subtle/40'}>
                        <td className="px-4 py-3">
                          <p className="font-semibold text-pw-ink">
                            {alt.name}
                            {isRecommended && (
                              <span className="ml-2 text-[11px] font-medium text-pw-accent">(Recommended)</span>
                            )}
                          </p>
                          <p className="text-[11px] text-pw-ink-muted mt-0.5">{alt.description}</p>
                        </td>
                        <td className="px-4 py-3 text-right font-mono tabular-nums">
                          {alt.totalEnergyKwh !== null ? formatEnergyValue(alt.totalEnergyKwh, unit) : '—'}
                        </td>
                        <td className="px-4 py-3 text-right font-mono tabular-nums">
                          {alt.totalCost !== null ? `$${formatNumber(alt.totalCost, 2)}` : '—'}
                        </td>
                        <td className="px-4 py-3 text-right font-mono tabular-nums">
                          {alt.peakDemandKw !== null ? formatNumber(alt.peakDemandKw, 2) : '—'}
                        </td>
                        <td className="px-4 py-3 text-right font-mono tabular-nums">
                          {alt.utilizationPercent.toFixed(1)}%
                        </td>
                        <td className="px-4 py-3 font-medium">
                          {alt.deadlineCompliant ? (
                            <span className="text-pw-accent">Compliant</span>
                          ) : (
                            <span className="text-pw-danger">At Risk</span>
                          )}
                        </td>
                        <td className="px-4 py-3 font-medium">
                          {alt.feasible ? (
                            <span className="text-pw-accent">Feasible</span>
                          ) : (
                            <span className="text-pw-warn">{alt.violations.length} issue(s)</span>
                          )}
                        </td>
                        <td className="px-4 py-3 text-right">
                          <button
                            type="button"
                            onClick={() => setSelectedStrategyKey(alt.key)}
                            className="px-2.5 py-1 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded hover:bg-pw-subtle cursor-pointer"
                          >
                            {isSelected ? 'Viewing' : 'View'}
                          </button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* Visualizations */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <ChartContainer
            title="Production Load Distribution"
            description={
              activeStrategy
                ? `Planned units allocated across scheduled hours (${activeStrategy.name}).`
                : 'Planned units allocated across eligible production hours.'
            }
            unit="units/hr"
          >
            {!activeStrategy || activeStrategy.scheduleRows.length === 0 ? (
              <EmptyState
                icon={CalendarClock}
                title={activeStrategy ? 'No schedulable hours matched constraints' : 'No load distribution available'}
                description={activeStrategy ? 'Review constraint violations or adjust shifts and deadlines.' : 'Evaluate a production order to view hourly load distribution.'}
                compact
              />
            ) : (
              <div className="h-[240px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={activeStrategy.scheduleRows.slice(0, 48)} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                    <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={18} />
                    <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={46} />
                    <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                    <Bar dataKey="unitsPlanned" name="Units/hr" fill="#41515B" radius={[2, 2, 0, 0]} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </ChartContainer>

          <ChartContainer
            title="Energy Consumption by Production Period"
            description={
              activeStrategy
                ? `Projected hourly energy draw based on entered energy-per-unit (${activeStrategy.name}).`
                : 'Hourly electricity draw estimated from production rate and energy per unit.'
            }
            unit="kW"
          >
            {!activeStrategy || activeStrategy.scheduleRows.length === 0 || activeStrategy.totalEnergyKwh === null ? (
              <EmptyState
                icon={CalendarClock}
                title="No energy profile available"
                description={
                  activeStrategy
                    ? 'Enter Energy Consumption per Unit to plot hourly energy draw.'
                    : 'Evaluate a production order with energy-per-unit supplied to view period consumption.'
                }
                compact
              />
            ) : (
              <div className="h-[240px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={activeStrategy.scheduleRows.slice(0, 48)} margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                    <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#606B63' }} minTickGap={18} />
                    <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={48} />
                    <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                    <Line type="monotone" dataKey="demandKw" name="Demand (kW)" stroke="#1B5E42" strokeWidth={2} dot={false} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </ChartContainer>
        </div>

        <ChartContainer
          title="Production Timeline"
          description={
            activeStrategy
              ? `Daily allocated production hours within selected shifts and maintenance windows (${activeStrategy.name}).`
              : 'Daily allocated production hours within configured shifts and excluded maintenance windows.'
          }
          unit="hours/day"
        >
          {(() => {
            if (!activeStrategy || activeStrategy.scheduleRows.length === 0) {
              return (
                <EmptyState
                  icon={CalendarClock}
                  title="No timeline generated yet"
                  description="Evaluate a production order to view scheduled hours per day."
                  compact
                />
              );
            }
            const map = new Map();
            activeStrategy.scheduleRows.forEach((row) => {
              const key = row.dayKey.slice(5);
              map.set(key, (map.get(key) || 0) + 1);
            });
            const timelineData = Array.from(map.entries()).map(([day, hours]) => ({ day, hours }));
            return (
              <div className="h-[210px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={timelineData} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E5E8E5" />
                    <XAxis dataKey="day" tick={{ fontSize: 11, fill: '#606B63' }} />
                    <YAxis tick={{ fontSize: 11, fill: '#606B63' }} width={48} allowDecimals={false} />
                    <Tooltip contentStyle={{ backgroundColor: '#FFFFFF', borderColor: '#DCE0DC', borderRadius: '6px', fontSize: '12px' }} />
                    <Bar dataKey="hours" name="Scheduled Hours" fill="#1E6B6B" radius={[3, 3, 0, 0]} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            );
          })()}
        </ChartContainer>

        {/* Multi-Order Scheduling & Rescheduling Queue */}
        <section className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-4">
          <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-display font-semibold text-pw-ink">
                Multi-Order Scheduling &amp; Rescheduling Queue
              </h2>
              <p className="text-xs text-pw-ink-muted mt-0.5">
                Prioritizes queued orders by priority rank (Urgent → High → Standard → Low) and earliest deadline using non-overlapping hours under active outage and backup settings.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {activeSummary?.mappedOrders?.length > 0 && (
                <button
                  type="button"
                  onClick={handleImportOrdersFromDataset}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle"
                >
                  <Download className="w-3.5 h-3.5" aria-hidden="true" />
                  Import Orders from Dataset ({activeSummary.mappedOrders.length})
                </button>
              )}
              <button
                type="button"
                onClick={handleRescheduleQueue}
                disabled={queuedOrders.length === 0}
                title={queuedOrders.length === 0 ? 'Add at least one order to the queue first' : 'Reschedule queued orders under active outage and backup constraints'}
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer"
              >
                <CalendarClock className="w-3.5 h-3.5" aria-hidden="true" />
                Reschedule Queue Under Active Constraints
              </button>
            </div>
          </div>

          {queuedOrders.length === 0 ? (
            <EmptyState
              icon={CalendarClock}
              title="No orders in the rescheduling queue"
              description={
                activeSummary?.mappedOrders?.length > 0
                  ? 'Use "Add Current Order to Queue" above or import mapped production orders from the active dataset.'
                  : 'Fill the order parameters above and click "Add Current Order to Queue" to sequence multiple orders across shared operating hours.'
              }
              compact
            />
          ) : (
            <div className="space-y-3">
              {queuedOrders.some(isOrderIncomplete) && (
                <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 p-3 bg-pw-warn-soft/50 border border-pw-border rounded-md text-xs text-pw-ink-secondary">
                  <p>
                    <strong className="text-pw-ink">
                      {queuedOrders.filter(isOrderIncomplete).length} queued order(s) missing required inputs:
                    </strong>{' '}
                    positive Quantity (units), Duration (hours), and Capacity (units/hr) are not present in historical CSV telemetry. Enter those values in the form above and apply them to incomplete orders, or remove incomplete rows before rescheduling.
                  </p>
                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={handleApplyFormDefaultsToIncomplete}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle cursor-pointer"
                    >
                      <ArrowDownToLine className="w-3.5 h-3.5" aria-hidden="true" />
                      Apply Form Inputs to Missing
                    </button>
                    <button
                      type="button"
                      onClick={handleRemoveIncompleteOrders}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-pw-danger bg-pw-surface border border-pw-border rounded-md hover:bg-pw-danger-soft cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                      Remove Incomplete
                    </button>
                  </div>
                </div>
              )}
              <div className="overflow-x-auto border border-pw-border rounded-lg">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="bg-pw-subtle/80 border-b border-pw-border text-pw-ink-secondary font-semibold">
                      <th className="px-3.5 py-2.5">Priority</th>
                      <th className="px-3.5 py-2.5">Order Name</th>
                      <th className="px-3.5 py-2.5">Deadline</th>
                      <th className="px-3.5 py-2.5 text-right">Qty / Dur</th>
                      <th className="px-3.5 py-2.5 text-right">Allocated Hrs</th>
                      <th className="px-3.5 py-2.5">Finish Slot</th>
                      <th className="px-3.5 py-2.5 text-right">Backup Hrs</th>
                      <th className="px-3.5 py-2.5 text-right">Est. Energy ({unit})</th>
                      <th className="px-3.5 py-2.5 text-right">Est. Cost ($)</th>
                      <th className="px-3.5 py-2.5 text-right">Unscheduled</th>
                      <th className="px-3.5 py-2.5">Status / Deadline</th>
                      <th className="px-3.5 py-2.5 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-pw-border">
                    {(queueSchedule.length > 0 ? queueSchedule : queuedOrders).map((item) => {
                      const isScheduled = queueSchedule.length > 0 && item.allocatedHours !== undefined;
                      const missingInputs =
                        !item.requiredQuantity ||
                        Number(item.requiredQuantity) <= 0 ||
                        !(item.durationHours ?? item.productionDuration) ||
                        Number(item.durationHours ?? item.productionDuration) <= 0 ||
                        !item.availableCapacity ||
                        Number(item.availableCapacity) <= 0;
                      return (
                        <tr key={item.id} className="hover:bg-pw-subtle/40">
                          <td className="px-3.5 py-2.5 capitalize font-medium text-pw-ink">
                            {item.priority === 'medium' ? 'Standard' : item.priority}
                          </td>
                          <td className="px-3.5 py-2.5 font-semibold text-pw-ink">{item.orderName}</td>
                          <td className="px-3.5 py-2.5 font-mono text-pw-ink-secondary">{item.deadline || '—'}</td>
                          <td className="px-3.5 py-2.5 text-right font-mono tabular-nums text-pw-ink-secondary">
                            {item.requiredQuantity ? `${item.requiredQuantity}u` : '—'} / {item.durationHours ?? (item.productionDuration || '—')}h
                          </td>
                          <td className="px-3.5 py-2.5 text-right font-mono tabular-nums">
                            {isScheduled ? `${item.allocatedHours}h` : '—'}
                          </td>
                          <td className="px-3.5 py-2.5 font-mono text-pw-ink-secondary">
                            {isScheduled ? (item.finishSlot || '—') : 'Pending'}
                          </td>
                          <td className="px-3.5 py-2.5 text-right font-mono tabular-nums">
                            {isScheduled ? `${item.backupHours}h` : '—'}
                          </td>
                          <td className="px-3.5 py-2.5 text-right font-mono tabular-nums">
                            {isScheduled && item.totalEnergyKwh !== null ? formatEnergyValue(item.totalEnergyKwh, unit) : '—'}
                          </td>
                          <td className="px-3.5 py-2.5 text-right font-mono tabular-nums">
                            {isScheduled && item.totalCost !== null ? `$${formatNumber(item.totalCost, 2)}` : '—'}
                          </td>
                          <td className="px-3.5 py-2.5 text-right font-mono tabular-nums">
                            {isScheduled ? `${formatNumber(item.unscheduledUnits, 1)}u` : '—'}
                          </td>
                          <td className="px-3.5 py-2.5">
                            {!isScheduled ? (
                              missingInputs ? (
                                <span
                                  className="inline-block px-2 py-0.5 rounded text-[11px] font-medium bg-pw-warn-soft text-pw-warn border border-pw-border"
                                  title="Positive quantity, duration, and capacity are required before rescheduling."
                                >
                                  Missing inputs
                                </span>
                              ) : (
                                <span className="text-pw-ink-muted">Queued</span>
                              )
                            ) : item.feasible ? (
                              <span className="font-medium text-pw-accent">Feasible · Compliant</span>
                            ) : (
                              <span
                                className="font-medium text-pw-danger"
                                title={item.violations?.join(' ')}
                              >
                                {item.deadlineCompliant ? `${item.violations.length} issue(s)` : 'At Risk'}
                              </span>
                            )}
                          </td>
                          <td className="px-3.5 py-2.5 text-right">
                            <button
                              type="button"
                              onClick={() => handleRemoveQueuedOrder(item.id)}
                              aria-label={`Remove ${item.orderName} from queue`}
                              className="inline-flex items-center gap-1 px-2 py-1 text-[11px] font-medium text-pw-danger hover:bg-pw-danger-soft rounded"
                            >
                              <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                              Remove
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

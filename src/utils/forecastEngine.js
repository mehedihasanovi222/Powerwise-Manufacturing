/**
 * Statistical time-series forecasting engine running on actual uploaded historical datasets.
 * Supports:
 *  - Holt's Linear Exponential Smoothing (level + trend)
 *  - Moving Average Baseline
 * Computes real holdout backtest metrics (MAE, RMSE, MAPE) and analytical prediction intervals
 * from holdout residual standard error. Never fabricates data when history is insufficient.
 */

import { buildTimeSeries } from './dataAnalytics.js';

export const FORECAST_MODELS = [
  {
    id: 'holt_linear',
    name: "Holt's Exponential Smoothing",
    description: 'Captures level and linear trend using holdout-tuned smoothing parameters.',
  },
  {
    id: 'moving_average',
    name: 'Moving Average Baseline',
    description: 'Projects forward using the trailing window mean of observed intervals.',
  },
];

function computeMean(arr) {
  return arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : 0;
}

function fitHoltLinear(values, alpha, beta) {
  if (values.length < 2) {
    return { level: values[0] || 0, trend: 0, fitted: [...values] };
  }
  let level = values[0];
  let trend = values[1] - values[0];
  const fitted = [values[0]];

  for (let i = 1; i < values.length; i++) {
    fitted.push(level + trend);
    const prevLevel = level;
    level = alpha * values[i] + (1 - alpha) * (level + trend);
    trend = beta * (level - prevLevel) + (1 - beta) * trend;
  }

  return { level, trend, fitted };
}

function predictHolt(values, horizon, alpha = 0.4, beta = 0.15) {
  const { level, trend } = fitHoltLinear(values, alpha, beta);
  const preds = [];
  for (let h = 1; h <= horizon; h++) {
    preds.push(Math.max(0, level + h * trend));
  }
  return preds;
}

function predictMovingAverage(values, horizon, windowSize) {
  const w = Math.max(2, Math.min(windowSize, values.length));
  const trailing = values.slice(-w);
  const avg = Math.max(0, computeMean(trailing));
  return Array.from({ length: horizon }, () => avg);
}

function tuneHoltParams(train, val) {
  const alphas = [0.2, 0.35, 0.5, 0.65, 0.8];
  const betas = [0.05, 0.15, 0.3];
  let best = { alpha: 0.4, beta: 0.15, rmse: Infinity };

  for (const alpha of alphas) {
    for (const beta of betas) {
      const preds = predictHolt(train, val.length, alpha, beta);
      const mse = val.reduce((s, actual, idx) => s + (actual - preds[idx]) ** 2, 0) / val.length;
      const rmse = Math.sqrt(mse);
      if (rmse < best.rmse) {
        best = { alpha, beta, rmse };
      }
    }
  }
  return best;
}

function computeEvaluationMetrics(actuals, predicted) {
  if (!actuals.length || actuals.length !== predicted.length) {
    return { mae: null, rmse: null, mape: null, residualStd: 0 };
  }

  const n = actuals.length;
  let absSum = 0;
  let sqSum = 0;
  let pctSum = 0;
  let pctCount = 0;

  for (let i = 0; i < n; i++) {
    const err = actuals[i] - predicted[i];
    absSum += Math.abs(err);
    sqSum += err * err;
    if (actuals[i] > 0) {
      pctSum += Math.abs(err / actuals[i]) * 100;
      pctCount += 1;
    }
  }

  const mae = absSum / n;
  const rmse = Math.sqrt(sqSum / n);
  const mape = pctCount > 0 ? pctSum / pctCount : null;
  const residualStd = n > 1 ? Math.sqrt(sqSum / (n - 1)) : rmse;

  return { mae, rmse, mape, residualStd };
}

function advanceTimestampIso(lastTimestampIso, stepIndex, interval) {
  const parsed = lastTimestampIso ? new Date(lastTimestampIso) : null;
  if (!parsed || Number.isNaN(parsed.getTime())) {
    return null;
  }
  const d = new Date(parsed.getTime());
  if (interval === 'hourly') {
    d.setHours(d.getHours() + stepIndex);
  } else if (interval === 'weekly') {
    d.setDate(d.getDate() + stepIndex * 7);
  } else {
    d.setDate(d.getDate() + stepIndex);
  }
  return d.toISOString();
}

function advanceLabel(lastTimestampIso, stepIndex, interval) {
  const iso = advanceTimestampIso(lastTimestampIso, stepIndex, interval);
  if (!iso) {
    return `+${stepIndex} ${interval === 'hourly' ? 'h' : interval === 'weekly' ? 'w' : 'd'}`;
  }
  if (interval === 'hourly') {
    return `${iso.slice(0, 13).replace('T', ' ')}:00`;
  }
  return iso.slice(0, 10);
}

export function runForecastEngine({
  dataset,
  interval = 'daily',
  horizon = 14,
  modelId = 'holt_linear',
  startDate = '',
}) {
  if (!dataset || !Array.isArray(dataset.records)) {
    return { ok: false, error: 'Upload a dataset with energy consumption values before generating a forecast.' };
  }
  if (dataset.records.length === 0) {
    return {
      ok: false,
      error: dataset.headers?.length
        ? 'The selected dataset contains only column headers and no data records. Upload a populated CSV before generating a forecast.'
        : 'Upload a dataset with energy consumption values before generating a forecast.',
    };
  }

  const safeHorizon = Math.max(1, Math.min(90, Math.round(Number(horizon) || 14)));

  // Optional cutoff filter: forecast from history up to startDate if specified
  let cutoffDate = '';
  if (startDate) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(startDate) || Number.isNaN(Date.parse(startDate))) {
      return { ok: false, error: 'History cutoff date must be a valid calendar date (YYYY-MM-DD).' };
    }
    cutoffDate = startDate;
  }

  const usableRecords = cutoffDate
    ? dataset.records.filter((r) => !r.timestamp || r.timestamp.slice(0, 10) <= cutoffDate)
    : dataset.records;

  const aggregated = buildTimeSeries(usableRecords, interval).filter(
    (pt) => pt.energyKwh !== null && Number.isFinite(pt.energyKwh)
  );

  if (aggregated.length < 6) {
    return {
      ok: false,
      error: `At least 6 valid ${interval} historical energy intervals are required to compute a backtested forecast. Found ${aggregated.length}.`,
    };
  }

  const values = aggregated.map((pt) => pt.energyKwh);
  const valCount = Math.max(2, Math.min(Math.floor(values.length * 0.2), 14));
  const trainCount = values.length - valCount;
  const trainValues = values.slice(0, trainCount);
  const valValues = values.slice(trainCount);

  const selectedModel = FORECAST_MODELS.find((m) => m.id === modelId) || FORECAST_MODELS[0];
  let backtestPreds = [];
  let futurePreds = [];
  let paramsDescription = '';

  if (selectedModel.id === 'moving_average') {
    const windowSize = Math.min(7, Math.max(3, Math.floor(trainValues.length / 2)));
    backtestPreds = predictMovingAverage(trainValues, valValues.length, windowSize);
    futurePreds = predictMovingAverage(values, safeHorizon, windowSize);
    paramsDescription = `Trailing ${windowSize}-period mean`;
  } else {
    const tuned = tuneHoltParams(trainValues, valValues);
    backtestPreds = predictHolt(trainValues, valValues.length, tuned.alpha, tuned.beta);
    futurePreds = predictHolt(values, safeHorizon, tuned.alpha, tuned.beta);
    paramsDescription = `alpha=${tuned.alpha}, beta=${tuned.beta}`;
  }

  const metrics = computeEvaluationMetrics(valValues, backtestPreds);
  // Two-sided 95% Student-t critical values by degrees of freedom (df = holdout n - 1)
  const T_CRITICAL_95 = {
    1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571,
    6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
    11: 2.201, 12: 2.179, 13: 2.16, 14: 2.145, 15: 2.131,
  };
  const df = Math.max(1, valValues.length - 1);
  const tCrit = T_CRITICAL_95[df] || 2.04;
  // Require at least 3 holdout residuals and positive variance to show an approximate prediction band
  const canComputeBand = valValues.length >= 3 && metrics.residualStd > 0;
  const lastPoint = aggregated[aggregated.length - 1];

  const backtestSeries = aggregated.slice(trainCount).map((pt, idx) => ({
    label: pt.label,
    actualKwh: pt.energyKwh,
    predictedKwh: backtestPreds[idx],
    errorKwh: pt.energyKwh - backtestPreds[idx],
  }));

  const forecastSeries = futurePreds.map((pred, idx) => {
    const h = idx + 1;
    // Approximate expanding band: Student-t(df) × holdout residual std × sqrt(h)
    const spread = canComputeBand ? tCrit * metrics.residualStd * Math.sqrt(h) : 0;
    return {
      label: advanceLabel(lastPoint.timestamp, h, interval),
      targetTimestamp: advanceTimestampIso(lastPoint.timestamp, h, interval),
      step: h,
      forecastKwh: pred,
      lowerBoundKwh: canComputeBand ? Math.max(0, pred - spread) : null,
      upperBoundKwh: canComputeBand ? pred + spread : null,
    };
  });

  // Combined historical + future timeline for unified chart
  const combinedSeries = [
    ...aggregated.map((pt) => ({
      label: pt.label,
      historicalKwh: pt.energyKwh,
      forecastKwh: null,
      lowerBoundKwh: null,
      upperBoundKwh: null,
    })),
    ...forecastSeries.map((pt) => ({
      label: pt.label,
      historicalKwh: null,
      forecastKwh: pt.forecastKwh,
      lowerBoundKwh: pt.lowerBoundKwh,
      upperBoundKwh: pt.upperBoundKwh,
    })),
  ];

  const totalForecastKwh = forecastSeries.reduce((s, p) => s + p.forecastKwh, 0);
  const peakForecastKwh = Math.max(...forecastSeries.map((p) => p.forecastKwh));
  const peakForecastLabel =
    forecastSeries.find((p) => p.forecastKwh === peakForecastKwh)?.label || '';

  return {
    ok: true,
    datasetId: dataset.id,
    datasetName: dataset.name,
    generatedAt: new Date().toISOString(),
    interval,
    horizon: safeHorizon,
    modelId: selectedModel.id,
    modelName: selectedModel.name,
    modelDescription: selectedModel.description,
    paramsDescription,
    historicalCount: aggregated.length,
    limitedHistory: aggregated.length < 12,
    evaluationPeriod: `${aggregated[trainCount].label} to ${aggregated[aggregated.length - 1].label}`,
    forecastPeriod: `${forecastSeries[0].label} to ${forecastSeries[forecastSeries.length - 1].label}`,
    holdoutCount: valValues.length,
    minIntervalsForBand: 15,
    totalForecastKwh,
    peakForecastKwh,
    peakForecastLabel,
    metrics,
    hasConfidenceInterval: canComputeBand,
    intervalMethod: canComputeBand
      ? `Student-t (df=${df}, t=${tCrit}) × holdout residual std × √h`
      : valValues.length < 3
        ? `Only ${aggregated.length} aggregated ${interval} interval(s) available (${valValues.length} holdout step(s) under 20% split). At least 15 aggregated intervals (≥ 3 holdout steps) are required to estimate an approximate prediction band.`
        : 'Holdout residuals were zero, so an uncertainty band could not be meaningfully estimated.',
    combinedSeries,
    backtestSeries,
    forecastSeries,
  };
}

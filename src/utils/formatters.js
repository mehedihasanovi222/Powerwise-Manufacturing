/**
 * Energy unit conversion and display formatting utilities.
 * Base canonical unit for calculations is kWh.
 */

export const ENERGY_UNITS = {
  kWh: { label: 'kWh', factorFromKwh: 1, decimals: 2 },
  MWh: { label: 'MWh', factorFromKwh: 0.001, decimals: 3 },
  GJ: { label: 'GJ', factorFromKwh: 0.0036, decimals: 3 },
};

export function convertEnergy(valueKwh, targetUnit = 'kWh') {
  if (valueKwh === null || valueKwh === undefined || Number.isNaN(Number(valueKwh))) {
    return null;
  }
  const unit = ENERGY_UNITS[targetUnit] || ENERGY_UNITS.kWh;
  return Number(valueKwh) * unit.factorFromKwh;
}

export function formatEnergyValue(valueKwh, targetUnit = 'kWh') {
  const converted = convertEnergy(valueKwh, targetUnit);
  if (converted === null) return '—';
  const unit = ENERGY_UNITS[targetUnit] || ENERGY_UNITS.kWh;
  return new Intl.NumberFormat('en-US', {
    minimumFractionDigits: Math.abs(converted) >= 1000 ? 0 : Math.min(unit.decimals, 2),
    maximumFractionDigits: unit.decimals,
  }).format(converted);
}

export function formatNumber(value, decimals = 2) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return '—';
  }
  return new Intl.NumberFormat('en-US', {
    minimumFractionDigits: 0,
    maximumFractionDigits: decimals,
  }).format(Number(value));
}

export function formatPercent(value, decimals = 1) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return '—';
  }
  return `${Number(value).toFixed(decimals)}%`;
}

export function formatDateTime(input, dateFormat = 'YYYY-MM-DD', timeFormat = '24h') {
  if (!input) return '—';
  const date = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(date.getTime())) return String(input);

  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');

  let datePart = `${year}-${month}-${day}`;
  if (dateFormat === 'DD/MM/YYYY') datePart = `${day}/${month}/${year}`;
  if (dateFormat === 'MM/DD/YYYY') datePart = `${month}/${day}/${year}`;

  let hours = date.getHours();
  const minutes = String(date.getMinutes()).padStart(2, '0');

  if (timeFormat === '12h') {
    const suffix = hours >= 12 ? 'PM' : 'AM';
    hours = hours % 12 || 12;
    return `${datePart} ${String(hours).padStart(2, '0')}:${minutes} ${suffix}`;
  }

  return `${datePart} ${String(hours).padStart(2, '0')}:${minutes}`;
}

export function formatDateOnly(input, dateFormat = 'YYYY-MM-DD') {
  if (!input) return '—';
  const date = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(date.getTime())) return String(input);

  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');

  if (dateFormat === 'DD/MM/YYYY') return `${day}/${month}/${year}`;
  if (dateFormat === 'MM/DD/YYYY') return `${month}/${day}/${year}`;
  return `${year}-${month}-${day}`;
}

export function formatBytes(bytes) {
  if (!bytes || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function toInputDate(date) {
  if (!date) return '';
  const d = date instanceof Date ? date : new Date(date);
  if (Number.isNaN(d.getTime())) return '';
  const year = d.getFullYear();
  const month = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

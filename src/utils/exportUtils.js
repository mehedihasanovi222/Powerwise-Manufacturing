/**
 * Client-side CSV export and blank template download utilities.
 */

function escapeCsvCell(value) {
  if (value === null || value === undefined) return '';
  const str = String(value);
  if (str.includes(',') || str.includes('"') || str.includes('\n') || str.includes('\r')) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

export function sanitizeFilename(name) {
  return String(name || 'powerwise_export')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, '_')
    .replace(/^_+|_+$/g, '');
}

export function downloadCsv(headers, rows, filename) {
  if (!Array.isArray(headers) || headers.length === 0) return false;
  try {
    const headerLine = headers.map(escapeCsvCell).join(',');
    const dataLines = (rows || []).map((row) =>
      headers.map((key) => escapeCsvCell(Array.isArray(row) ? row[headers.indexOf(key)] : row[key])).join(',')
    );

    const csvContent = [headerLine, ...dataLines].join('\r\n');
    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    const cleanName = sanitizeFilename(filename).replace(/\.csv$/i, '') || 'powerwise_export';
    link.href = url;
    link.download = `${cleanName}.csv`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    setTimeout(() => {
      try {
        URL.revokeObjectURL(url);
      } catch {
        // Ignore revocation errors on older browser environments
      }
    }, 1000);
    return true;
  } catch {
    return false;
  }
}

export function downloadBlankTemplate(category = 'combined') {
  const templates = {
    energy: {
      headers: [
        'timestamp',
        'energy_kwh',
        'demand_kw',
        'energy_source',
        'grid_disruption_status',
        'disruption_duration_min',
        'backup_energy_kwh',
        'backup_energy_cost',
        'equipment',
        'shift',
        'tariff_rate',
        'energy_cost',
      ],
      filename: 'powerwise_energy_template.csv',
    },
    production: {
      headers: [
        'timestamp',
        'production_output',
        'production_order_id',
        'production_deadline',
        'downtime_duration_min',
        'lost_production_units',
        'equipment',
        'shift',
        'operational_category',
      ],
      filename: 'powerwise_production_template.csv',
    },
    combined: {
      headers: [
        'timestamp',
        'energy_kwh',
        'demand_kw',
        'production_output',
        'energy_source',
        'grid_disruption_status',
        'disruption_duration_min',
        'downtime_duration_min',
        'lost_production_units',
        'backup_energy_kwh',
        'backup_energy_cost',
        'production_order_id',
        'production_deadline',
        'equipment',
        'shift',
        'operational_category',
        'tariff_rate',
        'energy_cost',
      ],
      filename: 'powerwise_combined_template.csv',
    },
  };

  const selected = templates[category] || templates.combined;
  return downloadCsv(selected.headers, [], selected.filename);
}

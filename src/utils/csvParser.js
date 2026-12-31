/**
 * Client-side CSV parser, schema detector, interactive column remapper, and data quality validator.
 * Handles RFC-4180 quoted values, CRLF/LF line endings, and UTF-8 BOM.
 * Never fabricates or substitutes operational records.
 */

export const MAX_CSV_FILE_SIZE_BYTES = 25 * 1024 * 1024; // 25 MB

export const REQUIRED_COLUMNS_BY_CATEGORY = {
  energy: {
    timestamp: ['timestamp', 'date', 'datetime', 'time', 'recorded_at', 'period'],
    energy: ['energy_kwh', 'energy', 'consumption_kwh', 'consumption', 'kwh', 'power_kwh', 'electricity_kwh', 'energy_mwh'],
  },
  production: {
    timestamp: ['timestamp', 'date', 'datetime', 'time', 'recorded_at', 'period'],
    production: ['production_output', 'production', 'output', 'units', 'quantity', 'units_produced'],
  },
  combined: {
    timestamp: ['timestamp', 'date', 'datetime', 'time', 'recorded_at', 'period'],
    energy: ['energy_kwh', 'energy', 'consumption_kwh', 'consumption', 'kwh', 'power_kwh', 'electricity_kwh', 'energy_mwh'],
    production: ['production_output', 'production', 'output', 'units', 'quantity', 'units_produced'],
  },
};

const OPTIONAL_COLUMN_ALIASES = {
  production: ['production_output', 'production', 'output', 'units', 'quantity', 'units_produced'],
  energy: ['energy_kwh', 'energy', 'consumption_kwh', 'consumption', 'kwh', 'power_kwh', 'electricity_kwh', 'energy_mwh'],
  shift: ['shift', 'production_shift', 'work_shift'],
  equipment: ['equipment', 'machine', 'asset', 'line', 'machine_id', 'equipment_id', 'meter'],
  category: ['operational_category', 'production_category', 'category', 'mode', 'status', 'operation_type', 'process'],
  cost: ['energy_cost', 'electricity_cost', 'cost', 'total_cost', 'cost_usd'],
  tariff: ['tariff', 'tariff_rate', 'electricity_tariff', 'rate', 'price_per_kwh', 'unit_cost'],
  demand: ['demand_kw', 'power_kw', 'peak_kw', 'load_kw', 'active_power_kw', 'demand'],
  energySource: ['energy_source', 'power_source', 'supply_source', 'source_type', 'source'],
  disruptionDurationMin: ['disruption_duration_min', 'disruption_duration', 'outage_duration_min', 'outage_duration', 'outage_minutes', 'disruption_minutes'],
  gridDisruptionStatus: ['grid_disruption_status', 'disruption_status', 'grid_status', 'outage_flag', 'outage_status', 'disruption_flag'],
  downtimeDurationMin: ['downtime_duration_min', 'downtime_duration', 'downtime_min', 'downtime_minutes', 'downtime'],
  lostProductionUnits: ['lost_production_units', 'lost_units', 'production_loss', 'units_lost', 'lost_output'],
  backupEnergyKwh: ['backup_energy_kwh', 'backup_kwh', 'generator_kwh', 'backup_energy', 'generator_energy_kwh'],
  backupEnergyCost: ['backup_energy_cost', 'backup_cost', 'generator_cost', 'fuel_cost', 'backup_fuel_cost'],
  productionOrderId: ['production_order_id', 'order_id', 'job_id', 'work_order_id', 'batch_id', 'order_no'],
  productionDeadline: ['production_deadline', 'deadline', 'due_date', 'delivery_deadline', 'order_deadline'],
};

function parseCsvLines(rawText) {
  const text = rawText.replace(/^\uFEFF/, '');
  const rows = [];
  let row = [];
  let field = '';
  let inQuotes = false;

  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    const next = text[i + 1];

    if (inQuotes) {
      if (ch === '"' && next === '"') {
        field += '"';
        i++;
      } else if (ch === '"') {
        inQuotes = false;
      } else {
        field += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === ',') {
      row.push(field.trim());
      field = '';
    } else if (ch === '\r' && next === '\n') {
      row.push(field.trim());
      if (row.some((cell) => cell !== '')) rows.push(row);
      row = [];
      field = '';
      i++;
    } else if (ch === '\n' || ch === '\r') {
      row.push(field.trim());
      if (row.some((cell) => cell !== '')) rows.push(row);
      row = [];
      field = '';
    } else {
      field += ch;
    }
  }

  row.push(field.trim());
  if (row.some((cell) => cell !== '')) rows.push(row);

  return rows;
}

function normalizeHeader(header) {
  return String(header || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
}

function findColumn(headers, aliases, excludeSet = null, exactOnly = false) {
  const normalized = headers
    .map((h) => ({ raw: h, norm: normalizeHeader(h) }))
    .filter((item) => !excludeSet || !excludeSet.has(item.raw));
  for (const alias of aliases) {
    const exact = normalized.find((item) => item.norm === alias);
    if (exact) return exact.raw;
  }
  if (exactOnly) return null;
  for (const alias of aliases) {
    const partial = normalized.find((item) => item.norm.includes(alias));
    if (partial) return partial.raw;
  }
  return null;
}

const ROLE_ORDER = [
  'timestamp',
  'energy',
  'demand',
  'production',
  'energySource',
  'gridDisruptionStatus',
  'disruptionDurationMin',
  'downtimeDurationMin',
  'lostProductionUnits',
  'backupEnergyKwh',
  'backupEnergyCost',
  'productionOrderId',
  'productionDeadline',
  'equipment',
  'shift',
  'category',
  'tariff',
  'cost',
];

function autoDetectColumnMapping(headers, requiredSpec) {
  const aliasMap = {
    timestamp: requiredSpec.timestamp || OPTIONAL_COLUMN_ALIASES.timestamp || ['timestamp', 'date', 'datetime', 'time'],
    energy: requiredSpec.energy || OPTIONAL_COLUMN_ALIASES.energy,
    demand: OPTIONAL_COLUMN_ALIASES.demand,
    production: requiredSpec.production || OPTIONAL_COLUMN_ALIASES.production,
    shift: OPTIONAL_COLUMN_ALIASES.shift,
    equipment: OPTIONAL_COLUMN_ALIASES.equipment,
    category: OPTIONAL_COLUMN_ALIASES.category,
    cost: OPTIONAL_COLUMN_ALIASES.cost,
    tariff: OPTIONAL_COLUMN_ALIASES.tariff,
    energySource: OPTIONAL_COLUMN_ALIASES.energySource,
    disruptionDurationMin: OPTIONAL_COLUMN_ALIASES.disruptionDurationMin,
    gridDisruptionStatus: OPTIONAL_COLUMN_ALIASES.gridDisruptionStatus,
    downtimeDurationMin: OPTIONAL_COLUMN_ALIASES.downtimeDurationMin,
    lostProductionUnits: OPTIONAL_COLUMN_ALIASES.lostProductionUnits,
    backupEnergyKwh: OPTIONAL_COLUMN_ALIASES.backupEnergyKwh,
    backupEnergyCost: OPTIONAL_COLUMN_ALIASES.backupEnergyCost,
    productionOrderId: OPTIONAL_COLUMN_ALIASES.productionOrderId,
    productionDeadline: OPTIONAL_COLUMN_ALIASES.productionDeadline,
  };

  const claimed = new Set();
  const mapping = {};
  ROLE_ORDER.forEach((role) => { mapping[role] = null; });

  // Pass 1: exact matches across all roles so specialized headers claim themselves first
  for (const role of ROLE_ORDER) {
    const match = findColumn(headers, aliasMap[role], claimed, true);
    if (match) {
      mapping[role] = match;
      claimed.add(match);
    }
  }

  // Pass 2: partial matches only against unclaimed headers (and exclude backup_/lost_/disruption_/downtime_ from primary roles)
  const restrictedForPrimary = new Set(['energy', 'cost', 'production', 'demand']);
  for (const role of ROLE_ORDER) {
    if (mapping[role]) continue;
    const exclude = new Set(claimed);
    if (restrictedForPrimary.has(role)) {
      headers.forEach((h) => {
        const norm = normalizeHeader(h);
        if (/^(backup|generator|lost|disruption|outage|downtime)_/.test(norm)) {
          exclude.add(h);
        }
      });
    }
    const match = findColumn(headers, aliasMap[role], exclude, false);
    if (match) {
      mapping[role] = match;
      claimed.add(match);
    }
  }

  return mapping;
}

function inferColumnType(values) {
  const nonEmpty = values.filter((v) => v !== null && v !== undefined && String(v).trim() !== '');
  if (nonEmpty.length === 0) return 'empty';

  let numericCount = 0;
  let dateCount = 0;

  for (const val of nonEmpty) {
    const str = String(val).trim();
    const cleanedNum = str.replace(/,/g, '');
    if (cleanedNum !== '' && !Number.isNaN(Number(cleanedNum)) && Number.isFinite(Number(cleanedNum))) {
      numericCount++;
    } else {
      const parsed = Date.parse(str);
      if (!Number.isNaN(parsed) && (str.includes('-') || str.includes('/') || str.includes(':'))) {
        dateCount++;
      }
    }
  }

  if (numericCount / nonEmpty.length >= 0.85) return 'numeric';
  if (dateCount / nonEmpty.length >= 0.85) return 'timestamp';
  return 'text';
}

export function validateCsvFileMetadata(file) {
  if (!file) {
    return { valid: false, error: 'No file selected.' };
  }
  const lowerName = file.name.toLowerCase();
  const isCsvExt = lowerName.endsWith('.csv');
  const validMime = !file.type || ['text/csv', 'application/csv', 'application/vnd.ms-excel', 'text/plain'].includes(file.type);

  if (!isCsvExt || !validMime) {
    return {
      valid: false,
      error: 'Invalid file format. Only standard comma-separated (.csv) files are accepted.',
    };
  }
  if (file.size === 0) {
    return {
      valid: false,
      error: 'The selected CSV file is empty (0 bytes).',
    };
  }
  if (file.size > MAX_CSV_FILE_SIZE_BYTES) {
    return {
      valid: false,
      error: 'File size exceeds the 25 MB upload limit.',
    };
  }
  return { valid: true, error: null };
}

function buildDatasetFromRaw(headers, rawRecords, fileMeta, category, mappingOverride = null, existingId = null) {
  const requiredSpec = REQUIRED_COLUMNS_BY_CATEGORY[category] || REQUIRED_COLUMNS_BY_CATEGORY.combined;

  const columnMapping = mappingOverride
    ? {
        timestamp: mappingOverride.timestamp || null,
        energy: mappingOverride.energy || null,
        demand: mappingOverride.demand || null,
        production: mappingOverride.production || null,
        shift: mappingOverride.shift || null,
        equipment: mappingOverride.equipment || null,
        category: mappingOverride.category || null,
        cost: mappingOverride.cost || null,
        tariff: mappingOverride.tariff || null,
        energySource: mappingOverride.energySource || null,
        disruptionDurationMin: mappingOverride.disruptionDurationMin || null,
        gridDisruptionStatus: mappingOverride.gridDisruptionStatus || null,
        downtimeDurationMin: mappingOverride.downtimeDurationMin || null,
        lostProductionUnits: mappingOverride.lostProductionUnits || null,
        backupEnergyKwh: mappingOverride.backupEnergyKwh || null,
        backupEnergyCost: mappingOverride.backupEnergyCost || null,
        productionOrderId: mappingOverride.productionOrderId || null,
        productionDeadline: mappingOverride.productionDeadline || null,
      }
    : autoDetectColumnMapping(headers, requiredSpec);

  const missingRequiredColumns = Object.entries(requiredSpec)
    .filter(([role]) => !columnMapping[role])
    .map(([role]) => role);

  const columnSummary = headers.map((header) => {
    const values = rawRecords.map((r) => r[header]);
    const missingCount = values.filter((v) => v === '' || v === null || v === undefined).length;
    return {
      name: header,
      type: inferColumnType(values),
      missingCount,
      populatedCount: rawRecords.length - missingCount,
    };
  });

  const totalCells = rawRecords.length * headers.length;
  const totalMissingValues = columnSummary.reduce((sum, col) => sum + col.missingCount, 0);
  const completenessPercent = totalCells > 0 ? ((totalCells - totalMissingValues) / totalCells) * 100 : 0;

  const seenRowHashes = new Set();
  let duplicateRowCount = 0;
  rawRecords.forEach((rec) => {
    const hash = headers.map((h) => rec[h]).join('\u001F');
    if (seenRowHashes.has(hash)) {
      duplicateRowCount++;
    } else {
      seenRowHashes.add(hash);
    }
  });

  let invalidTimestampCount = 0;
  let duplicateTimestampCount = 0;
  let minTime = null;
  let maxTime = null;
  const seenTimestamps = new Set();

  let invalidEnergyCount = 0;
  let negativeEnergyCount = 0;
  let invalidNumericCount = 0;

  const isMwhHeader = columnMapping.energy && normalizeHeader(columnMapping.energy).includes('mwh');

  const normalizedRecords = rawRecords.map((rec, idx) => {
    const rowIndex = rec.__rowIndex ?? idx + 1;
    let parsedDate = null;
    if (columnMapping.timestamp) {
      const rawTs = rec[columnMapping.timestamp];
      if (rawTs === '' || rawTs === undefined) {
        invalidTimestampCount++;
      } else {
        const tsMs = Date.parse(rawTs);
        if (Number.isNaN(tsMs)) {
          invalidTimestampCount++;
        } else {
          parsedDate = new Date(tsMs);
          if (seenTimestamps.has(tsMs)) {
            duplicateTimestampCount++;
          } else {
            seenTimestamps.add(tsMs);
          }
          if (!minTime || parsedDate < minTime) minTime = parsedDate;
          if (!maxTime || parsedDate > maxTime) maxTime = parsedDate;
        }
      }
    }

    let energyKwh = null;
    if (columnMapping.energy) {
      const rawE = String(rec[columnMapping.energy] ?? '').replace(/,/g, '').trim();
      if (rawE === '') {
        invalidEnergyCount++;
      } else {
        const num = Number(rawE);
        if (Number.isNaN(num) || !Number.isFinite(num)) {
          invalidEnergyCount++;
          invalidNumericCount++;
        } else if (num < 0) {
          negativeEnergyCount++;
          invalidEnergyCount++;
        } else {
          energyKwh = isMwhHeader ? num * 1000 : num;
        }
      }
    }

    let productionOutput = null;
    if (columnMapping.production) {
      const rawP = String(rec[columnMapping.production] ?? '').replace(/,/g, '').trim();
      if (rawP !== '') {
        const num = Number(rawP);
        if (Number.isNaN(num) || !Number.isFinite(num) || num < 0) {
          invalidNumericCount++;
        } else {
          productionOutput = num;
        }
      }
    }

    let tariffRate = null;
    if (columnMapping.tariff) {
      const rawT = String(rec[columnMapping.tariff] ?? '').replace(/[$,]/g, '').trim();
      if (rawT !== '') {
        const num = Number(rawT);
        if (!Number.isNaN(num) && Number.isFinite(num) && num >= 0) {
          tariffRate = num;
        } else {
          invalidNumericCount++;
        }
      }
    }

    let energyCost = null;
    if (columnMapping.cost) {
      const rawC = String(rec[columnMapping.cost] ?? '').replace(/[$,]/g, '').trim();
      if (rawC !== '') {
        const num = Number(rawC);
        if (!Number.isNaN(num) && Number.isFinite(num) && num >= 0) {
          energyCost = num;
        } else {
          invalidNumericCount++;
        }
      }
    } else if (energyKwh !== null && tariffRate !== null) {
      energyCost = energyKwh * tariffRate;
    }

    let demandKw = null;
    if (columnMapping.demand) {
      const rawD = String(rec[columnMapping.demand] ?? '').replace(/,/g, '').trim();
      if (rawD !== '') {
        const num = Number(rawD);
        if (!Number.isNaN(num) && Number.isFinite(num) && num >= 0) {
          demandKw = num;
        } else {
          invalidNumericCount++;
        }
      }
    }

    const parseOptionalNonNegative = (colName, stripCurrency = false) => {
      if (!colName) return null;
      const raw = String(rec[colName] ?? '').replace(stripCurrency ? /[$,]/g : /,/g, '').trim();
      if (raw === '') return null;
      const num = Number(raw);
      if (Number.isNaN(num) || !Number.isFinite(num) || num < 0) {
        invalidNumericCount++;
        return null;
      }
      return num;
    };

    const energySource = columnMapping.energySource ? String(rec[columnMapping.energySource] ?? '').trim() || null : null;
    const gridDisruptionStatus = columnMapping.gridDisruptionStatus
      ? String(rec[columnMapping.gridDisruptionStatus] ?? '').trim() || null
      : null;
    const disruptionDurationMin = parseOptionalNonNegative(columnMapping.disruptionDurationMin);
    const downtimeDurationMin = parseOptionalNonNegative(columnMapping.downtimeDurationMin);
    const lostProductionUnits = parseOptionalNonNegative(columnMapping.lostProductionUnits);
    const backupEnergyKwh = parseOptionalNonNegative(columnMapping.backupEnergyKwh);
    const backupEnergyCost = parseOptionalNonNegative(columnMapping.backupEnergyCost, true);
    const productionOrderId = columnMapping.productionOrderId
      ? String(rec[columnMapping.productionOrderId] ?? '').trim() || null
      : null;
    let productionDeadline = null;
    if (columnMapping.productionDeadline) {
      const rawDl = String(rec[columnMapping.productionDeadline] ?? '').trim();
      if (rawDl !== '') {
        const parsedDl = Date.parse(rawDl);
        productionDeadline = !Number.isNaN(parsedDl) ? new Date(parsedDl).toISOString().slice(0, 10) : rawDl;
      }
    }

    const isDisruptionEvent = Boolean(
      (disruptionDurationMin !== null && disruptionDurationMin > 0) ||
        (gridDisruptionStatus && /^(yes|true|1|outage|disrupt|disrupted|down|interrupted|brownout|blackout|load.?shed)/i.test(gridDisruptionStatus))
    );

    const energyIntensity =
      energyKwh !== null && productionOutput !== null && productionOutput > 0
        ? energyKwh / productionOutput
        : null;

    return {
      id: `row-${rowIndex}`,
      rowIndex,
      raw: rec,
      timestamp: parsedDate ? parsedDate.toISOString() : null,
      timestampMs: parsedDate ? parsedDate.getTime() : null,
      rawTimestamp: columnMapping.timestamp ? rec[columnMapping.timestamp] : null,
      energyKwh,
      demandKw,
      productionOutput,
      energyIntensity,
      tariffRate,
      energyCost,
      shift: columnMapping.shift ? rec[columnMapping.shift] || 'Unspecified' : null,
      equipment: columnMapping.equipment ? rec[columnMapping.equipment] || 'Unspecified' : null,
      category: columnMapping.category ? rec[columnMapping.category] || 'Unspecified' : null,
      energySource,
      gridDisruptionStatus,
      disruptionDurationMin,
      isDisruptionEvent,
      downtimeDurationMin,
      lostProductionUnits,
      backupEnergyKwh,
      backupEnergyCost,
      productionOrderId,
      productionDeadline,
    };
  });

  if (normalizedRecords.some((r) => r.timestampMs !== null)) {
    normalizedRecords.sort((a, b) => (a.timestampMs ?? Infinity) - (b.timestampMs ?? Infinity));
  }

  let validationStatus = 'validated';
  const issues = [];

  if (missingRequiredColumns.length > 0) {
    validationStatus = 'issues_detected';
    issues.push(`Missing required column(s): ${missingRequiredColumns.join(', ')}.`);
  }
  if (rawRecords.length === 0) {
    validationStatus = 'issues_detected';
    issues.push('Header row was read, but no data records were found.');
  }
  if (invalidTimestampCount > 0) {
    if (validationStatus === 'validated') validationStatus = 'warnings';
    issues.push(`${invalidTimestampCount} record(s) have empty or invalid timestamps.`);
  }
  if (invalidEnergyCount > 0) {
    if (validationStatus === 'validated') validationStatus = 'warnings';
    issues.push(`${invalidEnergyCount} record(s) contain missing, non-numeric, or negative energy values.`);
  }
  if (invalidNumericCount > 0) {
    if (validationStatus === 'validated') validationStatus = 'warnings';
    issues.push(`${invalidNumericCount} non-numeric value(s) detected across mapped numeric columns.`);
  }
  if (duplicateRowCount > 0) {
    if (validationStatus === 'validated') validationStatus = 'warnings';
    issues.push(`${duplicateRowCount} duplicate record(s) detected.`);
  }

  const validRecordCount = normalizedRecords.filter((rec) => {
    if (requiredSpec.timestamp && rec.timestamp === null) return false;
    if (requiredSpec.energy && rec.energyKwh === null) return false;
    if (requiredSpec.production && rec.productionOutput === null) return false;
    return true;
  }).length;
  const invalidRecordCount = Math.max(0, normalizedRecords.length - validRecordCount);

  const mappingComplete = missingRequiredColumns.length === 0;
  const analysisReady =
    normalizedRecords.length > 0 && mappingComplete && validRecordCount > 0;
  let readinessReason = 'Ready for analysis';
  if (normalizedRecords.length === 0) {
    readinessReason = 'Header row only — add data records before approving for analysis.';
  } else if (!mappingComplete) {
    readinessReason = `Missing required column mapping: ${missingRequiredColumns.join(', ')}.`;
  } else if (validRecordCount === 0) {
    readinessReason = 'No records satisfy the required timestamp and numeric values.';
  }

  return {
    id: existingId || `ds-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    name: fileMeta.name,
    category,
    fileSize: fileMeta.size,
    uploadedAt: fileMeta.uploadedAt || new Date().toISOString(),
    headers,
    rawRecords,
    columnMapping,
    columnSummary,
    recordCount: normalizedRecords.length,
    columnCount: headers.length,
    records: normalizedRecords,
    sampleRecords: normalizedRecords.slice(0, 10),
    reviewStatus: 'pending_review',
    validation: {
      status: validationStatus,
      mappingComplete,
      analysisReady,
      readinessReason,
      completenessPercent,
      validRecordCount,
      invalidRecordCount,
      missingRequiredColumns,
      totalMissingValues,
      duplicateRowCount,
      duplicateTimestampCount,
      invalidTimestampCount,
      invalidEnergyCount,
      negativeEnergyCount,
      invalidNumericCount,
      issues,
      coverageStart: minTime ? minTime.toISOString() : null,
      coverageEnd: maxTime ? maxTime.toISOString() : null,
      energySourceUnit: isMwhHeader ? 'MWh (converted to kWh)' : columnMapping.energy ? 'kWh' : 'Not mapped',
    },
  };
}

export function parseAndValidateCsv(rawText, fileMeta, category = 'combined') {
  const parsedRows = parseCsvLines(rawText);
  if (parsedRows.length === 0) {
    throw new Error('The CSV file contains no readable headers or records.');
  }

  const headers = parsedRows[0].map((h, idx) => h || `column_${idx + 1}`);
  const rawRecords = parsedRows.slice(1).map((cells, rowIdx) => {
    const record = { __rowIndex: rowIdx + 1 };
    headers.forEach((header, colIdx) => {
      record[header] = cells[colIdx] !== undefined ? cells[colIdx] : '';
    });
    return record;
  });

  return buildDatasetFromRaw(headers, rawRecords, fileMeta, category);
}

export function remapDatasetColumns(dataset, newMapping) {
  if (!dataset || !dataset.rawRecords) return dataset;
  const updated = buildDatasetFromRaw(
    dataset.headers,
    dataset.rawRecords,
    { name: dataset.name, size: dataset.fileSize, uploadedAt: dataset.uploadedAt },
    dataset.category,
    newMapping,
    dataset.id
  );
  return {
    ...updated,
    reviewStatus: updated.validation.analysisReady ? dataset.reviewStatus : 'pending_review',
  };
}

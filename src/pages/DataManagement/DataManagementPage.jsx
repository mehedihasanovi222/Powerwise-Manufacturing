import { useState, useRef, useEffect } from 'react';
import { useOutletContext } from 'react-router-dom';
import {
  Upload,
  FileSpreadsheet,
  Download,
  Trash2,
  Eye,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Columns,
} from 'lucide-react';
import { useAppContext } from '../../context/AppContext.jsx';
import { useAuth } from '../../context/AuthContext.jsx';
import { useDocumentTitle } from '../../hooks/useDocumentTitle.js';
import { datasetService } from '../../services/datasetService.js';
import { isAuthenticatedApiReady } from '../../services/api.js';
import { PageHeader } from '../../components/common/PageHeader.jsx';
import { StatusNotice } from '../../components/common/StatusNotice.jsx';
import { EmptyState } from '../../components/common/EmptyState.jsx';
import { ErrorState } from '../../components/common/ErrorState.jsx';
import { ConfirmDialog } from '../../components/common/ConfirmDialog.jsx';
import { SelectField } from '../../components/forms/SelectField.jsx';
import { AdvisorInsightCard } from '../../components/advisor/AdvisorInsightCard.jsx';
import {
  validateCsvFileMetadata,
  parseAndValidateCsv,
  remapDatasetColumns,
} from '../../utils/csvParser.js';
import { downloadBlankTemplate } from '../../utils/exportUtils.js';
import { formatBytes, formatDateTime, formatDateOnly } from '../../utils/formatters.js';

const SUPPORTED_ENERGY_UNITS = new Set(['kWh', 'MWh', 'GJ']);

function resolveBackendEnergyUnit(unit) {
  return SUPPORTED_ENERGY_UNITS.has(unit) ? unit : 'kWh';
}

function buildBackendColumnMapping(draft = {}) {
  const payload = {};
  MAPPING_FIELDS.forEach((field) => {
    const raw = draft[field.key];
    payload[field.key] = typeof raw === 'string' && raw.trim() !== '' ? raw.trim() : null;
  });
  return payload;
}

const CATEGORY_OPTIONS = [
  { value: 'energy', label: 'Energy Consumption Data' },
  { value: 'production', label: 'Production Data' },
  { value: 'combined', label: 'Combined Operational Data' },
];

const MAPPING_FIELDS = [
  { key: 'timestamp', label: 'Timestamp' },
  { key: 'energy', label: 'Energy Consumption (kWh)' },
  { key: 'demand', label: 'Electrical Demand (kW)' },
  { key: 'production', label: 'Production Output' },
  { key: 'equipment', label: 'Equipment / Machine' },
  { key: 'shift', label: 'Production Shift' },
  { key: 'category', label: 'Production Category' },
  { key: 'cost', label: 'Electricity Cost ($)' },
  { key: 'tariff', label: 'Tariff Rate ($/kWh)' },
  { key: 'energySource', label: 'Energy Source (Grid / Backup)' },
  { key: 'gridDisruptionStatus', label: 'Grid Disruption Status' },
  { key: 'disruptionDurationMin', label: 'Disruption Duration (min)' },
  { key: 'downtimeDurationMin', label: 'Downtime Duration (min)' },
  { key: 'lostProductionUnits', label: 'Lost Production Units' },
  { key: 'backupEnergyKwh', label: 'Backup Energy (kWh)' },
  { key: 'backupEnergyCost', label: 'Backup Energy Cost ($)' },
  { key: 'productionOrderId', label: 'Production Order ID' },
  { key: 'productionDeadline', label: 'Production Deadline' },
];

export function DataManagementPage() {
  useDocumentTitle('Data Management');
  const {
    datasets,
    activeDataset,
    activeDatasetId,
    setActiveDatasetId,
    addDataset,
    updateDataset,
    removeDataset,
    preferences,
    pushToast,
  } = useAppContext();
  const { isAuthenticated, activeOrganizationId, activeFacilityId } = useAuth();
  const outletContext = useOutletContext() || {};
  const apiReady = isAuthenticated && Boolean(activeOrganizationId) && isAuthenticatedApiReady();

  const fileInputRef = useRef(null);
  const [category, setCategory] = useState('combined');
  const [dragActive, setDragActive] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const [uploadError, setUploadError] = useState('');
  const [parsing, setParsing] = useState(false);
  const [mappingBusy, setMappingBusy] = useState(false);
  const [confirmRemoveId, setConfirmRemoveId] = useState(null);
  const [mappingDraft, setMappingDraft] = useState({});

  const inspectedDataset = activeDataset;
  const dateFormat = preferences.workspace.dateFormat;
  const timeFormat = preferences.workspace.timeFormat;

  useEffect(() => {
    if (inspectedDataset) {
      setMappingDraft({
        timestamp: inspectedDataset.columnMapping.timestamp || '',
        energy: inspectedDataset.columnMapping.energy || '',
        demand: inspectedDataset.columnMapping.demand || '',
        production: inspectedDataset.columnMapping.production || '',
        equipment: inspectedDataset.columnMapping.equipment || '',
        shift: inspectedDataset.columnMapping.shift || '',
        category: inspectedDataset.columnMapping.category || '',
        cost: inspectedDataset.columnMapping.cost || '',
        tariff: inspectedDataset.columnMapping.tariff || '',
        energySource: inspectedDataset.columnMapping.energySource || '',
        gridDisruptionStatus: inspectedDataset.columnMapping.gridDisruptionStatus || '',
        disruptionDurationMin: inspectedDataset.columnMapping.disruptionDurationMin || '',
        downtimeDurationMin: inspectedDataset.columnMapping.downtimeDurationMin || '',
        lostProductionUnits: inspectedDataset.columnMapping.lostProductionUnits || '',
        backupEnergyKwh: inspectedDataset.columnMapping.backupEnergyKwh || '',
        backupEnergyCost: inspectedDataset.columnMapping.backupEnergyCost || '',
        productionOrderId: inspectedDataset.columnMapping.productionOrderId || '',
        productionDeadline: inspectedDataset.columnMapping.productionDeadline || '',
      });
    }
  }, [inspectedDataset]);

  const handleFileChosen = (file) => {
    setUploadError('');
    const check = validateCsvFileMetadata(file);
    if (!check.valid) {
      setSelectedFile(null);
      setUploadError(check.error);
      return;
    }
    setSelectedFile(file);
  };

  const handleDrop = (e) => {
    e.preventDefault();
    e.stopPropagation();
    setDragActive(false);
    const file = e.dataTransfer?.files?.[0];
    if (file) handleFileChosen(file);
  };

  const handleParseAndLoad = () => {
    if (!selectedFile) return;
    const fileToUpload = selectedFile;
    setParsing(true);
    setUploadError('');

    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const text = String(reader.result || '');
        const parsed = parseAndValidateCsv(text, fileToUpload, category);
        let nextDataset = {
          ...parsed,
          backendId: null,
          backendFacilityId: null,
          backendIngested: false,
          backendIngestedCount: 0,
          backendSyncStatus: 'local_only',
        };

        if (apiReady) {
          if (!activeFacilityId) {
            pushToast(
              'Loaded locally only — select an active facility to upload and analyze on the backend.',
              'warning'
            );
          } else {
            try {
              const formData = new FormData();
              formData.append('facility_id', activeFacilityId);
              formData.append('file', fileToUpload);
              formData.append('category', category);
              const cleanName = fileToUpload.name.replace(/\.csv$/i, '').trim();
              if (cleanName) formData.append('name', cleanName.slice(0, 200));
              formData.append('energy_unit', resolveBackendEnergyUnit(preferences.workspace.energyUnit));

              const uploadRes = await datasetService.uploadDataset(formData);
              const backendDs = uploadRes?.dataset;
              if (backendDs?.id) {
                nextDataset = {
                  ...nextDataset,
                  backendId: backendDs.id,
                  backendFacilityId: backendDs.facility_id || activeFacilityId,
                  backendSyncStatus: 'uploaded',
                };

                const backendMappingReady = backendDs.validation_summary_json?.mappingComplete !== false;
                if (parsed.validation?.analysisReady !== false && backendMappingReady) {
                  try {
                    const ingestRes = await datasetService.ingestDataset(backendDs.id, {
                      source_energy_unit: 'auto',
                    });
                    const importedTotal = ingestRes?.total_imported_records ?? ingestRes?.rows_imported ?? 0;
                    nextDataset = {
                      ...nextDataset,
                      backendIngested: importedTotal > 0,
                      backendIngestedCount: importedTotal,
                      backendSyncStatus: importedTotal > 0 ? 'ingested' : 'uploaded',
                    };
                    pushToast(
                      `Uploaded and ingested ${ingestRes?.rows_imported ?? 0} record(s) to the backend database.`,
                      'success'
                    );
                  } catch (ingestErr) {
                    setUploadError(
                      `Uploaded to backend, but record ingestion failed: ${ingestErr?.message || 'Unknown error'}`
                    );
                    pushToast(
                      ingestErr?.message || 'Dataset uploaded, but ingestion failed.',
                      'warning'
                    );
                  }
                } else {
                  pushToast(
                    'Uploaded to backend. Review column mapping and quality checks before ingestion.',
                    'warning'
                  );
                }
              }
            } catch (uploadErr) {
              setUploadError(
                `Loaded in browser session, but backend upload failed: ${uploadErr?.message || 'Unable to reach backend API.'}`
              );
              pushToast(
                uploadErr?.message || 'Backend upload failed — dataset is held in browser session only.',
                'warning'
              );
            }
          }
        }

        addDataset(nextDataset);
        setSelectedFile(null);
        if (fileInputRef.current) fileInputRef.current.value = '';
      } catch (err) {
        setUploadError(err.message || 'Unable to parse CSV file.');
      } finally {
        setParsing(false);
      }
    };
    reader.onerror = () => {
      setParsing(false);
      setUploadError('Failed to read the selected file.');
    };
    reader.readAsText(fileToUpload);
  };

  const handleApplyMapping = async () => {
    if (!inspectedDataset || mappingBusy) return;
    setMappingBusy(true);
    setUploadError('');
    try {
      const remapped = remapDatasetColumns(inspectedDataset, mappingDraft);
      let nextDataset = {
        ...inspectedDataset,
        ...remapped,
      };

      if (apiReady && inspectedDataset.backendId) {
        try {
          const updated = await datasetService.updateMapping(inspectedDataset.backendId, {
            column_mapping: buildBackendColumnMapping(mappingDraft),
          });
          nextDataset = {
            ...nextDataset,
            backendFacilityId: updated?.facility_id || inspectedDataset.backendFacilityId || activeFacilityId,
            backendSyncStatus: nextDataset.backendIngested ? 'ingested' : 'uploaded',
          };

          const backendMappingReady = updated?.validation_summary_json?.mappingComplete !== false;
          if (!nextDataset.backendIngested && remapped.validation?.analysisReady !== false && backendMappingReady) {
            const ingestRes = await datasetService.ingestDataset(inspectedDataset.backendId, {
              source_energy_unit: 'auto',
            });
            const importedTotal = ingestRes?.total_imported_records ?? ingestRes?.rows_imported ?? 0;
            nextDataset = {
              ...nextDataset,
              backendIngested: importedTotal > 0,
              backendIngestedCount: importedTotal,
              backendSyncStatus: importedTotal > 0 ? 'ingested' : 'uploaded',
            };
          }
          updateDataset(
            nextDataset,
            nextDataset.backendIngested
              ? 'Column mapping saved to backend and dataset re-validated.'
              : 'Column mapping saved to backend.'
          );
        } catch (err) {
          pushToast(
            err?.message || 'Unable to save column mapping to the backend.',
            'warning'
          );
          updateDataset(remapped, 'Column mapping updated in browser session only.');
        }
      } else {
        updateDataset(remapped, 'Column mapping updated and dataset re-validated.');
      }
    } finally {
      setMappingBusy(false);
    }
  };

  const handleToggleReviewed = async () => {
    if (!inspectedDataset) return;
    if (
      inspectedDataset.reviewStatus !== 'ready_for_analysis' &&
      inspectedDataset.validation?.analysisReady === false
    ) {
      pushToast(
        inspectedDataset.validation.readinessReason ||
          'Resolve dataset validation issues before approving for analysis.',
        'warning'
      );
      return;
    }
    const nextStatus =
      inspectedDataset.reviewStatus === 'ready_for_analysis'
        ? 'pending_review'
        : 'ready_for_analysis';

    if (apiReady && inspectedDataset.backendId) {
      try {
        await datasetService.updateDataset(inspectedDataset.backendId, {
          review_status: nextStatus,
        });
      } catch (err) {
        pushToast(
          err?.message || 'Unable to update dataset approval status on the backend.',
          'warning'
        );
        return;
      }
    }

    updateDataset(
      { ...inspectedDataset, reviewStatus: nextStatus },
      nextStatus === 'ready_for_analysis'
        ? `${inspectedDataset.name} marked ready for analysis.`
        : `${inspectedDataset.name} returned to review.`,
      false
    );
  };

  const statusMeta = (status) => {
    if (status === 'validated') {
      return { label: 'Validated', color: 'text-pw-accent', icon: CheckCircle2 };
    }
    if (status === 'warnings') {
      return { label: 'Warnings', color: 'text-pw-warn', icon: AlertTriangle };
    }
    return { label: 'Issues detected', color: 'text-pw-danger', icon: XCircle };
  };

  const pendingRemoval = datasets.find((d) => d.id === confirmRemoveId);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Data Management"
        description="Upload, map columns, inspect data quality, and manage factory energy and production datasets."
        meta={
          <>
            <span className="font-mono tabular-nums">{datasets.length} dataset(s) loaded</span>
            <span aria-hidden="true">·</span>
            <span>{apiReady && activeFacilityId ? 'Backend persistence enabled' : 'Session storage only'}</span>
          </>
        }
        actions={
          <button
            type="button"
            onClick={() => {
              const ok = downloadBlankTemplate(category);
              if (ok) {
                pushToast(`Downloaded blank ${category} CSV template.`, 'info');
              } else {
                pushToast('Template download could not be started in this browser.', 'warning');
              }
            }}
            className="inline-flex items-center gap-2 px-3.5 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle transition-colors whitespace-nowrap shrink-0 cursor-pointer"
          >
            <Download className="w-3.5 h-3.5" aria-hidden="true" />
            Download Blank CSV Template
          </button>
        }
      />

      <StatusNotice variant="info" title="Data Storage & Supported Format Notice">
        {apiReady && activeFacilityId
          ? 'Accepted format: CSV (.csv) only. PDF upload and parsing are not supported. Uploaded CSV files are validated, uploaded to the PowerWise backend database under the active facility, and ingested for analysis and AI Advisor context.'
          : 'Accepted format: CSV (.csv) only. PDF upload and parsing are not supported. When not signed in to a configured backend with an active facility, uploaded files are processed and held only in the current browser session.'}
      </StatusNotice>

      {/* Upload Workspace */}
      <section className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-5">
        <div className="flex flex-col md:flex-row md:items-end justify-between gap-4">
          <div className="max-w-xs w-full">
            <SelectField
              id="dataset-category"
              label="Dataset Category"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              options={CATEGORY_OPTIONS}
            />
          </div>
          <p className="text-xs text-pw-ink-muted max-w-md leading-relaxed">
            Core headers: <span className="font-mono text-pw-ink-secondary">timestamp, energy_kwh, demand_kw, production_output, equipment, shift, tariff_rate, energy_cost</span>. Optional disruption &amp; loss headers: <span className="font-mono text-pw-ink-secondary">energy_source, grid_disruption_status, disruption_duration_min, downtime_duration_min, lost_production_units, backup_energy_kwh, backup_energy_cost, production_order_id, production_deadline</span>.
          </p>
        </div>

        <div
          onDragEnter={(e) => { e.preventDefault(); setDragActive(true); }}
          onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
          onDragLeave={(e) => { e.preventDefault(); setDragActive(false); }}
          onDrop={handleDrop}
          className={`flex flex-col items-center justify-center text-center px-6 py-9 border border-dashed rounded-lg transition-colors ${
            dragActive
              ? 'border-pw-accent bg-pw-accent-soft/60'
              : 'border-pw-border-strong bg-pw-subtle/40 hover:bg-pw-subtle/70'
          }`}
        >
          <Upload className="w-7 h-7 text-pw-ink-muted mb-3" strokeWidth={1.6} aria-hidden="true" />
          <p className="text-sm font-medium text-pw-ink">
            Drag and drop a CSV file here, or browse from your computer
          </p>
          <p className="mt-1 text-xs text-pw-ink-muted">
            Accepted format: .csv · Maximum size: 25 MB
          </p>

          <input
            ref={fileInputRef}
            id="csv-file-input"
            type="file"
            accept=".csv,text/csv"
            className="sr-only"
            onChange={(e) => handleFileChosen(e.target.files?.[0])}
          />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="mt-4 px-4 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border-strong rounded-md hover:bg-pw-subtle transition-colors cursor-pointer"
          >
            Select CSV File
          </button>
        </div>

        {uploadError && <ErrorState title="File validation error" message={uploadError} />}

        {selectedFile && (
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 px-4 py-3 bg-pw-subtle border border-pw-border rounded-md">
            <div className="flex items-center gap-3 min-w-0">
              <FileSpreadsheet className="w-5 h-5 text-pw-accent shrink-0" aria-hidden="true" />
              <div className="min-w-0">
                <p className="text-sm font-medium text-pw-ink truncate">{selectedFile.name}</p>
                <p className="text-xs font-mono text-pw-ink-muted">
                  {formatBytes(selectedFile.size)} · {CATEGORY_OPTIONS.find((c) => c.value === category)?.label}
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                onClick={() => {
                  setSelectedFile(null);
                  if (fileInputRef.current) fileInputRef.current.value = '';
                }}
                className="px-3 py-1.5 text-xs font-medium text-pw-ink-secondary bg-pw-surface border border-pw-border rounded-md hover:text-pw-danger cursor-pointer"
              >
                Remove
              </button>
              <button
                type="button"
                onClick={handleParseAndLoad}
                disabled={parsing}
                className="px-4 py-1.5 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
              >
                {parsing ? 'Processing…' : 'Upload & Validate'}
              </button>
            </div>
          </div>
        )}
      </section>

      {/* Dataset List */}
      <section className="space-y-3">
        <h2 className="text-sm font-display font-semibold text-pw-ink">
          Uploaded Datasets
        </h2>

        {datasets.length === 0 ? (
          <EmptyState
            icon={FileSpreadsheet}
            title="No datasets uploaded"
            description="Upload a CSV file above to inspect columns, map operational fields, and review data quality checks."
            compact
          />
        ) : (
          <div className="overflow-x-auto border border-pw-border rounded-lg bg-pw-surface">
            <table className="w-full text-left text-sm border-collapse">
              <thead>
                <tr className="bg-pw-subtle/80 border-b border-pw-border text-xs font-semibold text-pw-ink-secondary">
                  <th className="px-4 py-2.5">Dataset Name</th>
                  <th className="px-4 py-2.5">Category</th>
                  <th className="px-4 py-2.5 text-right">Records</th>
                  <th className="px-4 py-2.5 text-right">Completeness</th>
                  <th className="px-4 py-2.5">Quality</th>
                  <th className="px-4 py-2.5">Review</th>
                  <th className="px-4 py-2.5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-pw-border">
                {datasets.map((ds) => {
                  const meta = statusMeta(ds.validation.status);
                  const StatusIcon = meta.icon;
                  const isActive = ds.id === activeDatasetId;
                  return (
                    <tr key={ds.id} className={isActive ? 'bg-pw-accent-soft/50' : 'hover:bg-pw-subtle/40'}>
                      <td className="px-4 py-2.5 font-medium text-pw-ink whitespace-nowrap">
                        {ds.name}
                        {isActive && <span className="ml-2 text-[11px] font-normal text-pw-accent">(Active)</span>}
                      </td>
                      <td className="px-4 py-2.5 text-xs text-pw-ink-secondary capitalize whitespace-nowrap">
                        {ds.category}
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono tabular-nums text-xs">
                        {ds.recordCount.toLocaleString()}
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono tabular-nums text-xs">
                        {ds.validation.completenessPercent.toFixed(1)}%
                      </td>
                      <td className="px-4 py-2.5 whitespace-nowrap">
                        <span className={`inline-flex items-center gap-1.5 text-xs font-medium ${meta.color}`}>
                          <StatusIcon className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                          {meta.label}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 text-xs whitespace-nowrap">
                        <span className={ds.reviewStatus === 'ready_for_analysis' ? 'text-pw-accent font-medium' : 'text-pw-ink-muted'}>
                          {ds.reviewStatus === 'ready_for_analysis' ? 'Approved' : 'Needs review'}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => setActiveDatasetId(ds.id)}
                            className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded hover:bg-pw-subtle cursor-pointer"
                          >
                            <Eye className="w-3 h-3" aria-hidden="true" />
                            {isActive ? 'Inspecting' : 'Select'}
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmRemoveId(ds.id)}
                            aria-label={`Remove ${ds.name}`}
                            className="inline-flex items-center gap-1 px-2 py-1 text-xs font-medium text-pw-danger bg-pw-surface border border-pw-border rounded hover:bg-pw-danger-soft cursor-pointer"
                          >
                            <Trash2 className="w-3 h-3" aria-hidden="true" />
                            Remove
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Active Dataset Inspection, Column Mapping & Quality Checks */}
      <section className="space-y-5 pt-2 border-t border-pw-border">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-display font-semibold text-pw-ink">
              {inspectedDataset ? `Dataset Inspection: ${inspectedDataset.name}` : 'Dataset Inspection & Preview'}
            </h2>
            <p className="mt-0.5 text-xs text-pw-ink-muted font-mono">
              {inspectedDataset
                ? `Uploaded ${formatDateTime(inspectedDataset.uploadedAt, dateFormat, timeFormat)} · ${inspectedDataset.recordCount.toLocaleString()} rows · ${inspectedDataset.columnCount} columns`
                : 'No dataset selected — upload a CSV file above to inspect structure and data quality.'}
            </p>
          </div>
          <button
            type="button"
            onClick={handleToggleReviewed}
            disabled={
              !inspectedDataset ||
              (inspectedDataset.reviewStatus !== 'ready_for_analysis' &&
                inspectedDataset.validation?.analysisReady === false)
            }
            title={
              !inspectedDataset
                ? 'Upload a dataset first'
                : inspectedDataset.reviewStatus !== 'ready_for_analysis' &&
                    inspectedDataset.validation?.analysisReady === false
                  ? inspectedDataset.validation.readinessReason
                  : undefined
            }
            className={`inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer ${
              inspectedDataset?.reviewStatus === 'ready_for_analysis'
                ? 'bg-pw-accent-soft text-pw-accent border border-pw-accent-border'
                : 'bg-pw-accent text-white hover:bg-pw-accent-hover'
            }`}
          >
            <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
            {inspectedDataset?.reviewStatus === 'ready_for_analysis'
              ? 'Approved for Analysis'
              : 'Approve Dataset for Analysis'}
          </button>
        </div>

        {inspectedDataset && inspectedDataset.validation?.analysisReady === false && (
          <StatusNotice variant="warning" title="Dataset not ready for analysis">
            {inspectedDataset.validation.readinessReason}
          </StatusNotice>
        )}

        {inspectedDataset && (() => {
          const isBackendAnalyzed = Boolean(
            inspectedDataset.backendId &&
            inspectedDataset.backendIngested &&
            (inspectedDataset.backendIngestedCount || 0) > 0
          );
          return (
            <AdvisorInsightCard
              insightType="overview"
              triggerKey={
                isBackendAnalyzed
                  ? `${inspectedDataset.id}:${inspectedDataset.backendId}:${inspectedDataset.backendIngestedCount}`
                  : inspectedDataset.id
              }
              contextRefs={{
                facility_id: inspectedDataset.backendFacilityId || activeFacilityId,
                dataset_id: isBackendAnalyzed ? inspectedDataset.backendId : undefined,
              }}
              unavailableMessage={
                inspectedDataset.backendId && !isBackendAnalyzed
                  ? 'This CSV file was uploaded, but its records have not yet been validated and ingested into the database. Complete column mapping and ingestion before an automatic AI dataset summary can be generated.'
                  : null
              }
              heading="AI Advisor — Uploaded Dataset Summary"
              onAskFollowUp={outletContext.openAdvisor}
            />
          );
        })()}

        {/* Data Quality Summary */}
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-7 gap-3">
          {[
            { label: 'Total Records', value: inspectedDataset ? inspectedDataset.recordCount.toLocaleString() : '—' },
            { label: 'Valid Records', value: inspectedDataset ? (inspectedDataset.validation.validRecordCount ?? inspectedDataset.recordCount).toLocaleString() : '—' },
            { label: 'Invalid Records', value: inspectedDataset ? (inspectedDataset.validation.invalidRecordCount ?? 0).toLocaleString() : '—' },
            { label: 'Missing Values', value: inspectedDataset ? inspectedDataset.validation.totalMissingValues.toLocaleString() : '—' },
            { label: 'Duplicate Rows', value: inspectedDataset ? inspectedDataset.validation.duplicateRowCount.toLocaleString() : '—' },
            {
              label: 'Mapping Status',
              value: inspectedDataset
                ? inspectedDataset.validation.missingRequiredColumns.length === 0
                  ? 'Complete'
                  : `${inspectedDataset.validation.missingRequiredColumns.length} missing`
                : '—',
            },
            {
              label: 'Analysis Readiness',
              value: inspectedDataset
                ? inspectedDataset.validation.analysisReady
                  ? inspectedDataset.reviewStatus === 'ready_for_analysis'
                    ? 'Approved'
                    : 'Ready'
                  : 'Blocked'
                : '—',
            },
          ].map((item) => (
            <div key={item.label} className="p-3.5 bg-pw-surface border border-pw-border rounded-lg min-w-0">
              <p className="text-[11px] font-medium text-pw-ink-muted truncate" title={item.label}>{item.label}</p>
              <p className="mt-1 text-base font-mono font-semibold text-pw-ink tabular-nums truncate" title={item.value}>
                {item.value}
              </p>
            </div>
          ))}
        </div>

        {/* Interactive Column Mapping */}
        <section className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Columns className="w-4 h-4 text-pw-accent" aria-hidden="true" />
              <h3 className="text-sm font-display font-semibold text-pw-ink">
                Column Mapping
              </h3>
            </div>
            <span className="text-xs text-pw-ink-muted">
              Map CSV headers to PowerWise analytical fields
            </span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
            {MAPPING_FIELDS.map((field) => (
              <SelectField
                key={field.key}
                id={`map-${field.key}`}
                label={field.label}
                value={mappingDraft[field.key] || ''}
                disabled={!inspectedDataset}
                onChange={(e) =>
                  setMappingDraft((prev) => ({ ...prev, [field.key]: e.target.value }))
                }
                options={
                  inspectedDataset
                    ? [
                        { value: '', label: '— Not mapped —' },
                        ...inspectedDataset.headers.map((h) => ({ value: h, label: h })),
                      ]
                    : [{ value: '', label: '— Upload dataset first —' }]
                }
              />
            ))}
          </div>

          <button
            type="button"
            onClick={handleApplyMapping}
            disabled={!inspectedDataset || mappingBusy}
            className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer"
          >
            {mappingBusy ? 'Applying…' : 'Apply Column Mapping'}
          </button>
        </section>

        {/* Coverage & Validation Issues */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="p-4 bg-pw-surface border border-pw-border rounded-lg space-y-2 text-xs">
            <h3 className="text-sm font-display font-semibold text-pw-ink">Time Coverage &amp; Units</h3>
            <div className="flex justify-between gap-2 py-1 border-b border-pw-border">
              <span className="text-pw-ink-muted">Coverage Range</span>
              <span className="font-mono text-pw-ink">
                {inspectedDataset?.validation.coverageStart
                  ? `${formatDateOnly(inspectedDataset.validation.coverageStart, dateFormat)} – ${formatDateOnly(inspectedDataset.validation.coverageEnd, dateFormat)}`
                  : '—'}
              </span>
            </div>
            <div className="flex justify-between gap-2 py-1">
              <span className="text-pw-ink-muted">Energy Source Unit</span>
              <span className="font-mono text-pw-ink">
                {inspectedDataset ? inspectedDataset.validation.energySourceUnit : '—'}
              </span>
            </div>
          </div>

          <div className="p-4 bg-pw-surface border border-pw-border rounded-lg space-y-2 text-xs">
            <h3 className="text-sm font-display font-semibold text-pw-ink">Data Quality Issues</h3>
            {!inspectedDataset ? (
              <p className="text-pw-ink-muted py-1">
                No dataset uploaded yet. Structural, timestamp, duplicate, and numeric checks run upon upload.
              </p>
            ) : inspectedDataset.validation.issues.length === 0 ? (
              <p className="text-pw-accent py-1">
                All structural, timestamp, duplicate, and numeric quality checks passed.
              </p>
            ) : (
              <ul className="space-y-1.5 list-disc pl-4 text-pw-ink-secondary">
                {inspectedDataset.validation.issues.map((issue, i) => (
                  <li key={i}>{issue}</li>
                ))}
              </ul>
            )}
          </div>
        </div>

        {/* Sample Records Preview */}
        <div className="space-y-2">
          <h3 className="text-sm font-display font-semibold text-pw-ink">
            {inspectedDataset
              ? `CSV Preview (First ${inspectedDataset.sampleRecords.length} rows)`
              : 'CSV Preview'}
          </h3>
          <div className="overflow-x-auto border border-pw-border rounded-lg bg-pw-surface">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="bg-pw-subtle/80 border-b border-pw-border text-pw-ink-secondary font-semibold">
                  {(inspectedDataset
                    ? inspectedDataset.headers
                    : ['timestamp', 'energy_kwh', 'demand_kw', 'production_output', 'equipment', 'shift', 'tariff_rate', 'energy_cost']
                  ).map((h) => (
                    <th key={h} className="px-3.5 py-2.5 font-mono whitespace-nowrap">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-pw-border">
                {!inspectedDataset ? (
                  <tr>
                    <td colSpan={8} className="px-4 py-8 text-center text-pw-ink-muted">
                      Upload a dataset to preview records and verify column alignment.
                    </td>
                  </tr>
                ) : (
                  inspectedDataset.sampleRecords.map((rec) => (
                    <tr key={rec.id}>
                      {inspectedDataset.headers.map((h) => (
                        <td key={h} className="px-3.5 py-2 font-mono whitespace-nowrap text-pw-ink">
                          {rec.raw[h] !== '' ? rec.raw[h] : <span className="text-pw-ink-muted italic">empty</span>}
                        </td>
                      ))}
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <ConfirmDialog
        open={Boolean(confirmRemoveId)}
        title="Remove dataset?"
        message={`This removes "${pendingRemoval?.name || ''}" from the current session. Your original file on disk will not be affected.`}
        confirmLabel="Remove Dataset"
        onCancel={() => setConfirmRemoveId(null)}
        onConfirm={() => {
          if (confirmRemoveId) removeDataset(confirmRemoveId);
          setConfirmRemoveId(null);
        }}
      />
    </div>
  );
}

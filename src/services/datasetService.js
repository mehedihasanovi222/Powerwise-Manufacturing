import { apiRequest, buildOrgPath, buildQueryString } from './api.js';

/**
 * Canonical FastAPI dataset upload, validation, mapping, and ingestion service
 * (/api/v1/organizations/{organization_id}/datasets/*).
 */
export const datasetService = {
  listDatasets(params = {}, organizationId = null) {
    const path = buildOrgPath(`/datasets${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  getDataset(datasetId, params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/datasets/${encodeURIComponent(datasetId)}${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },

  uploadDataset(formData, organizationId = null) {
    const path = buildOrgPath('/datasets/upload', organizationId);
    return apiRequest(path, {
      method: 'POST',
      body: formData,
    });
  },

  updateDataset(datasetId, payload, organizationId = null) {
    return apiRequest(buildOrgPath(`/datasets/${encodeURIComponent(datasetId)}`, organizationId), {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  updateMapping(datasetId, payload, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/datasets/${encodeURIComponent(datasetId)}/mapping`, organizationId),
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },

  ingestDataset(datasetId, payload = null, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/datasets/${encodeURIComponent(datasetId)}/ingest`, organizationId),
      {
        method: 'POST',
        ...(payload ? { body: JSON.stringify(payload) } : {}),
      }
    );
  },

  getDatasetHistory(datasetId, params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/datasets/${encodeURIComponent(datasetId)}/history${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },

  getDatasetQuality(datasetId, params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/datasets/${encodeURIComponent(datasetId)}/quality${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },

  archiveDataset(datasetId, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/datasets/${encodeURIComponent(datasetId)}/archive`, organizationId),
      { method: 'POST' }
    );
  },

  deleteDataset(datasetId, organizationId = null) {
    return apiRequest(buildOrgPath(`/datasets/${encodeURIComponent(datasetId)}`, organizationId), {
      method: 'DELETE',
    });
  },
};

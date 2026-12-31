import { apiDownload, apiRequest, buildOrgPath, buildQueryString } from './api.js';

/**
 * Canonical FastAPI reports and safe export service
 * (/api/v1/organizations/{organization_id}/reports/*).
 */
export const reportService = {
  listReports(params = {}, organizationId = null) {
    const path = buildOrgPath(`/reports${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  getReport(reportId, params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/reports/${encodeURIComponent(reportId)}${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },

  createReport(payload, organizationId = null) {
    return apiRequest(buildOrgPath('/reports', organizationId), {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  updateReport(reportId, payload, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/reports/${encodeURIComponent(reportId)}`, organizationId),
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },

  archiveReport(reportId, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/reports/${encodeURIComponent(reportId)}/archive`, organizationId),
      { method: 'POST' }
    );
  },

  generateExport(reportId, exportFormat = null, organizationId = null) {
    const qs = buildQueryString(exportFormat ? { export_format: exportFormat } : {});
    return apiRequest(
      buildOrgPath(`/reports/${encodeURIComponent(reportId)}/generate-export${qs}`, organizationId),
      { method: 'POST' }
    );
  },

  downloadExport(reportId, params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/reports/${encodeURIComponent(reportId)}/export${buildQueryString(params)}`,
      organizationId
    );
    return apiDownload(path);
  },
};

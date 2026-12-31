import { apiRequest, buildOrgPath, buildQueryString } from './api.js';

/**
 * Canonical FastAPI energy records and descriptive analytics service
 * (/api/v1/organizations/{organization_id}/energy/*).
 */
export const energyService = {
  listRecords(params = {}, organizationId = null) {
    const path = buildOrgPath(`/energy/records${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  getRecord(recordId, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/energy/records/${encodeURIComponent(recordId)}`, organizationId),
      { method: 'GET' }
    );
  },

  createRecord(payload, organizationId = null) {
    return apiRequest(buildOrgPath('/energy/records', organizationId), {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  updateRecord(recordId, payload, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/energy/records/${encodeURIComponent(recordId)}`, organizationId),
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },

  getSummary(params = {}, organizationId = null) {
    const path = buildOrgPath(`/energy/analytics/summary${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  getTimeSeries(params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/energy/analytics/time-series${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },

  getBreakdowns(params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/energy/analytics/breakdowns${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },

  listSnapshots(params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/energy/analytics/snapshots${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },
};

import { apiRequest, buildOrgPath, buildQueryString } from './api.js';

/**
 * Canonical FastAPI anomaly runs and events persistence service
 * (/api/v1/organizations/{organization_id}/anomalies/*).
 */
export const anomalyService = {
  createRun(payload, organizationId = null) {
    return apiRequest(buildOrgPath('/anomalies/runs', organizationId), {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  listRuns(params = {}, organizationId = null) {
    const path = buildOrgPath(`/anomalies/runs${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  getRun(runId, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/anomalies/runs/${encodeURIComponent(runId)}`, organizationId),
      { method: 'GET' }
    );
  },

  updateRun(runId, payload, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/anomalies/runs/${encodeURIComponent(runId)}`, organizationId),
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },

  addRunEvents(runId, events, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/anomalies/runs/${encodeURIComponent(runId)}/events`, organizationId),
      {
        method: 'POST',
        body: JSON.stringify({ events }),
      }
    );
  },

  listRunEvents(runId, params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/anomalies/runs/${encodeURIComponent(runId)}/events${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },

  listEvents(params = {}, organizationId = null) {
    const path = buildOrgPath(`/anomalies/events${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  getEvent(eventId, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/anomalies/events/${encodeURIComponent(eventId)}`, organizationId),
      { method: 'GET' }
    );
  },

  reviewEvent(eventId, payload, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/anomalies/events/${encodeURIComponent(eventId)}`, organizationId),
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },
};

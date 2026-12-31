import { apiRequest, buildOrgPath, buildQueryString } from './api.js';

/**
 * Canonical FastAPI forecasting and ML model registry service.
 * Note: ML inference strictly supports one-step-ahead next-hour prediction only
 * via POST /organizations/{organization_id}/forecasts/predict-next-hour.
 */
export const forecastService = {
  listModels(params = {}, organizationId = null) {
    const path = buildOrgPath(`/ml-models${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  predictNextHour(payload, organizationId = null) {
    return apiRequest(buildOrgPath('/forecasts/predict-next-hour', organizationId), {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  createRun(payload, organizationId = null) {
    return apiRequest(buildOrgPath('/forecasts/runs', organizationId), {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  listRuns(params = {}, organizationId = null) {
    const path = buildOrgPath(`/forecasts/runs${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  getRun(runId, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/forecasts/runs/${encodeURIComponent(runId)}`, organizationId),
      { method: 'GET' }
    );
  },

  updateRun(runId, payload, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/forecasts/runs/${encodeURIComponent(runId)}`, organizationId),
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },

  addRunPoints(runId, points, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/forecasts/runs/${encodeURIComponent(runId)}/points`, organizationId),
      {
        method: 'POST',
        body: JSON.stringify({ points }),
      }
    );
  },

  listRunPoints(runId, params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/forecasts/runs/${encodeURIComponent(runId)}/points${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },
};

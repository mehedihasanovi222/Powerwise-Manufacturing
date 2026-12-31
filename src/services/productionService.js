import { apiRequest, buildOrgPath, buildQueryString } from './api.js';

/**
 * Canonical FastAPI production orders, queue, and scheduling runs service
 * (/api/v1/organizations/{organization_id}/production/* and /schedules/*).
 */
export const productionService = {
  // Production Orders
  createOrder(payload, organizationId = null) {
    return apiRequest(buildOrgPath('/production/orders', organizationId), {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  listOrders(params = {}, organizationId = null) {
    const path = buildOrgPath(`/production/orders${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  getOrder(orderId, params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/production/orders/${encodeURIComponent(orderId)}${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },

  updateOrder(orderId, payload, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/production/orders/${encodeURIComponent(orderId)}`, organizationId),
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },

  archiveOrder(orderId, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/production/orders/${encodeURIComponent(orderId)}/archive`, organizationId),
      { method: 'POST' }
    );
  },

  // Queue
  listQueue(params = {}, organizationId = null) {
    const path = buildOrgPath(`/production/queue${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  addQueueItem(payload, organizationId = null) {
    return apiRequest(buildOrgPath('/production/queue', organizationId), {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  reorderQueue(payload, organizationId = null) {
    return apiRequest(buildOrgPath('/production/queue/reorder', organizationId), {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  updateQueueItem(itemId, payload, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/production/queue/${encodeURIComponent(itemId)}`, organizationId),
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },

  removeQueueItem(itemId, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/production/queue/${encodeURIComponent(itemId)}`, organizationId),
      { method: 'DELETE' }
    );
  },

  // Schedules
  createScheduleRun(payload, organizationId = null) {
    return apiRequest(buildOrgPath('/schedules/runs', organizationId), {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  listScheduleRuns(params = {}, organizationId = null) {
    const path = buildOrgPath(`/schedules/runs${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  getScheduleRun(runId, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/schedules/runs/${encodeURIComponent(runId)}`, organizationId),
      { method: 'GET' }
    );
  },

  updateScheduleRun(runId, payload, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/schedules/runs/${encodeURIComponent(runId)}`, organizationId),
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },

  listAlternatives(runId, params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/schedules/runs/${encodeURIComponent(runId)}/alternatives${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },

  listSlots(runId, params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/schedules/runs/${encodeURIComponent(runId)}/slots${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },

  createImpactComparison(runId, payload, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/schedules/runs/${encodeURIComponent(runId)}/impact-comparisons`, organizationId),
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    );
  },

  listImpactComparisons(params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/schedules/impact-comparisons${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },
};

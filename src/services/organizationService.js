import { apiRequest, buildOrgPath, buildQueryString } from './api.js';

/**
 * Canonical FastAPI organization, facility, membership, settings, preference, and notification service.
 */
export const organizationService = {
  listMyOrganizations() {
    return apiRequest('/organizations', { method: 'GET' });
  },

  getOrganization(organizationId = null) {
    return apiRequest(buildOrgPath('', organizationId), { method: 'GET' });
  },

  updateOrganization(payload, organizationId = null) {
    return apiRequest(buildOrgPath('', organizationId), {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  listMemberships(params = {}, organizationId = null) {
    const path = buildOrgPath(`/memberships${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  listFacilities(params = {}, organizationId = null) {
    const path = buildOrgPath(`/facilities${buildQueryString(params)}`, organizationId);
    return apiRequest(path, { method: 'GET' });
  },

  createFacility(payload, organizationId = null) {
    return apiRequest(buildOrgPath('/facilities', organizationId), {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  getFacility(facilityId, params = {}, organizationId = null) {
    const path = buildOrgPath(
      `/facilities/${encodeURIComponent(facilityId)}${buildQueryString(params)}`,
      organizationId
    );
    return apiRequest(path, { method: 'GET' });
  },

  updateFacility(facilityId, payload, organizationId = null) {
    return apiRequest(buildOrgPath(`/facilities/${encodeURIComponent(facilityId)}`, organizationId), {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  getFacilitySettings(facilityId, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/facilities/${encodeURIComponent(facilityId)}/settings`, organizationId),
      { method: 'GET' }
    );
  },

  updateFacilitySettings(facilityId, payload, organizationId = null) {
    return apiRequest(
      buildOrgPath(`/facilities/${encodeURIComponent(facilityId)}/settings`, organizationId),
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },

  getPreferences() {
    return apiRequest('/preferences', { method: 'GET' });
  },

  updatePreferences(payload) {
    return apiRequest('/preferences', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  resetPreferences() {
    return apiRequest('/preferences/reset', { method: 'POST' });
  },

  listNotifications(params = {}) {
    return apiRequest(`/notifications${buildQueryString(params)}`, { method: 'GET' });
  },

  markNotificationRead(notificationId) {
    return apiRequest(`/notifications/${encodeURIComponent(notificationId)}/read`, {
      method: 'POST',
    });
  },

  markAllNotificationsRead(organizationId = null) {
    return apiRequest('/notifications/read-all', {
      method: 'POST',
      body: JSON.stringify(organizationId ? { organization_id: organizationId } : {}),
    });
  },

  deleteNotification(notificationId) {
    return apiRequest(`/notifications/${encodeURIComponent(notificationId)}`, {
      method: 'DELETE',
    });
  },
};

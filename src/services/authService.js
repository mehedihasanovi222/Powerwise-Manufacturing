import { apiRequest } from './api.js';

/**
 * Canonical FastAPI authentication service (/api/v1/auth/*).
 * Tokens returned by login/register are kept exclusively in memory by AuthContext.
 */
export const authService = {
  register({ email, password, fullName, jobTitle = null, organizationName = null }) {
    const payload = {
      email: String(email || '').trim(),
      password: String(password || ''),
      full_name: String(fullName || '').trim(),
    };
    if (jobTitle && String(jobTitle).trim() !== '') {
      payload.job_title = String(jobTitle).trim();
    }
    if (organizationName && String(organizationName).trim() !== '') {
      payload.organization_name = String(organizationName).trim();
    }
    return apiRequest('/auth/register', {
      method: 'POST',
      body: JSON.stringify(payload),
      authToken: null,
      skipAuthRedirect: true,
    });
  },

  login({ email, password }) {
    return apiRequest('/auth/login', {
      method: 'POST',
      body: JSON.stringify({
        email: String(email || '').trim(),
        password: String(password || ''),
      }),
      authToken: null,
      skipAuthRedirect: true,
    });
  },

  getMe(explicitToken = undefined) {
    return apiRequest('/auth/me', {
      method: 'GET',
      ...(explicitToken !== undefined ? { authToken: explicitToken } : {}),
    });
  },

  logout(explicitToken = undefined) {
    return apiRequest('/auth/logout', {
      method: 'POST',
      ...(explicitToken !== undefined ? { authToken: explicitToken } : {}),
      skipAuthRedirect: true,
    });
  },

  requestPasswordReset(email) {
    return apiRequest('/auth/password-reset', {
      method: 'POST',
      body: JSON.stringify({ email: String(email || '').trim() }),
      authToken: null,
      skipAuthRedirect: true,
    });
  },

  getOrganizationAccess(organizationId) {
    return apiRequest(`/auth/organizations/${encodeURIComponent(organizationId)}/access`, {
      method: 'GET',
    });
  },
};

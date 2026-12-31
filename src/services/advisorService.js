import {
  apiRequest,
  getActiveOrganizationId,
  getAuthToken,
  isBackendConfigured,
  ServiceUnavailableError,
} from './api.js';

const ADVISOR_TIMEOUT_MS = 55000;
export const MAX_STATELESS_HISTORY_TURNS = 12;

function requireAdvisorPath(suffix, explicitOrgId = null) {
  if (!isBackendConfigured()) {
    throw new ServiceUnavailableError(
      'PowerWise AI Advisor requires the FastAPI backend (VITE_API_BASE_URL is not configured).',
      'BACKEND_NOT_CONFIGURED',
      suffix
    );
  }
  const token = getAuthToken();
  if (!token) {
    throw new ServiceUnavailableError(
      'Sign in with an active organization account to use the PowerWise AI Advisor.',
      'AUTH_REQUIRED',
      suffix,
      401
    );
  }
  const orgId = explicitOrgId || getActiveOrganizationId();
  if (!orgId) {
    throw new ServiceUnavailableError(
      'An active organization context is required to query the PowerWise AI Advisor.',
      'ORGANIZATION_REQUIRED',
      suffix,
      400
    );
  }
  return `/organizations/${encodeURIComponent(orgId)}/advisor${suffix}`;
}

/**
 * Clean empty/non-string values from context references before sending to FastAPI.
 * Only UUID/string IDs issued by the backend should be passed.
 */
export function sanitizeContextRefs(refs = {}) {
  const allowedKeys = [
    'facility_id',
    'dataset_id',
    'forecast_run_id',
    'anomaly_run_id',
    'schedule_run_id',
  ];
  const cleaned = {};
  for (const key of allowedKeys) {
    const val = refs?.[key];
    if (typeof val === 'string' && val.trim() !== '') {
      cleaned[key] = val.trim();
    }
  }
  return cleaned;
}

/**
 * Canonical PowerWise AI Advisor API client targeting the FastAPI backend.
 * Never calls Gemini directly from the browser and never returns fabricated responses.
 */
export const advisorService = {
  async getStatus(organizationId = null) {
    const path = requireAdvisorPath('/status', organizationId);
    return apiRequest(path, { method: 'GET', timeoutMs: ADVISOR_TIMEOUT_MS });
  },

  async generateInsight({ insightType = 'forecast', contextRefs = {}, organizationId = null }) {
    const path = requireAdvisorPath('/insights', organizationId);
    return apiRequest(path, {
      method: 'POST',
      timeoutMs: ADVISOR_TIMEOUT_MS,
      body: JSON.stringify({
        insight_type: insightType,
        context_refs: sanitizeContextRefs(contextRefs),
      }),
    });
  },

  async sendChatMessage({
    message,
    history = [],
    conversationId = null,
    contextRefs = {},
    organizationId = null,
  }) {
    const path = requireAdvisorPath('/chat', organizationId);
    const boundedHistory = Array.isArray(history)
      ? history
          .filter(
            (turn) =>
              turn &&
              (turn.role === 'user' || turn.role === 'assistant') &&
              typeof turn.content === 'string' &&
              turn.content.trim() !== ''
          )
          .slice(-MAX_STATELESS_HISTORY_TURNS)
          .map((turn) => ({
            role: turn.role,
            content: turn.content.trim().slice(0, 2000),
          }))
      : [];

    const payload = {
      message: String(message || '').trim(),
      history: boundedHistory,
      context_refs: sanitizeContextRefs(contextRefs),
    };
    if (typeof conversationId === 'string' && conversationId.trim() !== '') {
      payload.conversation_id = conversationId.trim();
    }

    return apiRequest(path, {
      method: 'POST',
      timeoutMs: ADVISOR_TIMEOUT_MS,
      body: JSON.stringify(payload),
    });
  },
};

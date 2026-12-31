import { useState, useEffect, useCallback, useRef } from 'react';
import { Link } from 'react-router-dom';
import {
  Sparkles,
  RefreshCw,
  MessageSquare,
  AlertCircle,
  CheckCircle2,
  Lightbulb,
  HelpCircle,
} from 'lucide-react';
import { advisorService, sanitizeContextRefs } from '../../services/advisorService.js';
import { isAuthenticatedApiReady, isBackendConfigured } from '../../services/api.js';
import { useAuth } from '../../context/AuthContext.jsx';
import { StatusNotice } from '../common/StatusNotice.jsx';

const PRIORITY_STYLES = {
  high: 'text-pw-danger bg-pw-danger-soft border-pw-danger-border',
  medium: 'text-pw-warn bg-pw-warn-soft border-pw-warn-border',
  low: 'text-pw-accent bg-pw-accent-soft border-pw-accent-border',
};

const REQUIRED_RUN_REF_BY_TYPE = {
  overview: 'dataset_id',
  forecast: 'forecast_run_id',
  anomaly: 'anomaly_run_id',
  schedule: 'schedule_run_id',
};

/**
 * Proactive AI Insight panel that automatically requests a grounded backend explanation
 * whenever a new persisted analysis result exists AND an authenticated FastAPI session is active.
 * Never sends browser-local IDs and never fabricates fallback insights.
 */
export function AdvisorInsightCard({
  insightType = 'forecast',
  triggerKey = null,
  contextRefs = {},
  heading = 'AI Advisor Explanation',
  onAskFollowUp = null,
  unavailableMessage = null,
}) {
  const { isAuthenticated, activeOrganizationId } = useAuth();
  const [insight, setInsight] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const lastFetchedKeyRef = useRef(null);

  const backendConfigured = isBackendConfigured();
  const apiReady = backendConfigured && isAuthenticated && Boolean(activeOrganizationId) && isAuthenticatedApiReady();

  const cleanedRefs = sanitizeContextRefs(contextRefs);
  const refsJson = JSON.stringify(cleanedRefs);
  const requiredRefKey = REQUIRED_RUN_REF_BY_TYPE[insightType] || null;
  const hasRequiredPersistedRef = requiredRefKey ? Boolean(cleanedRefs[requiredRefKey]) : Object.keys(cleanedRefs).length > 0;
  const canFetchInsight = apiReady && hasRequiredPersistedRef;

  const fetchInsight = useCallback(async () => {
    if (!triggerKey) return;
    if (!canFetchInsight) {
      setInsight(null);
      setError(null);
      setLoading(false);
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const parsedRefs = JSON.parse(refsJson);
      const data = await advisorService.generateInsight({
        insightType,
        contextRefs: parsedRefs,
      });
      setInsight(data);
    } catch (err) {
      setInsight(null);
      setError({
        code: err?.code || 'ADVISOR_ERROR',
        message: err?.message || 'Unable to generate an AI insight at this time.',
      });
    } finally {
      setLoading(false);
    }
  }, [insightType, triggerKey, refsJson, canFetchInsight]);

  useEffect(() => {
    if (!triggerKey) {
      setInsight(null);
      setError(null);
      lastFetchedKeyRef.current = null;
      return;
    }
    if (!canFetchInsight) {
      setInsight(null);
      setError(null);
      lastFetchedKeyRef.current = null;
      return;
    }
    const requestKey = `${activeOrganizationId}:${insightType}:${triggerKey}:${refsJson}`;
    if (lastFetchedKeyRef.current === requestKey) return;
    lastFetchedKeyRef.current = requestKey;
    fetchInsight();
  }, [activeOrganizationId, insightType, triggerKey, refsJson, canFetchInsight, fetchInsight]);

  if (!triggerKey) {
    return null;
  }

  return (
    <section
      className="bg-pw-surface border border-pw-border rounded-lg p-5 space-y-4"
      aria-label={heading}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0">
          <span className="flex items-center justify-center w-7 h-7 rounded-md bg-pw-accent-soft text-pw-accent border border-pw-accent-border shrink-0">
            <Sparkles className="w-4 h-4" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <h2 className="text-sm font-display font-semibold text-pw-ink truncate">{heading}</h2>
            <p className="text-xs text-pw-ink-muted">
              Grounded explanation from PowerWise backend data · separates facts, suggestions, and uncertainty
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {canFetchInsight && (
            <button
              type="button"
              onClick={fetchInsight}
              disabled={loading}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-pw-ink bg-pw-subtle border border-pw-border rounded-md hover:bg-[#E6EAE6] disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
              Refresh
            </button>
          )}
          {onAskFollowUp && (
            <button
              type="button"
              onClick={() =>
                onAskFollowUp(
                  `Explain this ${insightType} result in plain language and highlight what I should check next.`,
                  cleanedRefs
                )
              }
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover"
            >
              <MessageSquare className="w-3.5 h-3.5" aria-hidden="true" />
              Ask Advisor
            </button>
          )}
        </div>
      </div>

      {!apiReady ? (
        <StatusNotice
          variant="info"
          title={
            backendConfigured
              ? 'Sign-in required for automatic AI insights'
              : 'Backend AI Advisor not connected'
          }
        >
          {backendConfigured ? (
            <>
              Automatic AI explanations are generated exclusively by the authenticated PowerWise
              backend. <Link to="/login" className="underline font-medium">Sign in</Link> with an
              active organization account to enable grounded insights for persisted runs.
            </>
          ) : (
            'Automatic AI explanations require the PowerWise FastAPI backend (VITE_API_BASE_URL) with server-side GEMINI_API_KEY configured. No simulated insights are generated in browser-only mode.'
          )}
        </StatusNotice>
      ) : !hasRequiredPersistedRef ? (
        <StatusNotice
          variant="info"
          title="Saved backend record required for AI explanation"
        >
          {unavailableMessage || (
            <>
              This {insightType} result is currently only in your browser session. Ensure an active
              facility is selected and the dataset/run is saved to the backend database before the AI
              Advisor can explain it.
            </>
          )}
        </StatusNotice>
      ) : loading ? (
        <div className="flex items-center gap-2.5 text-xs text-pw-ink-secondary py-2" role="status">
          <RefreshCw className="w-4 h-4 animate-spin text-pw-accent" aria-hidden="true" />
          Generating grounded explanation from backend records...
        </div>
      ) : error ? (
        <div
          className="flex items-start gap-2.5 p-3.5 rounded-md border border-pw-warn-border bg-pw-warn-soft text-xs text-pw-warn"
          role="alert"
        >
          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <div className="space-y-1">
            <p className="font-medium">Unable to generate AI insight ({error.code})</p>
            <p className="text-pw-ink-secondary leading-relaxed">{error.message}</p>
          </div>
        </div>
      ) : insight ? (
        <div className="space-y-4">
          <div className="space-y-1">
            <h3 className="text-sm font-semibold text-pw-ink">{insight.title}</h3>
            <p className="text-sm text-pw-ink-secondary leading-relaxed">
              {insight.plain_language_summary}
            </p>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="rounded-md border border-pw-border bg-pw-subtle/50 p-3.5 space-y-2">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-pw-ink">
                <CheckCircle2 className="w-3.5 h-3.5 text-pw-accent" aria-hidden="true" />
                Verified Facts
              </div>
              {insight.verified_facts?.length > 0 ? (
                <ul className="space-y-1.5 text-xs text-pw-ink-secondary list-disc pl-4 leading-relaxed">
                  {insight.verified_facts.map((fact, idx) => (
                    <li key={idx}>{fact}</li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-pw-ink-muted">No verified facts returned.</p>
              )}
            </div>

            <div className="rounded-md border border-pw-border bg-pw-subtle/50 p-3.5 space-y-2">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-pw-ink">
                <HelpCircle className="w-3.5 h-3.5 text-pw-warn" aria-hidden="true" />
                Uncertainty &amp; Limitations
              </div>
              {insight.uncertainty_and_limitations?.length > 0 ? (
                <ul className="space-y-1.5 text-xs text-pw-ink-secondary list-disc pl-4 leading-relaxed">
                  {insight.uncertainty_and_limitations.map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-pw-ink-muted">No limitations listed.</p>
              )}
            </div>
          </div>

          {insight.implications && (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              {[
                { label: 'Energy Implications', value: insight.implications.energy },
                { label: 'Cost Implications', value: insight.implications.cost },
                { label: 'Production Implications', value: insight.implications.production },
              ].map(({ label, value }) => (
                <div key={label} className="rounded-md border border-pw-border p-3 space-y-1">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-pw-ink-muted">
                    {label}
                  </p>
                  <p className="text-xs text-pw-ink-secondary leading-relaxed">
                    {value || 'Backing data unavailable.'}
                  </p>
                </div>
              ))}
            </div>
          )}

          {insight.recommendations?.length > 0 && (
            <div className="space-y-2">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-pw-ink">
                <Lightbulb className="w-3.5 h-3.5 text-pw-accent" aria-hidden="true" />
                Practical Recommendations
              </div>
              <div className="space-y-2">
                {insight.recommendations.map((rec, idx) => (
                  <div
                    key={idx}
                    className="rounded-md border border-pw-border p-3 flex flex-col sm:flex-row sm:items-start justify-between gap-2"
                  >
                    <div className="space-y-1 min-w-0">
                      <p className="text-xs font-semibold text-pw-ink">{rec.action}</p>
                      <p className="text-xs text-pw-ink-secondary leading-relaxed">{rec.rationale}</p>
                      <p className="text-[11px] text-pw-ink-muted">
                        Basis: <span className="font-mono">{rec.basis}</span>
                        {rec.expected_impact ? ` · Potential impact: ${rec.expected_impact}` : ''}
                      </p>
                    </div>
                    <span
                      className={`inline-flex items-center px-2 py-0.5 text-[11px] font-medium rounded border capitalize shrink-0 self-start ${
                        PRIORITY_STYLES[rec.priority] || PRIORITY_STYLES.medium
                      }`}
                    >
                      {rec.priority}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="pt-2 border-t border-pw-border flex flex-wrap items-center justify-between gap-2 text-[11px] text-pw-ink-muted">
            <span>
              Sources: {insight.data_sources_used?.join(', ') || 'none'}
              {insight.unavailable_data?.length > 0
                ? ` · Unavailable: ${insight.unavailable_data.slice(0, 4).join(', ')}`
                : ''}
            </span>
            <span className="font-mono">
              {insight.model_used} · {insight.history_storage_mode}
            </span>
          </div>
        </div>
      ) : null}
    </section>
  );
}

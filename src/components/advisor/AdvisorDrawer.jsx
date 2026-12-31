import { useState, useEffect, useRef, useCallback } from 'react';
import { Link } from 'react-router-dom';
import {
  X,
  Send,
  Sparkles,
  RotateCcw,
  AlertCircle,
  CheckCircle2,
  Lightbulb,
  HelpCircle,
} from 'lucide-react';
import { advisorService, MAX_STATELESS_HISTORY_TURNS } from '../../services/advisorService.js';
import { isAuthenticatedApiReady, isBackendConfigured } from '../../services/api.js';
import { useAuth } from '../../context/AuthContext.jsx';
import { StatusNotice } from '../common/StatusNotice.jsx';

const STARTER_PROMPTS = [
  'What does my latest energy forecast mean in simple language?',
  'Are there any high-severity anomalies or disruptions I should review?',
  'Which cost or schedule data is currently missing for better advice?',
];

export function AdvisorDrawer({
  open,
  onClose,
  initialPrompt = '',
  onClearInitialPrompt,
  contextRefs = {},
}) {
  const { isAuthenticated, activeOrganizationId } = useAuth();
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState('');
  const [conversationId, setConversationId] = useState(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const bottomRef = useRef(null);
  const textareaRef = useRef(null);

  const backendConfigured = isBackendConfigured();
  const apiReady = backendConfigured && isAuthenticated && Boolean(activeOrganizationId) && isAuthenticatedApiReady();
  const refsJson = JSON.stringify(contextRefs || {});

  useEffect(() => {
    if (!open) return;
    const handleKey = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [open, onClose]);

  useEffect(() => {
    if (open && initialPrompt) {
      setInput(initialPrompt);
      if (onClearInitialPrompt) onClearInitialPrompt();
      setTimeout(() => textareaRef.current?.focus(), 50);
    } else if (open) {
      setTimeout(() => textareaRef.current?.focus(), 50);
    }
  }, [open, initialPrompt, onClearInitialPrompt]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, sending]);

  useEffect(() => {
    setMessages([]);
    setConversationId(null);
    setError(null);
  }, [activeOrganizationId, isAuthenticated]);

  const handleReset = () => {
    setMessages([]);
    setConversationId(null);
    setError(null);
    setInput('');
  };

  const sendMessage = useCallback(
    async (rawText) => {
      const text = String(rawText ?? input).trim();
      if (!text || sending) return;

      if (!isAuthenticatedApiReady()) {
        setError({
          code: isBackendConfigured() ? 'AUTH_REQUIRED' : 'BACKEND_NOT_CONFIGURED',
          message: isBackendConfigured()
            ? 'Please sign in with an active organization account before asking the AI Advisor.'
            : 'PowerWise AI Advisor requires VITE_API_BASE_URL pointing to the FastAPI backend.',
        });
        return;
      }

      setError(null);
      setInput('');
      const priorHistory = messages
        .slice(-MAX_STATELESS_HISTORY_TURNS)
        .map((m) => ({ role: m.role, content: m.content }));

      setMessages((prev) => [
        ...prev,
        {
          id: `u-${Date.now()}`,
          role: 'user',
          content: text,
        },
      ]);
      setSending(true);

      try {
        const parsedRefs = JSON.parse(refsJson);
        const reply = await advisorService.sendChatMessage({
          message: text,
          history: priorHistory,
          conversationId,
          contextRefs: parsedRefs,
        });
        setConversationId(reply.conversation_id || conversationId);
        setMessages((prev) => [
          ...prev,
          {
            id: `a-${Date.now()}`,
            role: 'assistant',
            content: reply.answer,
            verifiedFacts: reply.verified_facts || [],
            suggestions: reply.suggestions || [],
            limitations: reply.uncertainty_and_limitations || [],
            followUpPrompts: reply.follow_up_prompts || [],
            dataSourcesUsed: reply.data_sources_used || [],
            unavailableData: reply.unavailable_data || [],
            modelUsed: reply.model_used,
          },
        ]);
      } catch (err) {
        setError({
          code: err?.code || 'ADVISOR_ERROR',
          message: err?.message || 'Unable to reach the AI Advisor right now.',
        });
      } finally {
        setSending(false);
      }
    },
    [input, sending, messages, conversationId, refsJson]
  );

  const handleSubmit = (e) => {
    e.preventDefault();
    sendMessage(input);
  };

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end no-print"
      role="dialog"
      aria-modal="true"
      aria-label="PowerWise AI Advisor"
    >
      <div
        className="fixed inset-0 bg-pw-ink/35"
        onClick={onClose}
        aria-hidden="true"
      />

      <aside className="relative z-10 flex flex-col w-full max-w-md bg-pw-surface border-l border-pw-border shadow-xl h-full">
        {/* Header */}
        <div className="flex items-center justify-between gap-3 px-5 py-3.5 border-b border-pw-border shrink-0">
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="flex items-center justify-center w-8 h-8 rounded-md bg-pw-accent text-white shrink-0">
              <Sparkles className="w-4 h-4" aria-hidden="true" />
            </span>
            <div className="min-w-0">
              <h2 className="text-sm font-display font-semibold text-pw-ink truncate">
                PowerWise AI Advisor
              </h2>
              <p className="text-[11px] text-pw-ink-muted truncate">
                Grounded Q&amp;A · session context (stateless Phase 1)
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            {messages.length > 0 && (
              <button
                type="button"
                onClick={handleReset}
                title="Start a new conversation"
                aria-label="Start a new conversation"
                className="p-1.5 text-pw-ink-muted hover:text-pw-ink hover:bg-pw-subtle rounded-md"
              >
                <RotateCcw className="w-4 h-4" />
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              aria-label="Close AI Advisor"
              className="p-1.5 text-pw-ink-muted hover:text-pw-ink hover:bg-pw-subtle rounded-md"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Message List */}
        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-4">
          {!apiReady && (
            <StatusNotice
              variant="info"
              title={
                backendConfigured
                  ? 'Authentication required'
                  : 'Backend service not configured'
              }
            >
              {backendConfigured ? (
                <>
                  The AI Advisor uses your authenticated organization session on the FastAPI
                  backend. <Link to="/login" onClick={onClose} className="underline font-medium">Sign in</Link> to start a grounded conversation.
                </>
              ) : (
                'Set VITE_API_BASE_URL to connect to the FastAPI backend with server-side GEMINI_API_KEY configured. No mock chat responses are generated in browser-only mode.'
              )}
            </StatusNotice>
          )}

          {messages.length === 0 && (
            <div className="space-y-3 pt-2">
              <p className="text-xs text-pw-ink-secondary leading-relaxed">
                Ask questions about your persisted forecasts, energy consumption, costs, production
                orders, equipment, disruptions, or scheduling options. Responses are restricted to
                verified backend records and never invent predictions.
              </p>
              <div className="space-y-2">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-pw-ink-muted">
                  Suggested questions
                </p>
                {STARTER_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    disabled={!apiReady}
                    onClick={() => sendMessage(prompt)}
                    className="w-full text-left px-3 py-2 text-xs text-pw-ink bg-pw-subtle border border-pw-border rounded-md hover:border-pw-accent/50 hover:bg-pw-accent-soft/40 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((msg) =>
            msg.role === 'user' ? (
              <div key={msg.id} className="flex justify-end">
                <div className="max-w-[85%] rounded-lg bg-pw-accent text-white px-3.5 py-2.5 text-xs leading-relaxed whitespace-pre-wrap">
                  {msg.content}
                </div>
              </div>
            ) : (
              <div
                key={msg.id}
                className="rounded-lg border border-pw-border bg-pw-subtle/40 p-3.5 space-y-3 text-xs"
              >
                <p className="text-pw-ink leading-relaxed whitespace-pre-wrap">{msg.content}</p>

                {msg.verifiedFacts?.length > 0 && (
                  <div className="space-y-1">
                    <div className="flex items-center gap-1 font-semibold text-pw-ink">
                      <CheckCircle2 className="w-3.5 h-3.5 text-pw-accent" aria-hidden="true" />
                      Verified Facts
                    </div>
                    <ul className="list-disc pl-4 space-y-1 text-pw-ink-secondary">
                      {msg.verifiedFacts.map((item, idx) => (
                        <li key={idx}>{item}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {msg.suggestions?.length > 0 && (
                  <div className="space-y-1">
                    <div className="flex items-center gap-1 font-semibold text-pw-ink">
                      <Lightbulb className="w-3.5 h-3.5 text-pw-accent" aria-hidden="true" />
                      Suggestions
                    </div>
                    <ul className="list-disc pl-4 space-y-1 text-pw-ink-secondary">
                      {msg.suggestions.map((item, idx) => (
                        <li key={idx}>{item}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {msg.limitations?.length > 0 && (
                  <div className="space-y-1">
                    <div className="flex items-center gap-1 font-semibold text-pw-warn">
                      <HelpCircle className="w-3.5 h-3.5" aria-hidden="true" />
                      Uncertainty &amp; Limitations
                    </div>
                    <ul className="list-disc pl-4 space-y-1 text-pw-ink-secondary">
                      {msg.limitations.map((item, idx) => (
                        <li key={idx}>{item}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {msg.followUpPrompts?.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {msg.followUpPrompts.map((fp, idx) => (
                      <button
                        key={idx}
                        type="button"
                        disabled={sending || !apiReady}
                        onClick={() => sendMessage(fp)}
                        className="px-2.5 py-1 text-[11px] text-pw-accent bg-pw-surface border border-pw-accent-border rounded-md hover:bg-pw-accent-soft disabled:opacity-50 text-left"
                      >
                        {fp}
                      </button>
                    ))}
                  </div>
                )}

                <div className="pt-1.5 border-t border-pw-border text-[10px] text-pw-ink-muted flex flex-wrap justify-between gap-1">
                  <span className="truncate">
                    Sources: {msg.dataSourcesUsed?.join(', ') || 'none'}
                  </span>
                  <span className="font-mono">{msg.modelUsed || 'gemini-helium'}</span>
                </div>
              </div>
            )
          )}

          {sending && (
            <div className="text-xs text-pw-ink-muted flex items-center gap-2" role="status">
              <Sparkles className="w-3.5 h-3.5 text-pw-accent animate-pulse" aria-hidden="true" />
              Checking verified PowerWise data...
            </div>
          )}

          {error && (
            <div
              className="flex items-start gap-2 rounded-md border border-pw-warn-border bg-pw-warn-soft p-3 text-xs text-pw-warn"
              role="alert"
            >
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <div>
                <p className="font-semibold">{error.code}</p>
                <p className="text-pw-ink-secondary leading-relaxed mt-0.5">{error.message}</p>
              </div>
            </div>
          )}

          <div ref={bottomRef} />
        </div>

        {/* Composer */}
        <form onSubmit={handleSubmit} className="p-4 border-t border-pw-border bg-pw-surface shrink-0 space-y-2">
          <div className="flex items-end gap-2">
            <textarea
              ref={textareaRef}
              rows={2}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  sendMessage(input);
                }
              }}
              maxLength={2000}
              disabled={!apiReady || sending}
              placeholder={
                apiReady
                  ? 'Ask about forecasts, anomalies, costs, or schedules...'
                  : 'Connect & sign in to ask the AI Advisor'
              }
              className="flex-1 resize-none rounded-md border border-pw-border bg-pw-canvas px-3 py-2 text-xs text-pw-ink placeholder:text-pw-ink-muted focus:border-pw-accent focus:outline-none disabled:opacity-60"
            />
            <button
              type="submit"
              disabled={!apiReady || sending || input.trim() === ''}
              aria-label="Send message"
              className="h-[58px] px-3.5 inline-flex items-center justify-center rounded-md bg-pw-accent text-white hover:bg-pw-accent-hover disabled:opacity-45 shrink-0"
            >
              <Send className="w-4 h-4" />
            </button>
          </div>
          <p className="text-[10px] text-pw-ink-muted">
            Messages stay in this browser session (stateless Phase 1). Verify critical decisions against facility meters.
          </p>
        </form>
      </aside>
    </div>
  );
}

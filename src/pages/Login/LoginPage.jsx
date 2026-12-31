import { useState, useEffect } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { Eye, EyeOff, Zap, ArrowRight, Loader2 } from 'lucide-react';
import { useDocumentTitle } from '../../hooks/useDocumentTitle.js';
import { useAuth } from '../../context/AuthContext.jsx';
import { authService } from '../../services/authService.js';
import {
  validateLoginForm,
  validateRegisterForm,
  isValidEmail,
} from '../../utils/validators.js';
import { FormField } from '../../components/forms/FormField.jsx';
import { Modal } from '../../components/common/Modal.jsx';
import { StatusNotice } from '../../components/common/StatusNotice.jsx';
import facilityHeroImg from '../../assets/images/login_industrial_facility_1798638112124.jpg';

export function LoginPage() {
  useDocumentTitle('Sign In');
  const navigate = useNavigate();
  const location = useLocation();
  const {
    backendConfigured,
    isAuthenticated,
    isAuthenticating,
    sessionNotice,
    clearSessionNotice,
    login,
    register,
  } = useAuth();

  const redirectTarget =
    typeof location.state?.from === 'string' && location.state.from.startsWith('/')
      ? location.state.from
      : '/dashboard';

  const [mode, setMode] = useState('login');
  const [fullName, setFullName] = useState('');
  const [jobTitle, setJobTitle] = useState('');
  const [organizationName, setOrganizationName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [errors, setErrors] = useState({});
  const [authError, setAuthError] = useState('');

  const [forgotOpen, setForgotOpen] = useState(false);
  const [resetEmail, setResetEmail] = useState('');
  const [resetError, setResetError] = useState('');
  const [resetResult, setResetResult] = useState(null);
  const [resetLoading, setResetLoading] = useState(false);

  useEffect(() => {
    if (backendConfigured && isAuthenticated) {
      navigate(redirectTarget, { replace: true });
    }
  }, [backendConfigured, isAuthenticated, navigate, redirectTarget]);

  const switchMode = (nextMode) => {
    setMode(nextMode);
    setErrors({});
    setAuthError('');
    if (clearSessionNotice) clearSessionNotice();
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setAuthError('');
    if (clearSessionNotice) clearSessionNotice();

    const validationErrors =
      mode === 'register'
        ? validateRegisterForm({ fullName, email, password, organizationName })
        : validateLoginForm({ email, password });

    setErrors(validationErrors);
    if (Object.keys(validationErrors).length > 0) return;

    if (!backendConfigured) {
      setAuthError(
        'Backend authentication is not configured (set VITE_API_BASE_URL to connect to the PowerWise FastAPI server). Credentials are not verified or stored in browser-only mode.'
      );
      return;
    }

    try {
      if (mode === 'register') {
        await register({
          email,
          password,
          fullName,
          jobTitle: jobTitle || null,
          organizationName: organizationName || null,
        });
      } else {
        await login({ email, password });
      }
      navigate(redirectTarget, { replace: true });
    } catch (err) {
      setAuthError(
        err?.message ||
          (mode === 'register'
            ? 'Unable to create your account right now.'
            : 'Unable to sign in. Verify your credentials and try again.')
      );
    }
  };

  const handleOpenLocalWorkspace = () => {
    navigate('/dashboard');
  };

  const handleForgotSubmit = async (e) => {
    e.preventDefault();
    if (!resetEmail.trim() || !isValidEmail(resetEmail)) {
      setResetError('Enter a valid email address format.');
      return;
    }
    setResetError('');
    setResetResult(null);

    if (!backendConfigured) {
      setResetResult({
        variant: 'info',
        title: 'Recovery Service Unavailable',
        message: `Email format validated for ${resetEmail}. Password recovery requires an active FastAPI backend and email delivery provider.`,
      });
      return;
    }

    setResetLoading(true);
    try {
      await authService.requestPasswordReset(resetEmail);
      setResetResult({
        variant: 'info',
        title: 'Request Submitted',
        message: 'Check with your facility administrator for password recovery instructions.',
      });
    } catch (err) {
      setResetResult({
        variant: err?.status === 501 ? 'info' : 'warning',
        title: err?.status === 501 ? 'Password Reset Not Configured' : 'Unable to Process Request',
        message:
          err?.message ||
          'Password reset email delivery is currently unavailable. Please contact your facility administrator.',
      });
    } finally {
      setResetLoading(false);
    }
  };

  return (
    <div className="min-h-screen grid grid-cols-1 lg:grid-cols-12 bg-pw-canvas">
      {/* Left industrial photography panel */}
      <div className="hidden lg:flex lg:col-span-6 xl:col-span-7 relative overflow-hidden bg-[#181E1A] items-stretch">
        <img
          src={facilityHeroImg}
          alt="Modern precision manufacturing facility interior with electrical distribution cabinets and production machinery"
          referrerPolicy="no-referrer"
          className="absolute inset-0 w-full h-full object-cover object-center"
        />
        <div
          className="absolute inset-0 bg-gradient-to-t from-[#111714]/90 via-[#111714]/40 to-[#111714]/20"
          aria-hidden="true"
        />

        <div className="relative z-10 flex flex-col justify-between p-10 xl:p-14 w-full text-white">
          <div className="flex items-center gap-2.5">
            <span className="flex items-center justify-center w-8 h-8 bg-pw-accent rounded-md text-white shrink-0">
              <Zap className="w-4 h-4" strokeWidth={2.1} aria-hidden="true" />
            </span>
            <span className="font-display font-bold text-lg tracking-tight">PowerWise</span>
          </div>

          <div className="max-w-xl">
            <p className="text-xs font-medium tracking-wide text-white/80 mb-2">
              Industrial Energy Intelligence
            </p>
            <h1 className="text-3xl xl:text-4xl font-display font-semibold leading-tight tracking-tight text-white">
              Reliable energy management for modern manufacturing operations.
            </h1>
            <p className="mt-4 text-sm text-white/85 leading-relaxed max-w-lg">
              Analyze plant electricity consumption, prepare demand forecasts, monitor operational anomalies, and build energy-aware production schedules.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-white/75 border-t border-white/20 pt-5">
            <span>Energy Analytics</span>
            <span aria-hidden="true">·</span>
            <span>Demand Forecasting</span>
            <span aria-hidden="true">·</span>
            <span>Production Scheduling</span>
          </div>
        </div>
      </div>

      {/* Right auth panel */}
      <div className="lg:col-span-6 xl:col-span-5 flex flex-col justify-center px-6 py-10 sm:px-12 lg:px-14 bg-pw-surface border-l border-pw-border">
        <div className="w-full max-w-sm mx-auto">
          <div className="flex lg:hidden items-center gap-2.5 mb-8">
            <span className="flex items-center justify-center w-8 h-8 bg-pw-accent rounded-md text-white">
              <Zap className="w-4 h-4" strokeWidth={2.1} aria-hidden="true" />
            </span>
            <span className="font-display font-bold text-lg tracking-tight text-pw-ink">PowerWise</span>
          </div>

          <h2 className="text-2xl font-display font-semibold tracking-tight text-pw-ink">
            {mode === 'register' ? 'Create your account' : 'Sign in to PowerWise'}
          </h2>
          <p className="mt-1.5 text-sm text-pw-ink-secondary leading-relaxed">
            AI-Powered Energy Intelligence &amp; Production Optimization Platform.
          </p>

          {/* Mode switch */}
          <div
            className="mt-5 grid grid-cols-2 gap-1 p-1 bg-pw-subtle border border-pw-border rounded-md"
            role="tablist"
            aria-label="Authentication mode"
          >
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'login'}
              onClick={() => switchMode('login')}
              className={`h-8 text-xs font-medium rounded transition-colors cursor-pointer ${
                mode === 'login'
                  ? 'bg-pw-surface text-pw-ink shadow-xs border border-pw-border'
                  : 'text-pw-ink-secondary hover:text-pw-ink'
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'register'}
              onClick={() => switchMode('register')}
              className={`h-8 text-xs font-medium rounded transition-colors cursor-pointer ${
                mode === 'register'
                  ? 'bg-pw-surface text-pw-ink shadow-xs border border-pw-border'
                  : 'text-pw-ink-secondary hover:text-pw-ink'
              }`}
            >
              Create Account
            </button>
          </div>

          {sessionNotice && !authError && (
            <div className="mt-4">
              <StatusNotice variant="info" title="Session Notice">
                {sessionNotice}
              </StatusNotice>
            </div>
          )}

          <form onSubmit={handleSubmit} noValidate className="mt-5 space-y-4">
            {mode === 'register' && (
              <>
                <FormField
                  id="register-full-name"
                  label="Full name"
                  type="text"
                  value={fullName}
                  onChange={(e) => {
                    setFullName(e.target.value);
                    if (errors.fullName) setErrors((prev) => ({ ...prev, fullName: undefined }));
                  }}
                  placeholder="Operations Manager"
                  autoComplete="name"
                  error={errors.fullName}
                  required
                />
                <FormField
                  id="register-org-name"
                  label="Organization name"
                  type="text"
                  value={organizationName}
                  onChange={(e) => {
                    setOrganizationName(e.target.value);
                    if (errors.organizationName) {
                      setErrors((prev) => ({ ...prev, organizationName: undefined }));
                    }
                  }}
                  placeholder="e.g. Dhaka Precision Works"
                  hint="Optional — creates a new organization owned as Operations Manager."
                  error={errors.organizationName}
                />
                <FormField
                  id="register-job-title"
                  label="Job title"
                  type="text"
                  value={jobTitle}
                  onChange={(e) => setJobTitle(e.target.value)}
                  placeholder="e.g. Operations Manager"
                  autoComplete="organization-title"
                />
              </>
            )}

            <FormField
              id="login-email"
              label="Email address"
              type="email"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                if (errors.email) setErrors((prev) => ({ ...prev, email: undefined }));
              }}
              placeholder="name@company.com"
              autoComplete="email"
              error={errors.email}
              required
            />

            <FormField
              id="login-password"
              label="Password"
              type={showPassword ? 'text' : 'password'}
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                if (errors.password) setErrors((prev) => ({ ...prev, password: undefined }));
              }}
              placeholder={mode === 'register' ? 'Minimum 8 characters' : 'Enter password'}
              autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
              error={errors.password}
              required
              endAdornment={
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  className="p-1.5 text-pw-ink-muted hover:text-pw-ink rounded transition-colors cursor-pointer"
                >
                  {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              }
            />

            {mode === 'login' && (
              <div className="flex items-center justify-end gap-2 pt-0.5">
                <button
                  type="button"
                  onClick={() => {
                    setResetEmail(email);
                    setResetError('');
                    setResetResult(null);
                    setForgotOpen(true);
                  }}
                  className="text-xs font-medium text-pw-accent hover:text-pw-accent-hover transition-colors whitespace-nowrap cursor-pointer"
                >
                  Forgot password?
                </button>
              </div>
            )}

            <button
              type="submit"
              disabled={isAuthenticating}
              className="w-full h-10 px-4 inline-flex items-center justify-center gap-2 text-sm font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover disabled:opacity-60 transition-colors cursor-pointer"
            >
              {isAuthenticating && <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />}
              <span>
                {isAuthenticating
                  ? mode === 'register'
                    ? 'Creating Account...'
                    : 'Signing In...'
                  : mode === 'register'
                    ? 'Create Account'
                    : 'Sign In'}
              </span>
            </button>
          </form>

          {authError && (
            <div className="mt-4">
              <StatusNotice
                variant={backendConfigured ? 'warning' : 'info'}
                title={backendConfigured ? 'Authentication Failed' : 'Backend Not Connected'}
              >
                {authError}
              </StatusNotice>
            </div>
          )}

          {backendConfigured ? (
            <p className="mt-5 text-[11px] text-center text-pw-ink-muted leading-relaxed">
              Session tokens are kept in memory only and cleared on sign-out or tab refresh.
            </p>
          ) : (
            <div className="mt-6 pt-6 border-t border-pw-border space-y-2">
              <button
                type="button"
                onClick={handleOpenLocalWorkspace}
                className="w-full h-10 px-4 inline-flex items-center justify-center gap-2 text-sm font-medium text-pw-ink bg-pw-subtle border border-pw-border-strong rounded-md hover:bg-[#E7EBE7] transition-colors cursor-pointer"
              >
                <span>Open Local Workspace (Unauthenticated)</span>
                <ArrowRight className="w-4 h-4" aria-hidden="true" />
              </button>
              <p className="text-[11px] text-center text-pw-ink-muted leading-relaxed">
                VITE_API_BASE_URL is not configured. Account login, database persistence, ML inference, and AI Advisor require the FastAPI backend.
              </p>
            </div>
          )}
        </div>
      </div>

      <Modal
        open={forgotOpen}
        title="Password Reset"
        description="Enter your account email address to request password recovery."
        onClose={() => setForgotOpen(false)}
        maxWidth="max-w-md"
        footer={
          <>
            <button
              type="button"
              onClick={() => setForgotOpen(false)}
              className="px-4 py-2 text-sm font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle cursor-pointer"
            >
              Close
            </button>
            {!resetResult && (
              <button
                type="submit"
                form="forgot-password-form"
                disabled={resetLoading}
                className="px-4 py-2 inline-flex items-center gap-1.5 text-sm font-medium text-white bg-pw-accent rounded-md hover:bg-pw-accent-hover disabled:opacity-60 cursor-pointer"
              >
                {resetLoading && <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" />}
                Request Reset
              </button>
            )}
          </>
        }
      >
        {resetResult ? (
          <StatusNotice variant={resetResult.variant} title={resetResult.title}>
            {resetResult.message}
          </StatusNotice>
        ) : (
          <form id="forgot-password-form" onSubmit={handleForgotSubmit} noValidate className="space-y-3">
            <FormField
              id="reset-email"
              label="Account email address"
              type="email"
              value={resetEmail}
              onChange={(e) => {
                setResetEmail(e.target.value);
                setResetError('');
              }}
              placeholder="name@company.com"
              error={resetError}
              required
            />
          </form>
        )}
      </Modal>
    </div>
  );
}

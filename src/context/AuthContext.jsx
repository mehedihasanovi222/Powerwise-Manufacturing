import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  isBackendConfigured,
  setActiveOrganizationProvider,
  setAuthTokenProvider,
  setUnauthorizedHandler,
} from '../services/api.js';
import { authService } from '../services/authService.js';
import { organizationService } from '../services/organizationService.js';

const AuthContext = createContext(null);

function pickDefaultMembership(memberships = [], preferredOrgId = null) {
  if (!Array.isArray(memberships) || memberships.length === 0) return null;
  if (preferredOrgId) {
    const match = memberships.find((m) => m.organization_id === preferredOrgId);
    if (match) return match;
  }
  return memberships.find((m) => m.is_default) || memberships[0];
}

/**
 * In-memory authentication and tenant context.
 * Security invariant: JWT bearer tokens are held strictly in React state/refs and
 * are NEVER persisted to localStorage, sessionStorage, cookies, or URLs.
 */
export function AuthProvider({ children }) {
  const backendConfigured = isBackendConfigured();

  const [accessToken, setAccessToken] = useState(null);
  const [user, setUser] = useState(null);
  const [memberships, setMemberships] = useState([]);
  const [activeOrganizationId, setActiveOrganizationId] = useState(null);
  const [facilities, setFacilities] = useState([]);
  const [activeFacilityId, setActiveFacilityId] = useState(null);
  const [facilitiesLoading, setFacilitiesLoading] = useState(false);
  const [isAuthenticating, setIsAuthenticating] = useState(false);
  const [sessionNotice, setSessionNotice] = useState('');

  const tokenRef = useRef(null);
  const orgIdRef = useRef(null);

  useEffect(() => {
    tokenRef.current = accessToken;
  }, [accessToken]);

  useEffect(() => {
    orgIdRef.current = activeOrganizationId;
  }, [activeOrganizationId]);

  const clearAuthState = useCallback((notice = '') => {
    tokenRef.current = null;
    orgIdRef.current = null;
    setAccessToken(null);
    setUser(null);
    setMemberships([]);
    setActiveOrganizationId(null);
    setFacilities([]);
    setActiveFacilityId(null);
    setFacilitiesLoading(false);
    setSessionNotice(notice);
  }, []);

  useEffect(() => {
    setAuthTokenProvider(() => tokenRef.current);
    setActiveOrganizationProvider(() => orgIdRef.current);
    setUnauthorizedHandler((info) => {
      if (tokenRef.current) {
        clearAuthState(
          info?.message || 'Your session expired or was rejected. Please sign in again.'
        );
      }
    });
    return () => {
      setAuthTokenProvider(null);
      setActiveOrganizationProvider(null);
      setUnauthorizedHandler(null);
    };
  }, [clearAuthState]);

  const loadFacilities = useCallback(async (orgId, preferredFacilityId = null) => {
    if (!orgId || !tokenRef.current) {
      setFacilities([]);
      setActiveFacilityId(null);
      return;
    }
    setFacilitiesLoading(true);
    try {
      const response = await organizationService.listFacilities({ page_size: 100 }, orgId);
      const items = Array.isArray(response?.items) ? response.items : [];
      setFacilities(items);
      if (items.length === 0) {
        setActiveFacilityId(null);
      } else if (preferredFacilityId && items.some((f) => f.id === preferredFacilityId)) {
        setActiveFacilityId(preferredFacilityId);
      } else {
        setActiveFacilityId(items[0].id);
      }
    } catch {
      // Non-fatal: user may not have facilities:read or org has no facilities yet
      setFacilities([]);
      setActiveFacilityId(null);
    } finally {
      setFacilitiesLoading(false);
    }
  }, []);

  const applySessionPayload = useCallback(
    async (payload) => {
      const token = typeof payload?.access_token === 'string' ? payload.access_token : null;
      const nextUser = payload?.user || null;
      const nextMemberships = Array.isArray(payload?.memberships) ? payload.memberships : [];
      const defaultMembership = pickDefaultMembership(nextMemberships);
      const nextOrgId = defaultMembership?.organization_id || null;

      tokenRef.current = token;
      orgIdRef.current = nextOrgId;
      setAccessToken(token);
      setUser(nextUser);
      setMemberships(nextMemberships);
      setActiveOrganizationId(nextOrgId);
      setSessionNotice('');

      if (nextOrgId) {
        await loadFacilities(nextOrgId, defaultMembership?.default_facility_id || null);
      } else {
        setFacilities([]);
        setActiveFacilityId(null);
      }

      return { user: nextUser, memberships: nextMemberships, organizationId: nextOrgId };
    },
    [loadFacilities]
  );

  const login = useCallback(
    async ({ email, password }) => {
      setIsAuthenticating(true);
      setSessionNotice('');
      try {
        const result = await authService.login({ email, password });
        return await applySessionPayload(result);
      } finally {
        setIsAuthenticating(false);
      }
    },
    [applySessionPayload]
  );

  const register = useCallback(
    async ({ email, password, fullName, jobTitle = null, organizationName = null }) => {
      setIsAuthenticating(true);
      setSessionNotice('');
      try {
        const result = await authService.register({
          email,
          password,
          fullName,
          jobTitle,
          organizationName,
        });
        return await applySessionPayload(result);
      } finally {
        setIsAuthenticating(false);
      }
    },
    [applySessionPayload]
  );

  const refreshSession = useCallback(async () => {
    if (!tokenRef.current || !backendConfigured) return null;
    try {
      const me = await authService.getMe(tokenRef.current);
      const nextMemberships = Array.isArray(me?.memberships) ? me.memberships : [];
      setUser(me?.user || null);
      setMemberships(nextMemberships);
      const chosen = pickDefaultMembership(nextMemberships, orgIdRef.current);
      const nextOrgId = chosen?.organization_id || null;
      orgIdRef.current = nextOrgId;
      setActiveOrganizationId(nextOrgId);
      if (nextOrgId) {
        await loadFacilities(nextOrgId, chosen?.default_facility_id || null);
      }
      return me;
    } catch {
      return null;
    }
  }, [backendConfigured, loadFacilities]);

  const logout = useCallback(async () => {
    const tokenToInvalidate = tokenRef.current;
    let logoutResult = null;
    if (backendConfigured && tokenToInvalidate) {
      try {
        logoutResult = await authService.logout(tokenToInvalidate);
      } catch {
        // Best-effort server audit call; always clear client session immediately
        logoutResult = null;
      }
    }
    clearAuthState(
      logoutResult?.message ||
        'You have been signed out and your session token has been cleared from memory.'
    );
    return logoutResult;
  }, [backendConfigured, clearAuthState]);

  const selectOrganization = useCallback(
    async (organizationId) => {
      if (!organizationId || organizationId === orgIdRef.current) return;
      const membership = memberships.find((m) => m.organization_id === organizationId);
      if (!membership) return;
      orgIdRef.current = organizationId;
      setActiveOrganizationId(organizationId);
      setActiveFacilityId(null);
      await loadFacilities(organizationId, membership.default_facility_id || null);
    },
    [memberships, loadFacilities]
  );

  const selectFacility = useCallback(
    (facilityId) => {
      if (!facilityId) {
        setActiveFacilityId(null);
        return;
      }
      if (facilities.some((f) => f.id === facilityId)) {
        setActiveFacilityId(facilityId);
      }
    },
    [facilities]
  );

  const clearSessionNotice = useCallback(() => {
    setSessionNotice('');
  }, []);

  const activeMembership = useMemo(
    () => memberships.find((m) => m.organization_id === activeOrganizationId) || null,
    [memberships, activeOrganizationId]
  );

  const activeFacility = useMemo(
    () => facilities.find((f) => f.id === activeFacilityId) || null,
    [facilities, activeFacilityId]
  );

  const permissionsSet = useMemo(
    () => new Set(activeMembership?.permissions || []),
    [activeMembership]
  );

  const hasPermission = useCallback(
    (permissionCode) => permissionsSet.has(permissionCode),
    [permissionsSet]
  );

  const isAuthenticated = Boolean(accessToken && user);

  const value = useMemo(
    () => ({
      backendConfigured,
      isAuthenticated,
      isAuthenticating,
      user,
      memberships,
      activeOrganizationId,
      activeMembership,
      facilities,
      activeFacilityId,
      activeFacility,
      facilitiesLoading,
      sessionNotice,
      clearSessionNotice,
      login,
      register,
      logout,
      refreshSession,
      selectOrganization,
      selectFacility,
      hasPermission,
    }),
    [
      backendConfigured,
      isAuthenticated,
      isAuthenticating,
      user,
      memberships,
      activeOrganizationId,
      activeMembership,
      facilities,
      activeFacilityId,
      activeFacility,
      facilitiesLoading,
      sessionNotice,
      clearSessionNotice,
      login,
      register,
      logout,
      refreshSession,
      selectOrganization,
      selectFacility,
      hasPermission,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}

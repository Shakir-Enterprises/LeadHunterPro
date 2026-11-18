import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type AuthIdentity } from "../api/client";
import {
  ACTIVE_TENANT_KEY, chooseTenant, tenantStorageKey,
} from "../lib/tenantSelection";
import type { TenantMembership } from "../lib/tenantSelection";
import { createAuthMutationQueue } from "../lib/authSession";

export interface AuthUser {
  id: string;
  username: string;
  name: string;
  is_admin: boolean;
  admin_permissions: string[];
  is_platform_admin: boolean;
  /** Which verticals the account uses (P3): "emails" | "phones" | "both".
   *  Tokens minted before P3 carry no claim — they default to "both", the
   *  same default the backend's additive migration gives existing rows. */
  category: "emails" | "phones" | "both";
}

export interface AuthState {
  user: AuthUser | null;
  token: string | null;
  loading: boolean;
  /** Is the login page ON? null while the boot check is in flight. When
   *  false (admin toggled it off) the site opens straight into the normal
   *  user UI — the admin panel is reachable only via /admin4269. */
  authEnabled: boolean | null;
  tenantMode: boolean;
  tenants: TenantMembership[];
  activeTenantId: string;
  tenantError: string;
  sessionError: string;
  retrySession: () => void;
  switchTenant: (tenantId: string) => void;
  login: (username: string, password: string) => Promise<void>;
  signup: (
    username: string,
    email: string,
    password: string,
    name?: string,
    category?: "emails" | "phones" | "both",
  ) => Promise<void>;
  logout: () => Promise<void>;
  resetPassword: (resetToken: string, newPassword: string) => Promise<void>;
}

export const AuthContext = createContext<AuthState | null>(null);

const TOKEN_KEY = "leadhunter.jwt";

function verifiedUser(me: AuthIdentity): AuthUser {
  if (!me.user_id || !me.username) throw new Error("The server returned an incomplete session.");
  return {
    id: me.user_id, username: me.username, name: me.name ?? "",
    is_admin: me.is_admin === true, is_platform_admin: me.is_platform_admin === true,
    admin_permissions: me.admin_permissions ?? [],
    category: me.category ?? "both",
  };
}

function legacyToken(): string {
  try { return localStorage.getItem(TOKEN_KEY) ?? ""; } catch { return ""; }
}

function removeClientCredentials() {
  try {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(ACTIVE_TENANT_KEY);
  } catch { /* Cookie sessions still work when browser storage is unavailable. */ }
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  // Only an in-memory presence marker; the session secret is a HttpOnly cookie.
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);
  const [authEnabled, setAuthEnabled] = useState<boolean | null>(null);
  const [tenantMode, setTenantMode] = useState<boolean | null>(null);
  const [tenants, setTenants] = useState<TenantMembership[]>([]);
  const [activeTenantId, setActiveTenantId] = useState("");
  const [tenantLoading, setTenantLoading] = useState(false);
  const [tenantChecked, setTenantChecked] = useState(false);
  const [tenantError, setTenantError] = useState("");
  const [sessionError, setSessionError] = useState("");
  const [sessionCheck, setSessionCheck] = useState(0);
  const sessionEpoch = useRef(0);
  const enqueueAuthMutation = useRef(createAuthMutationQueue()).current;
  const retrySession = useCallback(() => setSessionCheck((current) => current + 1), []);

  // Boot check: is the login page on or off? Fail-SAFE — if the check can't
  // reach the backend, assume login is required (the protected default).
  useEffect(() => {
    let cancelled = false;
    api
      .authMode()
      .then((r) => {
        if (!cancelled) {
          setAuthEnabled(r.auth_enabled);
          setTenantMode(r.tenant_mode === true);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setAuthEnabled(true);
          setTenantMode(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Adopt only canonical identity verified by /me; never trust decoded JWT claims.
  useEffect(() => {
    let cancelled = false;
    const epoch = ++sessionEpoch.current;
    setLoading(true);
    setSessionError("");
    async function check() {
      try {
        const me = await enqueueAuthMutation(async () => {
          if (cancelled || epoch !== sessionEpoch.current) return null;
          try { return await api.getMe(); }
          catch (error) {
            const oldToken = legacyToken();
            if (!(error instanceof ApiError) || error.status !== 401 || !oldToken) throw error;
            if (cancelled || epoch !== sessionEpoch.current) return null;
            await api.migrateSession(oldToken);
            if (cancelled || epoch !== sessionEpoch.current) return null;
            // Verify a usable cookie before deleting the legacy credential.
            try { return await api.getMe(); }
            catch { throw new Error("Browser session could not be established. Try signing in again."); }
          }
        });
        if (!me) return;
        const identity = verifiedUser(me);
        if (cancelled || epoch !== sessionEpoch.current) return;
        removeClientCredentials();
        setUser(identity);
        setToken("cookie");
      } catch (error) {
        if (cancelled || epoch !== sessionEpoch.current) return;
        setToken(null);
        setUser(null);
        queryClient.clear();
        if (error instanceof ApiError && error.status === 401) removeClientCredentials();
        else setSessionError("Your session could not be checked. Please reconnect and try again.");
      } finally {
        if (!cancelled && epoch === sessionEpoch.current) setLoading(false);
      }
    }
    void check();
    return () => { cancelled = true; };
  }, [enqueueAuthMutation, queryClient, sessionCheck]);

  useEffect(() => {
    let cancelled = false;
    if (!token || !user || !tenantMode) {
      setTenantLoading(false);
      setTenants([]);
      setActiveTenantId("");
      setTenantError("");
      setTenantChecked(false);
      try { localStorage.removeItem(ACTIVE_TENANT_KEY); } catch { /* private mode */ }
      return;
    }
    setTenantLoading(true);
    setTenantChecked(false);
    api.myTenants()
      .then((memberships) => {
        if (cancelled) return;
        let saved = "";
        try { saved = localStorage.getItem(tenantStorageKey(user.id)) || ""; } catch { /* private mode */ }
        const selected = chooseTenant(memberships, saved);
        setTenants(memberships);
        setActiveTenantId(selected);
        setTenantError("");
        try {
          if (selected) {
            localStorage.setItem(ACTIVE_TENANT_KEY, selected);
            localStorage.setItem(tenantStorageKey(user.id), selected);
          } else {
            localStorage.removeItem(ACTIVE_TENANT_KEY);
          }
        } catch { /* private mode */ }
      })
      .catch(() => {
        if (cancelled) return;
        setTenants([]);
        setActiveTenantId("");
        setTenantError("Workspaces could not be loaded. Please try signing in again.");
        try { localStorage.removeItem(ACTIVE_TENANT_KEY); } catch { /* private mode */ }
      })
      .finally(() => {
        if (!cancelled) {
          setTenantLoading(false);
          setTenantChecked(true);
        }
      });
    return () => { cancelled = true; };
  }, [token, user?.id, tenantMode]);

  const switchTenant = useCallback((tenantId: string) => {
    if (!user || !tenants.some((tenant) => tenant.id === tenantId)) return;
    try {
      localStorage.setItem(ACTIVE_TENANT_KEY, tenantId);
      localStorage.setItem(tenantStorageKey(user.id), tenantId);
    } catch { /* private mode */ }
    queryClient.clear();
    setActiveTenantId(tenantId);
    window.location.reload();
  }, [queryClient, tenants, user]);

  const adoptBrowserSession = useCallback(async (epoch: number) => {
    if (epoch !== sessionEpoch.current) throw new Error("A newer session action has started.");
    const identity = verifiedUser(await api.getMe());
    if (epoch !== sessionEpoch.current) throw new Error("A newer session action has started.");
    removeClientCredentials();
    queryClient.clear();
    setUser(identity);
    setTenantChecked(false);
    setToken("cookie");
    setSessionError("");
  }, [queryClient]);

  const login = useCallback(
    async (username: string, password: string) => {
      const epoch = ++sessionEpoch.current;
      try {
        await enqueueAuthMutation(async () => {
          await api.login(username, password);
          await adoptBrowserSession(epoch);
        });
      } finally { if (epoch === sessionEpoch.current) setLoading(false); }
    },
    [adoptBrowserSession, enqueueAuthMutation],
  );

  const signup = useCallback(
    async (
      username: string,
      email: string,
      password: string,
      name = "",
      category: "emails" | "phones" | "both" = "both",
    ) => {
      const epoch = ++sessionEpoch.current;
      try {
        await enqueueAuthMutation(async () => {
          await api.signup(username, email, password, name, category);
          await adoptBrowserSession(epoch);
        });
      } finally { if (epoch === sessionEpoch.current) setLoading(false); }
    },
    [adoptBrowserSession, enqueueAuthMutation],
  );

  const clearBrowserSession = useCallback((epoch: number) => {
    if (epoch !== sessionEpoch.current) return;
    removeClientCredentials();
    queryClient.clear();
    setToken(null);
    setUser(null);
    setTenants([]);
    setActiveTenantId("");
    setTenantChecked(false);
    setTenantLoading(false);
    setSessionError("");
    setLoading(false);
  }, [queryClient]);

  const logout = useCallback(async () => {
    const epoch = ++sessionEpoch.current;
    try { await enqueueAuthMutation(async () => { await api.logout(); clearBrowserSession(epoch); }); }
    catch (error) {
      if (epoch !== sessionEpoch.current) return;
      if (error instanceof ApiError && error.status === 401) clearBrowserSession(epoch);
      else setSessionError("Sign-out could not be confirmed. Please reconnect and try again.");
    } finally { if (epoch === sessionEpoch.current) setLoading(false); }
  }, [clearBrowserSession, enqueueAuthMutation]);

  const resetPassword = useCallback(
    async (resetToken: string, newPassword: string) => {
      const epoch = ++sessionEpoch.current;
      try {
        await enqueueAuthMutation(async () => {
          await api.resetPassword(resetToken, newPassword);
          clearBrowserSession(epoch);
        });
      } finally { if (epoch === sessionEpoch.current) setLoading(false); }
    },
    [clearBrowserSession, enqueueAuthMutation],
  );

  // The app can't route until BOTH the token check and the auth-mode check
  // are done — routing on a half-known state would flash the login page on
  // an open site.
  const bootLoading = loading || authEnabled === null || tenantMode === null ||
    tenantLoading || (tenantMode && Boolean(user) && !tenantChecked);

  const value = useMemo(
    () => ({ user, token, loading: bootLoading, authEnabled,
      tenantMode: tenantMode === true, tenants, activeTenantId, tenantError, sessionError, retrySession, switchTenant,
      login, signup, logout, resetPassword }),
    [user, token, bootLoading, authEnabled, tenantMode, tenants, activeTenantId,
      tenantError, sessionError, retrySession, switchTenant, login, signup, logout, resetPassword],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}

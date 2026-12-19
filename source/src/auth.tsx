import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import {
  apiFetchObjectUrl,
  applicationsApi,
  authApi,
  isOtpRequired,
  onSessionChange,
  refreshSession,
  setSession,
  type ApiUser,
  type OtpRequiredResponse,
  type Role,
  type TokenResponse,
} from "./api";

export type RegistrationDraft = { firstName: string; lastName: string; email: string; password: string; role: Role };

type AuthContextValue = {
  /** null when signed out. */
  user: ApiUser | null;
  /** True until the session restore on page load has finished. */
  restoring: boolean;
  /** Object URL for the signed-in user's photo ("" when there is none). */
  photo: string;
  login: (email: string, password: string, rememberMe: boolean) => Promise<OtpRequiredResponse | null>;
  verifyLoginOtp: (email: string, code: string, rememberMe: boolean) => Promise<void>;
  register: (draft: RegistrationDraft, emailVerificationToken?: string) => Promise<void>;
  /** Accept a token response obtained elsewhere (Google sign-in). */
  acceptSession: (session: TokenResponse) => void;
  refresh: () => Promise<boolean>;
  logout: () => Promise<void>;
  changePassword: (currentPassword: string, newPassword: string) => Promise<void>;
  setUser: (user: ApiUser) => void;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUserState] = useState<ApiUser | null>(null);
  const [restoring, setRestoring] = useState(true);
  const [photo, setPhoto] = useState("");

  useEffect(() => {
    onSessionChange((session) => setUserState(session?.user ?? null));
    // Restore the session from the refresh cookie (shared promise, safe under StrictMode).
    // An account awaiting review is only restored while its registration is still a draft (so the
    // person can resume it); once submitted, a reload returns it to the login page.
    void refreshSession()
      .then(async (session) => {
        const u = session?.user;
        const awaitingReview = u?.verification_status === "PENDING_VERIFICATION"
          && u.role !== "Administrator" && u.role !== "Developer";
        if (!awaitingReview) return;
        const application = await applicationsApi.me().catch(() => null);
        if (application?.status === "DRAFT") return;
        try { await authApi.logout(); } catch { /* the local session is cleared regardless */ }
        setSession(null);
      })
      .finally(() => setRestoring(false));
    return () => onSessionChange(null);
  }, []);

  // <img> can't send the Authorization header, so photos are fetched and shown as blob URLs.
  const photoUrl = user?.photo_url ?? null;
  useEffect(() => {
    if (!photoUrl) { setPhoto(""); return; }
    let objectUrl = "";
    let cancelled = false;
    apiFetchObjectUrl(photoUrl)
      .then((url) => { if (cancelled) URL.revokeObjectURL(url); else { objectUrl = url; setPhoto(url); } })
      .catch(() => { if (!cancelled) setPhoto(""); });
    return () => { cancelled = true; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [photoUrl]);

  const login = useCallback(async (email: string, password: string, rememberMe: boolean) => {
    const response = await authApi.login(email.trim(), password, rememberMe);
    if (isOtpRequired(response)) return response;
    setSession(response);
    return null;
  }, []);

  const verifyLoginOtp = useCallback(async (email: string, code: string, rememberMe: boolean) => {
    setSession(await authApi.verifyLoginOtp(email, code, rememberMe));
  }, []);

  const register = useCallback(async (draft: RegistrationDraft, emailVerificationToken?: string) => {
    setSession(await authApi.register({
      first_name: draft.firstName.trim(),
      last_name: draft.lastName.trim(),
      email: draft.email.trim(),
      password: draft.password,
      account_type: draft.role,
      accept_terms: true,
      email_verification_token: emailVerificationToken,
    }));
  }, []);

  const refresh = useCallback(async () => (await refreshSession()) !== null, []);

  const logout = useCallback(async () => {
    try { await authApi.logout(); } catch { /* the local session is cleared regardless */ }
    setSession(null);
  }, []);

  const changePassword = useCallback(async (currentPassword: string, newPassword: string) => {
    setUserState(await authApi.changePassword(currentPassword, newPassword));
  }, []);

  const value = useMemo<AuthContextValue>(() => ({
    user, restoring, photo, login, verifyLoginOtp, register, refresh, logout, changePassword,
    acceptSession: setSession,
    setUser: setUserState,
  }), [user, restoring, photo, login, verifyLoginOtp, register, refresh, logout, changePassword]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside <AuthProvider>.");
  return context;
}

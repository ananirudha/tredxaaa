// Client for the Tradexa API (/api, proxied to the backend by Vite in development).
//
// The access token lives only in memory. The refresh token is an httpOnly cookie the
// browser sends to /api/auth/*. A request that gets 401 refreshes once and retries.

export type Role = "Importer" | "Exporter" | "C&F Agent" | "Administrator" | "Developer";
export type VerificationState = "EMAIL_UNVERIFIED" | "PENDING_VERIFICATION" | "APPROVED" | "REJECTED" | "VERIFIED";

export type ApiUser = {
  id: string;
  name: string;
  first_name: string;
  last_name: string;
  email: string;
  phone: string | null;
  company: string | null;
  photo_url: string | null;
  role: Role;
  verification_status: VerificationState;
  must_change_password: boolean;
};

export type TokenResponse = { access_token: string; token_type: "bearer"; expires_in: number; user: ApiUser };
export type OtpRequiredResponse = { otp_required: true; email: string };
export type LoginResponse = TokenResponse | OtpRequiredResponse;
export type AdminUser = ApiUser & { created_at: string; is_active: boolean };
export type AdminUserPage = { items: AdminUser[]; total: number; page: number; size: number };

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fields: Record<string, string>;

  constructor(status: number, code: string, message: string, fields: Record<string, string> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fields = fields;
  }
}

const NETWORK_ERROR = "Can't reach the Tradexa server. Check your connection and try again.";

let accessToken: string | null = null;
let sessionListener: ((session: TokenResponse | null) => void) | null = null;
let refreshInFlight: Promise<TokenResponse | null> | null = null;

export function isOtpRequired(response: unknown): response is OtpRequiredResponse {
  return !!response && typeof response === "object" && (response as { otp_required?: unknown }).otp_required === true;
}

/** The auth context subscribes here to hear about refreshed or lost sessions. */
export function onSessionChange(listener: ((session: TokenResponse | null) => void) | null): void {
  sessionListener = listener;
}

export function setSession(session: TokenResponse | null): void {
  accessToken = session?.access_token ?? null;
  sessionListener?.(session);
}

async function parseError(response: Response): Promise<ApiError> {
  try {
    const body = await response.json() as { error?: { code?: string; message?: string; fields?: Record<string, string> } };
    if (body.error?.message) return new ApiError(response.status, body.error.code || "ERROR", body.error.message, body.error.fields);
  } catch {
    // not JSON
  }
  return new ApiError(response.status, "HTTP_ERROR", response.status >= 500 ? "Something went wrong. Please try again." : "The request failed. Please try again.");
}

async function send(path: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(path, { credentials: "include", ...init });
  } catch {
    throw new ApiError(0, "NETWORK_ERROR", NETWORK_ERROR);
  }
}

async function doRefresh(): Promise<TokenResponse | null> {
  const response = await send("/api/auth/refresh", { method: "POST" });
  if (!response.ok) {
    setSession(null);
    return null;
  }
  const session = await response.json() as TokenResponse;
  setSession(session);
  return session;
}

/**
 * Exchange the refresh cookie for a new access token. Concurrent callers share one
 * request, and tabs take turns (Web Locks), because a refresh token is single-use: two
 * simultaneous refreshes with the same cookie would look like token theft to the server.
 */
export function refreshSession(): Promise<TokenResponse | null> {
  if (refreshInFlight) return refreshInFlight;
  const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
  const run = locks
    ? new Promise<TokenResponse | null>((resolve, reject) => {
      locks.request("tradexa-refresh", async () => { resolve(await doRefresh()); }).catch(reject);
    })
    : doRefresh();
  const shared = run.catch(() => null).finally(() => { refreshInFlight = null; });
  refreshInFlight = shared;
  return shared;
}

type FetchOptions = { method?: string; body?: unknown; auth?: boolean };

async function request(path: string, { method = "GET", body, auth = true }: FetchOptions, retry = true): Promise<Response> {
  const headers: Record<string, string> = {};
  let payload: BodyInit | undefined;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const sentToken = auth ? accessToken : null;
  if (sentToken) headers.Authorization = `Bearer ${sentToken}`;

  const response = await send(path, { method, headers, body: payload });
  if (response.status === 401 && auth && retry) {
    // Only retry requests that carried a token (an expired one); a login 401 is final.
    const session = sentToken ? await refreshSession() : null;
    if (session) return request(path, { method, body, auth }, false);
  }
  if (!response.ok) throw await parseError(response);
  return response;
}

export async function apiFetch<T>(path: string, options: FetchOptions = {}): Promise<T> {
  const response = await request(path, options);
  if (response.status === 204) return undefined as T;
  return await response.json() as T;
}

/** Fetch an authenticated image (profile photos) and return an object URL for <img src>. */
export async function apiFetchObjectUrl(path: string): Promise<string> {
  const response = await request(path, {});
  return URL.createObjectURL(await response.blob());
}

// ---- endpoints -------------------------------------------------------------

export const authApi = {
  sendEmailOtp: (email: string) =>
    apiFetch<{ message: string }>("/api/auth/email/send-otp", { method: "POST", body: { email }, auth: false }),
  verifyEmailOtp: (email: string, code: string) =>
    apiFetch<{ email_verification_token: string; expires_in: number }>("/api/auth/email/verify-otp", { method: "POST", body: { email, code }, auth: false }),
  register: (body: { first_name: string; last_name: string; email: string; password: string; account_type: Role; accept_terms: boolean; email_verification_token?: string }) =>
    apiFetch<TokenResponse>("/api/auth/register", { method: "POST", body, auth: false }),
  login: (email: string, password: string, remember_me: boolean) =>
    apiFetch<LoginResponse>("/api/auth/login", { method: "POST", body: { email, password, remember_me }, auth: false }),
  verifyLoginOtp: (email: string, code: string, remember_me: boolean) =>
    apiFetch<TokenResponse>("/api/auth/login/verify-otp", { method: "POST", body: { email, code, remember_me }, auth: false }),
  google: (credential: string, remember_me: boolean, endpoint = "/api/auth/google") =>
    apiFetch<unknown>(endpoint, { method: "POST", body: { credential, remember_me }, auth: false }),
  logout: () => apiFetch<void>("/api/auth/logout", { method: "POST", auth: false }),
  forgotPassword: (email: string) =>
    apiFetch<{ message: string }>("/api/auth/password/forgot", { method: "POST", body: { email }, auth: false }),
  resetPassword: (email: string, code: string, new_password: string) =>
    apiFetch<{ message: string }>("/api/auth/password/reset", { method: "POST", body: { email, code, new_password }, auth: false }),
  changePassword: (current_password: string, new_password: string) =>
    apiFetch<ApiUser>("/api/auth/password/change", { method: "POST", body: { current_password, new_password } }),
};

export const usersApi = {
  me: () => apiFetch<ApiUser>("/api/users/me"),
  update: (body: { name?: string; phone?: string; company?: string }) =>
    apiFetch<ApiUser>("/api/users/me", { method: "PATCH", body }),
  uploadPhoto: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<{ photo_url: string }>("/api/users/me/photo", { method: "POST", body: form });
  },
};

export const adminApi = {
  listUsers: (params: { status?: VerificationState; role?: Role; q?: string; page?: number; size?: number }) => {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== "") query.set(key, String(value)); });
    return apiFetch<AdminUserPage>(`/api/admin/users?${query}`);
  },
  approve: (id: string) => apiFetch<AdminUser>(`/api/admin/users/${id}/approve`, { method: "POST" }),
  reject: (id: string, reason: string) => apiFetch<AdminUser>(`/api/admin/users/${id}/reject`, { method: "POST", body: { reason } }),
};

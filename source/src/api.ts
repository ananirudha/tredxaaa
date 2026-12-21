// Client for the Tradexa API (/api, proxied to the backend by Vite in development and by a
// Vercel rewrite in production, so the browser always talks to its own origin).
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
export type ApplicationStatus = "DRAFT" | "SUBMITTED" | "APPROVED" | "REJECTED" | "CHANGES_REQUESTED";
export type AccountStatus = "ACTIVE" | "SUSPENDED" | "DEACTIVATED";
export type AdminUser = ApiUser & {
  created_at: string;
  is_active: boolean;
  account_status: AccountStatus;
  last_login_at: string | null;
  email_verified: boolean;
  application_id: string | null;
  application_status: ApplicationStatus | null;
  application_reference: string | null;
  import_request_count: number;
  assignment_count: number;
};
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

export type DocumentKind = "LICENCE" | "TRADE_LICENCE" | "ETIN" | "BIN";
export type PaymentMethod = "bKash" | "Nagad" | "Debit/Credit card";
export type ApplicationDocument = { kind: DocumentKind; filename: string; size: number; content_type: string; uploaded_at: string };
export type ApplicationPayment = {
  id: string;
  method: PaymentMethod;
  status: "PENDING" | "SUCCEEDED" | "FAILED";
  /** Minor units (poisha): 100000 = ৳1,000. */
  amount: number;
  currency: string;
  failure_reason: string | null;
  paid_at: string | null;
  created_at: string;
};
export type Application = {
  id: string;
  reference: string | null;
  status: ApplicationStatus;
  account_type: Role;
  contact_name: string | null;
  contact_email: string | null;
  contact_phone: string | null;
  designation: string | null;
  company_name: string | null;
  business_type: string | null;
  address: string | null;
  district: string | null;
  city: string | null;
  country: string | null;
  business_phone: string | null;
  website: string | null;
  licence_number: string | null;
  licence_registration_date: string | null;
  licence_issue_date: string | null;
  licence_expiry_date: string | null;
  issuing_authority: string | null;
  customs_station: string | null;
  trade_licence_number: string | null;
  etin_number: string | null;
  bin_vat_number: string | null;
  documents: ApplicationDocument[];
  /** The latest payment attempt. */
  payment: ApplicationPayment | null;
  /** Steps 2–5 whose saved values pass validation. */
  completed_steps: number[];
  can_pay: boolean;
  fee_amount: number;
  fee_currency: string;
  submitted_at: string | null;
  resubmitted_at: string | null;
  reviewed_at: string | null;
  review_note: string | null;
  /** Document kinds this account type must upload (from the administrator's settings). */
  required_documents: DocumentKind[];
  review_sla_hours: number;
  /** Set while the status is CHANGES_REQUESTED. */
  changes_requested: ChangesRequested | null;
};
export type ChangesRequested = { message: string; documents: DocumentKind[]; steps: number[]; requested_at: string };
export type ApplicationRequirements = { required_documents: Record<string, DocumentKind[]>; fee_amount: number; fee_currency: string; review_sla_hours: number };
export type AdminApplication = Application & {
  user_id: string;
  reviewed_by: string | null;
  payments: ApplicationPayment[];
  created_at: string;
  updated_at: string;
};
export type PersonalStep = { contact_name: string; contact_email: string; contact_phone: string; designation: string };
export type BusinessStep = {
  company_name: string; business_type: string; address: string; district: string; city: string; country: string;
  business_phone?: string | null; website?: string | null;
};
export type LegalStep = {
  licence_number: string; licence_registration_date?: string | null; licence_expiry_date?: string | null;
  licence_issue_date?: string | null; issuing_authority?: string | null; customs_station?: string | null;
  trade_licence_number: string; etin_number: string; bin_vat_number?: string | null;
};

/** Empty = same origin (Vite proxy locally, Vercel rewrite in production). */
const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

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
    return await fetch(path.startsWith("/") ? `${API_BASE}${path}` : path, { credentials: "include", ...init });
  } catch {
    throw new ApiError(0, "NETWORK_ERROR", NETWORK_ERROR);
  }
}

async function doRefresh(): Promise<TokenResponse | null> {
  const response = await send("/api/auth/refresh", { method: "POST" });
  if (!response.ok) {
    // Only a rejected refresh token ends the session. A 5xx (e.g. the API waking up or
    // redeploying) keeps the person signed in so an open form isn't thrown away.
    if (response.status === 401 || response.status === 403) setSession(null);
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

type FetchOptions = { method?: string; body?: unknown; auth?: boolean; headers?: Record<string, string> };

async function request(path: string, { method = "GET", body, auth = true, headers: extraHeaders }: FetchOptions, retry = true): Promise<Response> {
  const headers: Record<string, string> = { ...extraHeaders };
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
    if (session) return request(path, { method, body, auth, headers: extraHeaders }, false);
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

/** Fetch an authenticated file (documents) as a Blob. */
export async function apiFetchBlob(path: string): Promise<Blob> {
  const response = await request(path, {});
  return await response.blob();
}

function parseXhrError(xhr: XMLHttpRequest): ApiError {
  try {
    const body = JSON.parse(xhr.responseText) as { error?: { code?: string; message?: string; fields?: Record<string, string> } };
    if (body.error?.message) return new ApiError(xhr.status, body.error.code || "ERROR", body.error.message, body.error.fields);
  } catch {
    // not JSON
  }
  return new ApiError(xhr.status, "HTTP_ERROR", xhr.status >= 500 ? "Something went wrong. Please try again." : "The upload failed. Please try again.");
}

function sendUpload<T>(path: string, form: FormData, onProgress: (fraction: number) => void, signal?: AbortSignal): Promise<{ status: number; body?: T; error?: ApiError; sentToken: string | null }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const sentToken = accessToken;
    xhr.open("POST", path.startsWith("/") ? `${API_BASE}${path}` : path);
    xhr.withCredentials = true;
    if (sentToken) xhr.setRequestHeader("Authorization", `Bearer ${sentToken}`);
    xhr.upload.onprogress = (event) => { if (event.lengthComputable) onProgress(event.loaded / event.total); };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try { resolve({ status: xhr.status, body: JSON.parse(xhr.responseText) as T, sentToken }); } catch { resolve({ status: xhr.status, error: parseXhrError(xhr), sentToken }); }
      } else {
        resolve({ status: xhr.status, error: parseXhrError(xhr), sentToken });
      }
    };
    xhr.onerror = () => reject(new ApiError(0, "NETWORK_ERROR", NETWORK_ERROR));
    xhr.onabort = () => reject(new ApiError(0, "ABORTED", "The upload was cancelled."));
    signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(form);
  });
}

/**
 * Upload a multipart form with real progress (fetch can't report upload progress).
 * Like apiFetch, an expired access token is refreshed once and the upload is retried.
 */
export async function apiUpload<T>(path: string, form: FormData, onProgress: (fraction: number) => void, signal?: AbortSignal): Promise<T> {
  let result = await sendUpload<T>(path, form, onProgress, signal);
  if (result.status === 401 && result.sentToken && await refreshSession()) {
    onProgress(0);
    result = await sendUpload<T>(path, form, onProgress, signal);
  }
  if (result.error) throw result.error;
  return result.body as T;
}

export function newIdempotencyKey(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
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
  sessions: () => apiFetch<SessionInfo[]>("/api/auth/sessions"),
  revokeSession: (familyId: string) => apiFetch<void>(`/api/auth/sessions/${familyId}`, { method: "DELETE" }),
  logoutAll: () => apiFetch<void>("/api/auth/logout-all", { method: "POST" }),
};

/** One signed-in device (a refresh-token family). */
export type SessionInfo = {
  family_id: string; started_at: string; last_active_at: string; expires_at: string;
  user_agent: string | null; ip: string | null; persistent: boolean; current: boolean;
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

export const applicationsApi = {
  requirements: () => apiFetch<ApplicationRequirements>("/api/applications/requirements", { auth: false }),
  me: () => apiFetch<Application>("/api/applications/me"),
  savePersonal: (body: PersonalStep) => apiFetch<Application>("/api/applications/me/personal", { method: "PUT", body }),
  saveBusiness: (body: BusinessStep) => apiFetch<Application>("/api/applications/me/business", { method: "PUT", body }),
  saveLegal: (body: LegalStep) => apiFetch<Application>("/api/applications/me/legal", { method: "PUT", body }),
  uploadDocument: (kind: DocumentKind, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<Application>(`/api/applications/me/documents/${kind}`, { method: "POST", body: form });
  },
  deleteDocument: (kind: DocumentKind) => apiFetch<void>(`/api/applications/me/documents/${kind}`, { method: "DELETE" }),
  /** Pass the same idempotencyKey to retry one payment attempt safely. */
  pay: (method: PaymentMethod, simulateFailure = false, idempotencyKey: string = newIdempotencyKey()) =>
    apiFetch<ApplicationPayment>("/api/applications/me/payments", {
      method: "POST",
      body: simulateFailure ? { method, simulate_failure: true } : { method },
      headers: { "Idempotency-Key": idempotencyKey },
    }),
  submit: () => apiFetch<Application>("/api/applications/me/submit", { method: "POST" }),
};

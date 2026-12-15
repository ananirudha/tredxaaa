// Small client for the Tradexa API.
// The access token lives only in memory; the refresh token is an httpOnly cookie the browser sends to /auth.

import type { Role } from "../types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "/api/v1").replace(/\/$/, "");

export type ApiRole = "IMPORTER_OWNER" | "IMPORTER_STAFF" | "CNF_REVIEWER" | "PLATFORM_ADMIN";

export type Company = {
  id: string;
  kind: "IMPORTER" | "EXPORTER" | "CNF" | "PLATFORM";
  name: string | null;
  contact_email: string | null;
  contact_phone: string | null;
  address: string | null;
  country: string | null;
};

export type Me = {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  full_name: string;
  phone: string | null;
  role: ApiRole;
  role_label: Role;
  permissions: string[];
  company: Company;
};

type TokenResponse = { access_token: string; expires_in: number; user: Me };

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
  ) {
    super(message);
  }
}

let accessToken: string | null = null;
let refreshing: Promise<Me | null> | null = null;
let onSignedOut: (() => void) | null = null;

export function setSignedOutHandler(handler: () => void) {
  onSignedOut = handler;
}

function headers(extra?: HeadersInit): Headers {
  const h = new Headers(extra);
  h.set("X-Requested-With", "tradexa");
  if (accessToken) h.set("Authorization", `Bearer ${accessToken}`);
  return h;
}

async function parse<T>(response: Response): Promise<T> {
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  const body = text ? JSON.parse(text) : undefined;
  if (!response.ok) {
    const error = body?.error;
    throw new ApiError(
      response.status,
      error?.code ?? "error",
      error?.message ?? (response.status === 404 ? "The Tradexa API is not reachable." : "Request failed. Please try again."),
      error?.details,
    );
  }
  return body as T;
}

async function raw(path: string, init: RequestInit = {}): Promise<Response> {
  try {
    return await fetch(`${API_BASE}${path}`, { ...init, credentials: "include", headers: headers(init.headers) });
  } catch {
    throw new ApiError(0, "network_error", "Could not reach the Tradexa server. Check your connection and try again.");
  }
}

function acceptTokens(data: TokenResponse): Me {
  accessToken = data.access_token;
  return data.user;
}

/** Restores a session from the refresh cookie. Returns null when there is no valid session. */
export function refreshSession(): Promise<Me | null> {
  if (!refreshing) {
    refreshing = raw("/auth/refresh", { method: "POST" })
      .then(async (response) => (response.ok ? acceptTokens(await parse<TokenResponse>(response)) : null))
      .catch(() => null)
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

/** Calls the API, refreshing the access token once if it has expired. */
export async function api<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = init;
  const request: RequestInit = json === undefined ? rest : {
    ...rest,
    body: JSON.stringify(json),
    headers: { "Content-Type": "application/json", ...(rest.headers as Record<string, string> | undefined) },
  };
  let response = await raw(path, request);
  if (response.status === 401 && accessToken && !path.startsWith("/auth/")) {
    const restored = await refreshSession();
    if (!restored) {
      accessToken = null;
      onSignedOut?.();
    } else {
      response = await raw(path, request);
    }
  }
  return parse<T>(response);
}

export const auth = {
  async login(email: string, password: string, rememberMe: boolean): Promise<Me> {
    return acceptTokens(await api<TokenResponse>("/auth/login", { method: "POST", json: { email, password, remember_me: rememberMe } }));
  },
  async register(input: { first_name: string; last_name: string; email: string; password: string; accepted_terms: boolean }): Promise<Me> {
    return acceptTokens(await api<TokenResponse>("/auth/register", { method: "POST", json: input }));
  },
  async google(credential: string): Promise<Me> {
    return acceptTokens(await api<TokenResponse>("/auth/google", { method: "POST", json: { credential } }));
  },
  async acceptInvitation(input: { token: string; first_name: string; last_name: string; password: string }): Promise<Me> {
    return acceptTokens(await api<TokenResponse>("/auth/invitations/accept", { method: "POST", json: input }));
  },
  async logout(): Promise<void> {
    try {
      await api("/auth/logout", { method: "POST" });
    } finally {
      accessToken = null;
    }
  },
  forgotPassword(email: string) {
    return api<{ message: string }>("/auth/password/forgot", { method: "POST", json: { email } });
  },
  resetPassword(token: string, newPassword: string) {
    return api<{ message: string }>("/auth/password/reset", { method: "POST", json: { token, new_password: newPassword } });
  },
};

export const account = {
  updateMe(input: { first_name?: string; last_name?: string; phone?: string | null }) {
    return api<Me>("/me", { method: "PATCH", json: input });
  },
  changePassword(currentPassword: string, newPassword: string) {
    return api<{ message: string }>("/me/password", { method: "POST", json: { current_password: currentPassword, new_password: newPassword } });
  },
  updateCompany(input: { name?: string }) {
    return api<Company>("/company", { method: "PATCH", json: input });
  },
};

export type UploadProgress = (fraction: number) => void;

function sendForm<T>(path: string, form: FormData, onProgress?: UploadProgress): Promise<{ status: number; body: T | { error?: { code?: string; message?: string; details?: unknown } } }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}${path}`);
    xhr.withCredentials = true;
    xhr.setRequestHeader("X-Requested-With", "tradexa");
    if (accessToken) xhr.setRequestHeader("Authorization", `Bearer ${accessToken}`);
    xhr.upload.onprogress = (event) => { if (event.lengthComputable) onProgress?.(event.loaded / event.total); };
    xhr.onload = () => {
      let body;
      try { body = xhr.responseText ? JSON.parse(xhr.responseText) : undefined; } catch { body = undefined; }
      resolve({ status: xhr.status, body });
    };
    xhr.onerror = () => reject(new ApiError(0, "network_error", "Could not reach the Tradexa server. Check your connection and try again."));
    xhr.send(form);
  });
}

/** Uploads multipart form data with progress, refreshing the access token once if needed. */
export async function upload<T>(path: string, buildForm: () => FormData, onProgress?: UploadProgress): Promise<T> {
  let result = await sendForm<T>(path, buildForm(), onProgress);
  if (result.status === 401 && accessToken) {
    if (await refreshSession()) result = await sendForm<T>(path, buildForm(), onProgress);
    else { accessToken = null; onSignedOut?.(); }
  }
  if (result.status < 200 || result.status >= 300) {
    const error = (result.body as { error?: { code?: string; message?: string; details?: unknown } } | undefined)?.error;
    throw new ApiError(result.status, error?.code ?? "error", error?.message ?? (result.status === 413 ? "The upload is too large." : "Upload failed. Please try again."), error?.details);
  }
  return result.body as T;
}

/** Turns an API-relative link (e.g. /api/v1/files/...) into one the browser can open. */
export function apiLink(url: string): string {
  if (/^https?:\/\//.test(url)) return url;
  if (/^https?:\/\//.test(API_BASE)) return new URL(url, API_BASE).toString();
  return url;
}

export function errorMessage(error: unknown, fallback = "Something went wrong. Please try again."): string {
  return error instanceof ApiError || error instanceof Error ? error.message || fallback : fallback;
}

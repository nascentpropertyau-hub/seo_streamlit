// Tiny API client: adds the JWT, refreshes it once when it has expired, and throws readable errors.
const BASE = "/api/v1";

export type Tokens = { access_token: string; refresh_token: string };

export const tokenStore = {
  get: (): Tokens | null => {
    try { return JSON.parse(localStorage.getItem("tokens") || "null"); } catch { return null; }
  },
  set: (t: Tokens) => localStorage.setItem("tokens", JSON.stringify(t)),
  clear: () => localStorage.removeItem("tokens"),
};

export class ApiError extends Error {
  constructor(public status: number, message: string, public detail?: any) { super(message); }
}

async function raw(path: string, init: RequestInit = {}, access?: string) {
  const headers = new Headers(init.headers);
  if (init.body) headers.set("Content-Type", "application/json");
  if (access) headers.set("Authorization", `Bearer ${access}`);
  return fetch(BASE + path, { ...init, headers });
}

async function refreshTokens(): Promise<Tokens | null> {
  const t = tokenStore.get();
  if (!t) return null;
  const r = await raw("/auth/refresh", { method: "POST", body: JSON.stringify({ refresh_token: t.refresh_token }) });
  if (!r.ok) return null;
  const fresh = await r.json();
  tokenStore.set(fresh);
  return fresh;
}

export async function api<T = any>(path: string, init: RequestInit = {}): Promise<T> {
  let t = tokenStore.get();
  let res = await raw(path, init, t?.access_token);
  if (res.status === 401 && t) {
    t = await refreshTokens();
    if (t) res = await raw(path, init, t.access_token);
  }
  if (res.status === 401) { tokenStore.clear(); window.dispatchEvent(new Event("auth-expired")); }
  if (!res.ok) {
    let msg = res.statusText;
    let detail: any;
    try {
      const body = await res.json();
      detail = body.detail;
      msg = typeof detail === "string" ? detail : detail?.message ?? JSON.stringify(detail);
    } catch { /* keep statusText */ }
    throw new ApiError(res.status, msg || "Request failed", detail);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

export async function login(email: string, password: string) {
  const r = await raw("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
  if (!r.ok) {
    const body = await r.json().catch(() => ({}));
    throw new ApiError(r.status, typeof body.detail === "string" ? body.detail : "Login failed");
  }
  tokenStore.set(await r.json());
}

/** Downloads a file from an authenticated endpoint (a plain link cannot send the login token). */
export async function download(path: string, fallbackName: string) {
  let t = tokenStore.get();
  let res = await raw(path, {}, t?.access_token);
  if (res.status === 401 && t) {
    t = await refreshTokens();
    if (t) res = await raw(path, {}, t.access_token);
  }
  if (!res.ok) {
    let msg = res.statusText;
    try { const b = await res.json(); if (typeof b.detail === "string") msg = b.detail; } catch { /* keep statusText */ }
    throw new ApiError(res.status, msg || "Download failed");
  }
  const m = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "");
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url; a.download = m ? m[1] : fallbackName;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

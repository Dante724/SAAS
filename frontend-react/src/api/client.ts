// Tekly API client — reuses the EXISTING session (same-origin cookie/token).
// No auth redesign, no CORS: the React bundle is served from the same origin as
// the live app, so the browser sends the logged-in session automatically.
// Endpoints are the existing FastAPI ones (see inventory/endpoints.txt).

import { forgetHome } from "../pages/home/landing";
import { forgetCartNames } from "../lib/savedCarts";

const BASE = "/api";

// Global branch scope (legacy App.locationId). When set, every GET gets
// ?location_id=… appended so lists show one branch — the switcher lives in the
// Shell top bar. ponytail: GET-only + string-append; writes carry their own
// location_id in the body where the backend needs it.
export function getLocationScope(): string { try { return localStorage.getItem("ros_loc") || ""; } catch { return ""; } }
export function setLocationScope(id: string) { try { localStorage.setItem("ros_loc", id || ""); } catch { /* ignore */ } }
function scoped(method: string, path: string): string {
  const loc = getLocationScope();
  if (!loc || method !== "GET" || path.startsWith("/staff/locations") || path.startsWith("/auth/")) return path;
  if (/[?&]location_id=/.test(path)) return path;   // the screen asked for one branch itself: its choice wins
  return path + (path.includes("?") ? "&" : "?") + "location_id=" + encodeURIComponent(loc);
}

// The vanilla app stores its bearer token in localStorage under this key in some
// builds; if present we forward it. Cookie-based sessions work without it.
function authHeader(): Record<string, string> {
  try {
    // The vanilla app stores its bearer token under "ros_tok" (see core.js).
    // We keep the older keys as fallbacks for safety.
    const t =
      localStorage.getItem("ros_tok") ||
      localStorage.getItem("ros_token") ||
      localStorage.getItem("token") ||
      "";
    return t ? { Authorization: `Bearer ${t}` } : {};
  } catch {
    return {};
  }
}

// Which app is calling, sent as X-Tekly-Client. Tekly Go sets "go/<version>" at start-up so the
// server can tell actions made on a phone from the web app's (the Go pilot report); the web app
// leaves it empty and sends nothing.
let clientTag = "";
export function setClientTag(tag: string) { clientTag = tag; }
export function clientHeader(): Record<string, string> { return clientTag ? { "X-Tekly-Client": clientTag } : {}; }

// Council M13: a request that hangs (dead wifi, a captive portal, a server that stopped
// answering) used to hang forever, and a dropped connection showed the browser's raw
// "Failed to fetch". Every JSON call now gives up after REQUEST_TIMEOUT_MS, and both cases throw
// an ApiError with status 0 and this sentence. A retry of a create or an add sent with postOnce
// reuses its Idempotency-Key, so a request that did reach the server is not carried out twice.
export const REQUEST_TIMEOUT_MS = 25_000;
export const NO_CONNECTION = "No connection. Check your internet and try again.";

export type RequestOptions = { signal?: AbortSignal };

/** fetch with a timeout (0 = none) composed with the caller's signal. A network failure or the
 *  timeout becomes ApiError(0, NO_CONNECTION); the caller's own abort is rethrown as it is. */
async function send(url: string, init: RequestInit, timeoutMs: number, opts?: RequestOptions): Promise<Response> {
  const caller = opts?.signal;
  if (caller?.aborted) throw caller.reason ?? new DOMException("The request was cancelled", "AbortError");
  const ctl = new AbortController();
  const onCallerAbort = () => ctl.abort(caller!.reason);
  caller?.addEventListener("abort", onCallerAbort, { once: true });
  const timer = timeoutMs > 0
    ? setTimeout(() => ctl.abort(new DOMException("The request timed out", "TimeoutError")), timeoutMs)
    : undefined;
  try {
    return await fetch(url, { ...init, signal: ctl.signal });
  } catch (e) {
    if (caller?.aborted) throw e;   // cancelled on purpose (left the page): not a lost connection
    throw new ApiError(0, NO_CONNECTION);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
    caller?.removeEventListener("abort", onCallerAbort);
  }
}

async function request<T>(method: string, path: string, body?: unknown, extra?: Record<string, string>, opts?: RequestOptions): Promise<T> {
  const res = await send(BASE + scoped(method, path), {
    method,
    credentials: "include", // send the existing session cookie
    headers: {
      "Content-Type": "application/json",
      ...authHeader(),
      ...clientHeader(),
      ...(extra || {}),
    },
    body: body != null ? JSON.stringify(body) : undefined,
  }, REQUEST_TIMEOUT_MS, opts);
  if (!res.ok) {
    // An expired or invalid session goes back to the sign-in page.
    if (res.status === 401) {
      try {
        localStorage.removeItem("ros_tok");
      } catch {
        /* ignore */
      }
      forgetHome();   // whoever signs in next lands on their own page
      forgetCartNames();
      if (typeof window !== "undefined" && window.location.pathname !== "/login") {
        // Tekly Go comes back to itself after signing in; the web app lands on its home page.
        const p = window.location.pathname;
        window.location.replace(p === "/go" || p.startsWith("/go/") ? "/login?next=" + encodeURIComponent(p) : "/login");
      }
    }
    const text = await res.text().catch(() => "");
    throw new ApiError(res.status, text || res.statusText);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// One validation problem in words that name the field: {"loc":["body","lines",0,"line_type"],
// "msg":"Field required"} → "Line 1: line type is required".
function fieldProblem(x: any): string {
  const msg = String(x?.msg ?? x ?? "").replace(/^Value error, /, "");
  const loc: (string | number)[] = Array.isArray(x?.loc) ? x.loc.filter((p: any) => p !== "body" && p !== "query" && p !== "path") : [];
  if (!loc.length) return msg;
  const parts: string[] = [];
  loc.forEach((p, i) => {
    if (typeof p === "number") {
      const prev = parts.pop() || "item";
      parts.push(`${prev.replace(/s$/, "")} ${p + 1}`);
    } else parts.push(String(p).replace(/_id$/, "").replace(/_/g, " "));
    if (i === 0 && parts.length) parts[0] = parts[0].charAt(0).toUpperCase() + parts[0].slice(1);
  });
  const where = parts.length > 1 ? `${parts.slice(0, -1).join(", ")}: ${parts[parts.length - 1]}` : parts[0];
  if (/^field required$/i.test(msg)) return `${where} is required`;
  return `${where}: ${msg.charAt(0).toLowerCase()}${msg.slice(1)}`;
}

// The server answers errors as {"detail": "..."} (or a list of field problems). Show the
// sentence, not the JSON; the raw body stays on `.body` for anything that needs it.
export function readableError(raw: string): string {
  try {
    const j = JSON.parse(raw);
    const d = j?.detail ?? j?.message ?? j?.error;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return [...new Set(d.map(fieldProblem))].join("; ");
    if (d && typeof d === "object" && typeof d.message === "string") return d.message;
  } catch { /* not JSON */ }
  return raw;
}

export class ApiError extends Error {
  status: number;
  body: string;
  constructor(status: number, message: string) {
    super(readableError(message));
    this.status = status;
    this.body = message;
  }
}

// Print/PDF: the /print/* endpoints return PDF bytes and require the bearer
// token, so window.open(url) would 401. Fetch with auth, then open the blob in a
// new tab. Reused by WO, PO, invoice and payroll print buttons.
export async function openAuthedDoc(path: string): Promise<void> {
  const res = await send(BASE + path, { credentials: "include", headers: { ...authHeader(), ...clientHeader() } }, 0);
  if (!res.ok) throw new ApiError(res.status, (await res.text().catch(() => "")) || res.statusText);
  const blob = await res.blob();
  // A blob URL runs with this app's origin, so only open types that can't execute script;
  // anything else (HTML, SVG, XML, unknown) is downloaded as an opaque file instead.
  if (!isInlineSafeType(blob.type)) {
    const url = URL.createObjectURL(new Blob([blob], { type: "application/octet-stream" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = downloadName(res.headers.get("content-disposition"));
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    return;
  }
  const url = URL.createObjectURL(blob);
  window.open(url, "_blank");
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

const INLINE_SAFE = /^(application\/pdf|image\/(png|jpeg|gif|webp|heic|heif)|audio\/[\w.+-]+|video\/[\w.+-]+|text\/plain)(;|$)/i;

export function isInlineSafeType(type: string): boolean {
  return INLINE_SAFE.test((type || "").trim());
}

function downloadName(disposition: string | null): string {
  const m = /filename\*=UTF-8''([^;]+)/i.exec(disposition || "");
  try { if (m) return decodeURIComponent(m[1]); } catch { return "download"; }
  return /filename="([^"]+)"/i.exec(disposition || "")?.[1] || "download";
}

// Fetch a file with the session and save it (templates, exports) — never opened inline. With a
// body it is POSTed as JSON (an export of the selected rows sends their ids).
export async function downloadAuthed(path: string, body?: unknown): Promise<void> {
  const init: RequestInit = body === undefined
    ? { credentials: "include", headers: { ...authHeader() } }
    : { method: "POST", credentials: "include", headers: { "Content-Type": "application/json", ...authHeader(), ...clientHeader() }, body: JSON.stringify(body) };
  const res = await send(BASE + path, init, 0);
  if (!res.ok) throw new ApiError(res.status, (await res.text().catch(() => "")) || res.statusText);
  const url = URL.createObjectURL(new Blob([await res.blob()], { type: "application/octet-stream" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = downloadName(res.headers.get("content-disposition"));
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

// Multipart upload (no JSON Content-Type → browser sets the boundary). Reuses the session.
async function postForm<T>(path: string, form: FormData): Promise<T> {
  // No timeout: a photo or a file on a slow line can take longer than a JSON call.
  const res = await send(BASE + path, { method: "POST", credentials: "include", headers: { ...authHeader(), ...clientHeader() }, body: form }, 0);
  if (!res.ok) throw new ApiError(res.status, (await res.text().catch(() => "")) || res.statusText);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** A fresh key for one money action. Keep it while the same action is retried (double click,
 *  timeout) and make a new one once it has gone through, so the server posts it once. */
export function idempotencyKey(): string {
  try { return `web-${crypto.randomUUID()}`; } catch { return `web-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`; }
}

export const api = {
  get: <T>(p: string, opts?: RequestOptions) => request<T>("GET", p, undefined, undefined, opts),
  // `headers`: e.g. If-Match when a POST saves a job (the job's customer).
  post: <T>(p: string, b?: unknown, headers?: Record<string, string>) => request<T>("POST", p, b, headers),
  // Creates and payments a double click, a retry or a phone could send twice: the server runs one
  // request per Idempotency-Key and answers a repeat with the first result (backend/services/idempotency.py).
  postOnce: <T>(p: string, b: unknown, key: string) => request<T>("POST", p, b, { "Idempotency-Key": key }),
  postForm,
  // `headers`: e.g. If-Match on a job header edit (pages/orders/orderVersion.ts).
  patch: <T>(p: string, b?: unknown, headers?: Record<string, string>) => request<T>("PATCH", p, b, headers),
  put: <T>(p: string, b?: unknown) => request<T>("PUT", p, b),
  del: <T>(p: string) => request<T>("DELETE", p),
};

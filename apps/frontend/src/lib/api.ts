// Thin fetch wrapper. Auth is the httpOnly cookie set by the backend (credentials: include);
// the X-Requested-With header is the CSRF guard required for cookie-authenticated writes.
export const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL || "").replace(/\/$/, "") + "/api/v1";

export class ApiError extends Error {
  status: number;
  code: string;
  details: unknown;
  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message || code);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

type Query = Record<string, string | number | boolean | null | undefined>;

export function qs(params?: Query): string {
  if (!params) return "";
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

export function apiUrl(path: string, params?: Query): string {
  return `${API_BASE}${path}${qs(params)}`;
}

let onUnauthenticated: (() => void) | null = null;
export function setUnauthenticatedHandler(fn: (() => void) | null) {
  onUnauthenticated = fn;
}

export async function api<T = unknown>(
  path: string,
  opts: { method?: string; query?: Query; json?: unknown; form?: FormData; signal?: AbortSignal } = {},
): Promise<T> {
  const headers: Record<string, string> = { "X-Requested-With": "campusface", Accept: "application/json" };
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.json);
  }
  let res: Response;
  try {
    res = await fetch(apiUrl(path, opts.query), {
      method: opts.method || (body ? "POST" : "GET"),
      headers,
      body,
      credentials: "include",
      signal: opts.signal,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "NETWORK_ERROR", "Cannot reach the server. Check your connection.");
  }
  if (res.status === 204) return undefined as T;
  let data: unknown = null;
  const text = await res.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!res.ok) {
    const err = (data as { error?: { code?: string; message?: string; details?: unknown } } | null)?.error;
    if (res.status === 401 && path !== "/auth/login" && onUnauthenticated) onUnauthenticated();
    throw new ApiError(
      res.status,
      err?.code || `HTTP_${res.status}`,
      err?.message || res.statusText || "Request failed",
      err?.details,
    );
  }
  return data as T;
}

export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    const map: Record<string, string> = {
      NO_FACE_DETECTED: "No face was detected in the image.",
      MULTIPLE_FACES: "More than one face was detected.",
      FACE_TOO_SMALL: "The face is too small. Move closer to the camera.",
      FACE_TOO_BLURRY: "The image is too blurry. Hold still and retry.",
      RATE_LIMITED: "Too many requests. Please wait a moment and retry.",
      ENGINE_UNAVAILABLE: "The recognition engine is unavailable. Try again shortly.",
      DUPLICATE_PERSON_CODE: "A person with this ID already exists.",
      IMAGE_LIMIT: "A person can have at most 5 enrollment images.",
      FORBIDDEN: "You do not have permission to do that.",
      UNAUTHENTICATED: "Invalid credentials or session expired.",
      PAYLOAD_TOO_LARGE: "The file is too large.",
      UNSUPPORTED_MEDIA_TYPE: "Unsupported file type (use JPEG or PNG).",
      PASSWORD_CHANGE_REQUIRED: "You must change your temporary password first. Open the dashboard, sign in and set a new password.",
    };
    return map[e.code] || e.message;
  }
  return e instanceof Error ? e.message : "Unexpected error";
}

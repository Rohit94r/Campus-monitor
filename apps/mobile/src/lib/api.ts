import type { Camera, RecognizeResult, User } from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

const FRIENDLY: Record<string, string> = {
  NO_FACE_DETECTED: "No face found in the photo. Move closer, face the camera and try again.",
  FACE_TOO_SMALL: "The face is too small. Move closer and retake.",
  FACE_TOO_BLURRY: "The photo is too blurry. Hold steady and retake.",
  RATE_LIMITED: "Too many requests. Wait a moment and try again.",
  UNAUTHENTICATED: "Session expired. Please sign in again.",
  FORBIDDEN: "Your account is not allowed to run recognition (operator role needed).",
};

async function request<T>(
  baseUrl: string,
  path: string,
  init: RequestInit & { token?: string | null; timeoutMs?: number } = {},
): Promise<T> {
  const { token, timeoutMs = 20000, headers, ...rest } = init;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(`${baseUrl}/api/v1${path}`, {
      ...rest,
      headers: { Accept: "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}), ...headers },
      signal: ctrl.signal,
    });
    if (!res.ok) {
      let code = "HTTP_ERROR";
      let message = `Server returned ${res.status}`;
      try {
        const body = await res.json();
        if (body?.error) {
          code = body.error.code ?? code;
          message = body.error.message || message;
        }
      } catch {
        /* non-JSON error body */
      }
      if (res.status === 401) code = "UNAUTHENTICATED";
      if (res.status === 403) code = "FORBIDDEN";
      throw new ApiError(res.status, code, FRIENDLY[code] ?? message);
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  } catch (e) {
    if (e instanceof ApiError) throw e;
    if ((e as Error)?.name === "AbortError") {
      throw new ApiError(0, "TIMEOUT", "The server took too long to respond. Check your connection and try again.");
    }
    throw new ApiError(0, "NETWORK", "Cannot reach the server. Check the server URL and your network (HTTPS required outside the LAN).");
  } finally {
    clearTimeout(timer);
  }
}

export async function login(baseUrl: string, username: string, password: string) {
  return request<{ access_token: string; expires_in: number; user: User }>(baseUrl, "/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
}

export async function me(baseUrl: string, token: string) {
  return request<User>(baseUrl, "/auth/me", { token });
}

export async function listCameras(baseUrl: string, token: string): Promise<Camera[]> {
  const data = await request<Camera[] | { items: Camera[] }>(baseUrl, "/cameras?active=true&kind=mobile", { token });
  const items = Array.isArray(data) ? data : (data.items ?? []);
  return items.filter((c) => c.active !== false);
}

export async function changePassword(baseUrl: string, token: string, currentPassword: string, newPassword: string) {
  return request<void>(baseUrl, "/auth/change-password", {
    method: "POST",
    token,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  });
}

export interface Place {
  cameraId?: string;
  location?: string;
}

export async function recognize(baseUrl: string, token: string, imageUri: string, place: Place) {
  const form = new FormData();
  // React Native FormData accepts {uri,name,type}; the web build needs a real Blob.
  if (typeof document !== "undefined") {
    const blob = await (await fetch(imageUri)).blob();
    form.append("image", blob, "capture.jpg");
  } else {
    form.append("image", { uri: imageUri, name: "capture.jpg", type: "image/jpeg" } as unknown as Blob);
  }
  form.append("source", "mobile_camera");
  if (place.cameraId) form.append("camera_id", place.cameraId);
  if (place.location) form.append("location", place.location);
  return request<RecognizeResult>(baseUrl, "/recognize", {
    method: "POST",
    body: form,
    token,
    timeoutMs: 30000,
  });
}

/** Snapshot images require the Bearer token, so we hand <Image> a source with headers. */
export function snapshotSource(baseUrl: string, token: string, sightingId: string) {
  return {
    uri: `${baseUrl}/api/v1/snapshots/${sightingId}`,
    headers: { Authorization: `Bearer ${token}` },
  };
}

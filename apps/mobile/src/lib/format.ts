import type { RecognizeStatus } from "./types";

export function pct(confidence: number | null | undefined): string {
  if (confidence == null || Number.isNaN(confidence)) return "-";
  return `${Math.round(Math.max(0, Math.min(1, confidence)) * 1000) / 10}%`;
}

export function statusLabel(status: RecognizeStatus): string {
  switch (status) {
    case "identified":
      return "Identified";
    case "needs_review":
      return "Unknown / Needs review";
    default:
      return "Unknown";
  }
}

/** Normalise a user-typed server URL: trim, add scheme, strip trailing slashes / /api/v1. */
export function normalizeBaseUrl(input: string): string {
  let u = input.trim();
  if (!u) return "";
  if (!/^https?:\/\//i.test(u)) u = `https://${u}`;
  return u.replace(/\/+$/, "").replace(/\/api\/v1$/i, "");
}

export function isInsecure(url: string): boolean {
  return /^http:\/\//i.test(url);
}

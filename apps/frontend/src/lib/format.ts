export function fmtDateTime(iso?: string | null): string {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "-";
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" });
}

export function fmtTime(iso?: string | null): string {
  if (!iso) return "-";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "-" : d.toLocaleTimeString(undefined, { timeStyle: "medium" });
}

export function timeAgo(iso?: string | null, now: number = Date.now()): string {
  if (!iso) return "never";
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "never";
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 10) return "just now";
  if (s < 60) return `${s}s ago`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 48) return `${h} h ago`;
  return `${Math.round(h / 24)} d ago`;
}

export function pct(conf?: number | null): string {
  if (conf === null || conf === undefined) return "-";
  return `${(conf * 100).toFixed(1)}%`;
}

export const STATUS_LABEL: Record<string, string> = {
  identified: "Identified",
  confirmed: "Confirmed",
  needs_review: "Unknown / Needs review",
  unknown: "Unknown",
  rejected: "Rejected",
};

/** Convert a <input type="datetime-local"> value (local time) to an ISO UTC string. */
export function localToIso(v: string): string | undefined {
  if (!v) return undefined;
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString();
}

export const COLLEGE_NAME = process.env.NEXT_PUBLIC_COLLEGE_NAME || "Demo College";
export const COLLEGE_LOGO_URL = process.env.NEXT_PUBLIC_COLLEGE_LOGO_URL || "";

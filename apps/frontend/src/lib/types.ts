export type Role = "admin" | "operator" | "viewer";
export type PersonRole = "student" | "teacher";
export type SightingStatus = "identified" | "needs_review" | "unknown" | "confirmed" | "rejected";

export interface User {
  id: string;
  username: string;
  role: Role;
  full_name?: string | null;
  email?: string | null;
  must_change_password?: boolean;
  is_active?: boolean;
  last_login_at?: string | null;
  created_at?: string;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface LastSeen {
  seen_at: string;
  camera_id: string | null;
  camera_name: string | null;
  location: string | null;
  sighting_id: string;
  status: SightingStatus;
}

export interface Person {
  id: string;
  person_code: string;
  name: string;
  role: PersonRole;
  department: string | null;
  email: string | null;
  status: "active" | "inactive";
  consent_recorded_at: string | null;
  consent_reference: string | null;
  image_count: number;
  last_seen: LastSeen | null;
  created_at: string;
  updated_at: string;
}

export interface PersonImage {
  id: string;
  original_filename: string | null;
  width: number | null;
  height: number | null;
  status: string;
  engine: string | null;
  created_at: string;
  url: string;
}

export interface PersonBrief {
  id: string;
  person_code: string;
  name: string;
  role: PersonRole;
  department: string | null;
}

export interface Sighting {
  id: string;
  person: PersonBrief | null;
  camera_id: string | null;
  camera_name: string | null;
  location: string | null;
  source: string;
  status: SightingStatus;
  seen_at: string;
  last_seen_at: string;
  hit_count: number;
  confidence: number | null;
  engine: string | null;
  snapshot_url: string | null;
  track_id: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_note: string | null;
  bbox: Record<string, unknown> | null;
}

export interface Candidate {
  person_id: string;
  person_code?: string;
  name: string;
  confidence: number;
  image_url?: string | null;
}

export interface ReviewItem extends Sighting {
  candidates: Candidate[];
}

export interface TimelineItem {
  sighting_id: string;
  camera_id: string | null;
  camera_name: string | null;
  location: string | null;
  seen_at: string;
  last_seen_at: string;
  hit_count: number;
  confidence: number | null;
  status: SightingStatus;
  source: string;
  snapshot_url: string | null;
}

export interface Timeline {
  person: Person;
  items: TimelineItem[];
  total: number;
}

export interface Camera {
  id: string;
  camera_code: string;
  name: string;
  location: string;
  rtsp_url: string | null;
  kind: string;
  active: boolean;
  status: string;
  last_heartbeat_at: string | null;
  last_frame_at: string | null;
  last_error: string | null;
  fps: number | null;
  config: Record<string, unknown>;
}

export interface CameraStatus {
  id: string;
  name: string;
  location: string;
  status: string;
  last_heartbeat_at: string | null;
  fps: number | null;
  sightings_last_hour: number;
}

export interface Overview {
  persons: { total: number; students: number; teachers: number; active: number };
  cameras: { total: number; online: number; offline: number };
  sightings: { today: number; last_hour: number; identified_today: number; unknown_today: number };
  review_queue: number;
  top_cameras: { camera_id: string; name: string; count: number }[];
  hourly: { hour: string; count: number }[];
  engine: { name: string; ok: boolean };
}

export interface EnrollResult {
  filename: string;
  status: "enrolled" | "duplicate" | "failed";
  image_id?: string;
  reason?: string;
  possible_duplicate_identity?: { person_id: string; person_code: string; confidence: number };
}

export interface RecognizeResult {
  sighting_id: string;
  status: "identified" | "needs_review" | "unknown";
  display: string;
  confidence: number | null;
  person: PersonBrief | null;
  candidates: { person_id: string; name: string; confidence: number }[];
  bbox: { x: number; y: number; w: number; h: number } | null;
  camera_id: string | null;
  location: string | null;
  source: string;
  deduplicated: boolean;
  seen_at: string;
  faces_detected?: number;
}

export interface AuditEntry {
  id: string;
  ts: string;
  actor_username: string | null;
  actor_role: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  details: Record<string, unknown> | null;
  ip: string | null;
  request_id: string | null;
}

export interface PublicConfig {
  college_name: string;
  logo_url: string | null;
  match_threshold: number;
  unknown_threshold: number;
  engine: string;
}

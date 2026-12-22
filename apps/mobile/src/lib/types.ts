export type RecognizeStatus = "identified" | "needs_review" | "unknown";

export interface User {
  id: string;
  username: string;
  role: "admin" | "operator" | "viewer";
  full_name?: string | null;
  must_change_password?: boolean;
}

export interface Camera {
  id: string;
  camera_code?: string;
  name: string;
  location: string;
  active?: boolean;
  kind?: string;
}

export interface RecognizePerson {
  id: string;
  person_code: string;
  name: string;
  role: string;
  department?: string | null;
}

export interface RecognizeResult {
  sighting_id: string;
  status: RecognizeStatus;
  display: string;
  confidence: number;
  person: RecognizePerson | null;
  candidates?: { person_id: string; name: string; confidence: number }[];
  bbox?: { x: number; y: number; w: number; h: number };
  camera_id?: string | null;
  location?: string | null;
  source: string;
  deduplicated?: boolean;
  seen_at: string;
  faces_detected?: number;
}

export interface HistoryItem {
  result: RecognizeResult;
  at: string;
  placeLabel: string;
}

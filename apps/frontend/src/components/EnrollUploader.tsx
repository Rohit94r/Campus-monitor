"use client";
import { useEffect, useMemo, useState } from "react";
import { api, errorMessage } from "@/lib/api";
import type { EnrollResult } from "@/lib/types";
import { Badge, Button, ErrorBox } from "./ui";

const MAX_FILES = 5;

export default function EnrollUploader({ personId, remaining = MAX_FILES, onDone }: { personId: string; remaining?: number; onDone?: (results: EnrollResult[]) => void }) {
  const [files, setFiles] = useState<File[]>([]);
  const [results, setResults] = useState<EnrollResult[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const previews = useMemo(() => files.map((f) => URL.createObjectURL(f)), [files]);
  useEffect(() => () => previews.forEach((u) => URL.revokeObjectURL(u)), [previews]);

  const cap = Math.max(0, Math.min(MAX_FILES, remaining));

  function pick(list: FileList | null) {
    setResults(null);
    setError(null);
    const arr = Array.from(list || []);
    if (arr.length > cap) setError(`Only ${cap} more image(s) can be added (maximum ${MAX_FILES} per person). Extra files were ignored.`);
    setFiles(arr.slice(0, cap));
  }

  async function upload() {
    setBusy(true);
    setError(null);
    try {
      const form = new FormData();
      files.forEach((f) => form.append("files", f));
      const r = await api<{ results: EnrollResult[] }>(`/persons/${personId}/images`, { form });
      setResults(r.results);
      setFiles([]);
      onDone?.(r.results);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3">
      <ErrorBox message={error} />
      {cap === 0 ? (
        <p className="text-sm text-slate-600">This person already has the maximum of {MAX_FILES} images. Delete one to add another.</p>
      ) : (
        <>
          <label className="block text-sm font-medium text-slate-700">
            Enrollment photos (JPEG/PNG, one clear face each, up to {cap})
            <input
              type="file"
              multiple
              accept="image/jpeg,image/png"
              onChange={(e) => pick(e.target.files)}
              className="mt-1 block w-full text-sm file:mr-3 file:rounded-md file:border-0 file:bg-brand-100 file:px-3 file:py-2 file:text-brand-900"
            />
          </label>
          {files.length > 0 && (
            <ul className="flex flex-wrap gap-3">
              {files.map((f, i) => (
                <li key={f.name + i} className="w-24 text-center text-[11px] text-slate-600">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={previews[i]} alt={`Preview of ${f.name}`} className="h-24 w-24 rounded-md object-cover" />
                  <span className="block truncate" title={f.name}>{f.name}</span>
                </li>
              ))}
            </ul>
          )}
          <Button disabled={!files.length || busy} onClick={upload}>
            {busy ? "Enrolling..." : `Enroll ${files.length || ""} photo${files.length === 1 ? "" : "s"}`}
          </Button>
        </>
      )}
      {results && (
        <ul className="space-y-1 text-sm" aria-label="Enrollment results">
          {results.map((r, i) => (
            <li key={i} className="flex flex-wrap items-center gap-2">
              <Badge tone={r.status === "enrolled" ? "identified" : r.status === "duplicate" ? "needs_review" : "rejected"}>{r.status}</Badge>
              <span>{r.filename}</span>
              {r.reason && <span className="text-slate-600">{r.reason.replaceAll("_", " ").toLowerCase()}</span>}
              {r.possible_duplicate_identity && (
                <span className="text-amber-800">
                  looks like {r.possible_duplicate_identity.person_code} ({(r.possible_duplicate_identity.confidence * 100).toFixed(0)}%)
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

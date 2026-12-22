"use client";
import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import { fmtDateTime, localToIso, pct, timeAgo } from "@/lib/format";
import { useDebounced, useLoad } from "@/lib/hooks";
import type { Camera, Page, Sighting } from "@/lib/types";
import { Card, Empty, ErrorBox, Field, Pagination, Snapshot, Spinner, StatusBadge, inputCls } from "./ui";

const LIMIT = 25;

export function SightingRow({ s }: { s: Sighting }) {
  return (
    <tr className="border-t border-slate-100 align-middle">
      <td className="py-2 pr-3">
        <Snapshot sightingId={s.id} size={48} />
      </td>
      <td className="pr-3">
        {s.person ? (
          <Link className="font-medium text-brand-700 hover:underline" href={`/persons/${s.person.id}`}>
            {s.person.name}
          </Link>
        ) : (
          <span className="text-slate-600">Unknown person</span>
        )}
        <div className="text-xs text-slate-500">{s.person ? `${s.person.person_code} - ${s.person.role}` : "not matched"}</div>
      </td>
      <td className="pr-3">
        <div>{s.camera_name || "Mobile"}</div>
        <div className="text-xs text-slate-500">{s.location || "-"}</div>
      </td>
      <td className="pr-3 whitespace-nowrap">
        <div>{fmtDateTime(s.last_seen_at)}</div>
        <div className="text-xs text-slate-500">
          {timeAgo(s.last_seen_at)}
          {s.hit_count > 1 ? ` - ${s.hit_count} hits` : ""}
        </div>
      </td>
      <td className="pr-3">{pct(s.confidence)}</td>
      <td className="pr-3">
        <StatusBadge status={s.status} />
      </td>
      <td className="text-xs text-slate-600">{s.source === "mobile_camera" ? "mobile" : s.source === "cctv_rtsp" ? "cctv" : s.source}</td>
    </tr>
  );
}

export function SightingTable({ items }: { items: Sighting[] }) {
  if (!items.length) return <Empty>No sightings match the current filters.</Empty>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] text-left text-sm">
        <thead className="text-xs uppercase text-slate-500">
          <tr>
            <th className="pb-2 font-medium">Snapshot</th>
            <th className="font-medium">Person</th>
            <th className="font-medium">Camera / location</th>
            <th className="font-medium">Last seen</th>
            <th className="font-medium">Confidence</th>
            <th className="font-medium">Status</th>
            <th className="font-medium">Source</th>
          </tr>
        </thead>
        <tbody>
          {items.map((s) => (
            <SightingRow key={s.id} s={s} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Filterable sightings list. With `live`, polls every 4 s and sorts by newest activity. */
export default function SightingExplorer({ live = false }: { live?: boolean }) {
  const [q, setQ] = useState("");
  const [role, setRole] = useState("");
  const [cameraId, setCameraId] = useState("");
  const [status, setStatus] = useState("");
  const [source, setSource] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [minConf, setMinConf] = useState("");
  const [maxConf, setMaxConf] = useState("");
  const [offset, setOffset] = useState(0);
  const dq = useDebounced(q);

  const cams = useLoad(() => api<Camera[] | Page<Camera>>("/cameras").then((r) => (Array.isArray(r) ? r : r.items)), []);

  const key = [dq, role, cameraId, status, source, from, to, minConf, maxConf, offset];
  const { data, error, loading } = useLoad(
    () =>
      api<Page<Sighting>>("/sightings", {
        query: {
          q: dq,
          role,
          camera_id: cameraId,
          status,
          source,
          from: localToIso(from),
          to: localToIso(to),
          min_confidence: minConf ? Number(minConf) / 100 : undefined,
          max_confidence: maxConf ? Number(maxConf) / 100 : undefined,
          sort: "last_seen_at:desc",
          limit: LIMIT,
          offset: live ? 0 : offset,
        },
      }),
    key,
    live ? 4000 : undefined,
  );

  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setOffset(0);
  };

  return (
    <div className="space-y-4">
      <Card>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="Person name or ID">
            <input className={inputCls} value={q} onChange={(e) => reset(setQ)(e.target.value)} placeholder="e.g. Asha or S1001" />
          </Field>
          <Field label="Role">
            <select className={inputCls} value={role} onChange={(e) => reset(setRole)(e.target.value)}>
              <option value="">All</option>
              <option value="student">Student</option>
              <option value="teacher">Teacher</option>
            </select>
          </Field>
          <Field label="Camera">
            <select className={inputCls} value={cameraId} onChange={(e) => reset(setCameraId)(e.target.value)}>
              <option value="">All</option>
              {(cams.data || []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({c.location})
                </option>
              ))}
            </select>
          </Field>
          <Field label="Status">
            <select className={inputCls} value={status} onChange={(e) => reset(setStatus)(e.target.value)}>
              <option value="">All</option>
              <option value="identified">Identified</option>
              <option value="confirmed">Confirmed</option>
              <option value="needs_review">Needs review</option>
              <option value="unknown">Unknown</option>
              <option value="rejected">Rejected</option>
            </select>
          </Field>
          <Field label="Source">
            <select className={inputCls} value={source} onChange={(e) => reset(setSource)(e.target.value)}>
              <option value="">All</option>
              <option value="cctv_rtsp">CCTV / RTSP</option>
              <option value="mobile_camera">Mobile camera</option>
            </select>
          </Field>
          <Field label="From">
            <input type="datetime-local" className={inputCls} value={from} onChange={(e) => reset(setFrom)(e.target.value)} />
          </Field>
          <Field label="To">
            <input type="datetime-local" className={inputCls} value={to} onChange={(e) => reset(setTo)(e.target.value)} />
          </Field>
          <div className="grid grid-cols-2 gap-2">
            <Field label="Min conf. %">
              <input type="number" min={0} max={100} className={inputCls} value={minConf} onChange={(e) => reset(setMinConf)(e.target.value)} />
            </Field>
            <Field label="Max conf. %">
              <input type="number" min={0} max={100} className={inputCls} value={maxConf} onChange={(e) => reset(setMaxConf)(e.target.value)} />
            </Field>
          </div>
        </div>
      </Card>
      <Card
        title={live ? "Live feed" : "Results"}
        actions={live ? <span className="flex items-center gap-1 text-xs text-green-700"><span className="h-2 w-2 animate-pulse rounded-full bg-green-600" aria-hidden />updates every 4 s</span> : undefined}
      >
        <ErrorBox message={error} />
        {loading && !data ? <Spinner /> : <SightingTable items={data?.items || []} />}
        {!live && data && <Pagination total={data.total} limit={LIMIT} offset={offset} onChange={setOffset} />}
      </Card>
    </div>
  );
}

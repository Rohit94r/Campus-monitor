"use client";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import EnrollUploader from "@/components/EnrollUploader";
import PersonForm from "@/components/PersonForm";
import { Badge, Button, Card, Empty, ErrorBox, Field, Modal, PageHeader, Pagination, Snapshot, Spinner, StatusBadge, inputCls } from "@/components/ui";
import { api, apiUrl, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fmtDateTime, localToIso, pct, timeAgo } from "@/lib/format";
import { useLoad } from "@/lib/hooks";
import type { Camera, Person, PersonImage, Timeline } from "@/lib/types";

const LIMIT = 30;

export default function PersonProfile() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { can } = useAuth();
  const [editing, setEditing] = useState(false);
  const [enrolling, setEnrolling] = useState(false);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [cameraId, setCameraId] = useState("");
  const [includeReview, setIncludeReview] = useState(false);
  const [offset, setOffset] = useState(0);
  const [actionError, setActionError] = useState<string | null>(null);
  const [confirmErase, setConfirmErase] = useState(false);

  const person = useLoad(() => api<Person>(`/persons/${id}`), [id]);
  const images = useLoad(() => api<PersonImage[]>(`/persons/${id}/images`), [id]);
  const cams = useLoad(() => api<Camera[] | { items: Camera[] }>("/cameras").then((r) => (Array.isArray(r) ? r : r.items)), []);
  const tl = useLoad(
    () => api<Timeline>(`/persons/${id}/timeline`, { query: { from: localToIso(from), to: localToIso(to), camera_id: cameraId, include_review: includeReview ? "true" : undefined, limit: LIMIT, offset } }),
    [id, from, to, cameraId, includeReview, offset],
    15000,
  );

  const p = person.data;
  if (person.error) return <ErrorBox message={person.error} />;
  if (!p) return <Spinner />;

  async function deleteImage(imageId: string) {
    setActionError(null);
    try {
      await api(`/persons/${id}/images/${imageId}`, { method: "DELETE" });
      images.reload();
      person.reload();
    } catch (e) {
      setActionError(errorMessage(e));
    }
  }

  async function erase() {
    setActionError(null);
    try {
      await api(`/persons/${id}`, { method: "DELETE" });
      router.replace("/persons");
    } catch (e) {
      setActionError(errorMessage(e));
      setConfirmErase(false);
    }
  }

  return (
    <>
      <PageHeader
        title={p.name}
        subtitle={`${p.person_code} - ${p.role}${p.department ? ` - ${p.department}` : ""}`}
        actions={
          <>
            <Badge tone={p.status}>{p.status}</Badge>
            {can("operator") && <Button variant="secondary" onClick={() => setEditing(true)}>Edit</Button>}
            {can("admin") && <Button variant="danger" onClick={() => setConfirmErase(true)}>Erase person</Button>}
          </>
        }
      />
      <ErrorBox message={actionError} />
      <div className="grid gap-5 lg:grid-cols-3">
        <Card title="Last seen">
          {p.last_seen ? (
            <div className="flex gap-3">
              <Snapshot sightingId={p.last_seen.sighting_id} size={72} />
              <div className="text-sm">
                <div className="font-medium">{p.last_seen.camera_name || "Mobile"}</div>
                <div className="text-slate-600">{p.last_seen.location || "-"}</div>
                <div>{fmtDateTime(p.last_seen.seen_at)}</div>
                <div className="text-xs text-slate-500">{timeAgo(p.last_seen.seen_at)}</div>
              </div>
            </div>
          ) : (
            <p className="text-sm text-slate-500">Not seen yet.</p>
          )}
          <dl className="mt-4 grid grid-cols-2 gap-1 text-xs text-slate-600">
            <dt>Enrollment images</dt><dd className="text-right font-medium text-slate-900">{p.image_count}</dd>
            <dt>Consent recorded</dt><dd className="text-right font-medium text-slate-900">{p.consent_recorded_at ? fmtDateTime(p.consent_recorded_at) : "not recorded"}</dd>
            <dt>Consent reference</dt><dd className="text-right font-medium text-slate-900">{p.consent_reference || "-"}</dd>
            <dt>Email</dt><dd className="text-right font-medium text-slate-900">{p.email || "-"}</dd>
          </dl>
        </Card>
        <Card title={`Enrollment images (${p.image_count}/5)`} className="lg:col-span-2" actions={can("operator") ? <Button variant="secondary" onClick={() => setEnrolling(!enrolling)}>{enrolling ? "Close" : "Add photos"}</Button> : undefined}>
          {enrolling && (
            <div className="mb-4 rounded-md bg-slate-50 p-3">
              <EnrollUploader personId={id} remaining={5 - p.image_count} onDone={(rs) => { images.reload(); person.reload(); if (rs.every((r) => r.status === "enrolled")) setEnrolling(false); }} />
            </div>
          )}
          {!images.data?.length ? <Empty>No enrollment images yet. This person cannot be recognized until a photo is enrolled.</Empty> : (
            <ul className="flex flex-wrap gap-3">
              {images.data.map((im) => (
                <li key={im.id} className="w-28 text-xs text-slate-600">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={apiUrl(`/persons/${id}/images/${im.id}/file`)} alt={`Enrollment ${im.original_filename || ""}`} className="h-28 w-28 rounded-md object-cover" />
                  <div className="mt-1 truncate" title={im.original_filename || ""}>{im.original_filename || "image"}</div>
                  <div className="flex items-center justify-between">
                    <span>{im.status}</span>
                    {can("operator") && <button className="text-red-700 hover:underline" onClick={() => deleteImage(im.id)}>Delete</button>}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <Card title="Movement timeline" className="mt-5">
        <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="From"><input type="datetime-local" className={inputCls} value={from} onChange={(e) => { setFrom(e.target.value); setOffset(0); }} /></Field>
          <Field label="To"><input type="datetime-local" className={inputCls} value={to} onChange={(e) => { setTo(e.target.value); setOffset(0); }} /></Field>
          <Field label="Camera">
            <select className={inputCls} value={cameraId} onChange={(e) => { setCameraId(e.target.value); setOffset(0); }}>
              <option value="">All cameras</option>
              {(cams.data || []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </Field>
          <label className="flex items-end gap-2 pb-2 text-sm"><input type="checkbox" checked={includeReview} onChange={(e) => { setIncludeReview(e.target.checked); setOffset(0); }} />Include unconfirmed (needs review)</label>
        </div>
        <ErrorBox message={tl.error} />
        {tl.loading && !tl.data ? <Spinner /> : !tl.data?.items.length ? <Empty>No movement recorded for the selected period.</Empty> : (
          <ol className="relative ml-3 space-y-4 border-l-2 border-brand-100 pl-6">
            {tl.data.items.map((it) => (
              <li key={it.sighting_id} className="relative">
                <span className="absolute -left-[31px] top-3 h-3 w-3 rounded-full border-2 border-white bg-brand-600" aria-hidden />
                <div className="flex gap-3 rounded-md border border-slate-100 bg-slate-50 p-3">
                  <Snapshot sightingId={it.sighting_id} size={56} />
                  <div className="text-sm">
                    <div className="font-medium">{it.camera_name || "Mobile capture"} <span className="font-normal text-slate-600">- {it.location || "-"}</span></div>
                    <div>{fmtDateTime(it.seen_at)}{it.last_seen_at !== it.seen_at ? ` until ${fmtDateTime(it.last_seen_at)}` : ""}</div>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-600">
                      <StatusBadge status={it.status} /><span>confidence {pct(it.confidence)}</span><span>{it.hit_count} hit{it.hit_count === 1 ? "" : "s"}</span><span>{it.source === "mobile_camera" ? "mobile" : "cctv"}</span>
                    </div>
                  </div>
                </div>
              </li>
            ))}
          </ol>
        )}
        {tl.data && <Pagination total={tl.data.total} limit={LIMIT} offset={offset} onChange={setOffset} />}
      </Card>

      {editing && (
        <Modal title="Edit person" onClose={() => setEditing(false)}>
          <PersonForm person={p} onCancel={() => setEditing(false)} onSaved={() => { setEditing(false); person.reload(); }} />
        </Modal>
      )}
      {confirmErase && (
        <Modal title="Erase person permanently?" onClose={() => setConfirmErase(false)}>
          <p className="mb-4 text-sm text-slate-700">
            This deletes {p.name}&apos;s record, enrollment images, face embeddings, snapshots and sighting history. It cannot be undone. The action is audit-logged.
          </p>
          <div className="flex gap-2"><Button variant="danger" onClick={erase}>Erase permanently</Button><Button variant="secondary" onClick={() => setConfirmErase(false)}>Cancel</Button></div>
        </Modal>
      )}
    </>
  );
}

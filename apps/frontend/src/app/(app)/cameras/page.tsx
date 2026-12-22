"use client";
import { useState, type FormEvent } from "react";
import { Badge, Button, Card, Empty, ErrorBox, Field, Modal, PageHeader, Spinner, inputCls } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { timeAgo } from "@/lib/format";
import { useLoad } from "@/lib/hooks";
import type { Camera as BaseCamera, CameraStatus } from "@/lib/types";

type Camera = BaseCamera & { zone?: string; unknown_policy?: string };
const ZONES = ["gate", "entrance", "corridor", "classroom", "common", "perimeter", "other"];

function CameraForm({ camera, onSaved, onCancel }: { camera?: Camera; onSaved: () => void; onCancel: () => void }) {
  const { can } = useAuth();
  const [code, setCode] = useState(camera?.camera_code || "");
  const [name, setName] = useState(camera?.name || "");
  const [location, setLocation] = useState(camera?.location || "");
  const [url, setUrl] = useState("");
  const [kind, setKind] = useState(camera?.kind || "cctv");
  const [zone, setZone] = useState(camera?.zone || "other");
  const [policy, setPolicy] = useState(camera?.unknown_policy || "store");
  const [active, setActive] = useState(camera?.active ?? true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    // rtsp_url is masked in listings; only send it when the admin typed a new one.
    const body: Record<string, unknown> = { name: name.trim(), location: location.trim(), kind, active, ...(can("admin") ? { zone, unknown_policy: policy } : {}), ...(url.trim() ? { rtsp_url: url.trim() } : {}) };
    try {
      if (camera) await api(`/cameras/${camera.id}`, { method: "PATCH", json: body });
      else await api("/cameras", { json: { camera_code: code.trim(), ...body } });
      onSaved();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      <ErrorBox message={error} />
      {!camera && <Field label="Camera ID (e.g. cam-lib-01)"><input className={inputCls} required value={code} onChange={(e) => setCode(e.target.value)} /></Field>}
      <Field label="Name"><input className={inputCls} required value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="Location"><input className={inputCls} required value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Library entrance" /></Field>
      <Field label="Stream URL" hint={camera ? `Current: ${camera.rtsp_url || "none"}. Leave blank to keep it.` : "rtsp://..., http(s) MJPEG, or a mock video path under /data/mock-videos."}>
        <input className={inputCls} value={url} onChange={(e) => setUrl(e.target.value)} autoComplete="off" />
      </Field>
      <Field label="Kind">
        <select className={inputCls} value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="cctv">CCTV / RTSP / video file</option><option value="mobile">Mobile</option>
        </select>
      </Field>
      <Field label="Zone" hint={can("admin") ? "Where this camera is installed." : "Only admins can change the zone."}>
        <select className={inputCls} value={zone} disabled={!can("admin")} onChange={(e) => setZone(e.target.value)}>
          {ZONES.map((z) => <option key={z} value={z}>{z}</option>)}
        </select>
      </Field>
      <Field label="Unknown faces" hint="Discard unknown faces - recommended for perimeter cameras. Unknown and needs-review faces are dropped immediately: no snapshot, no sighting, no record. Enrolled people are still logged.">
        <select className={inputCls} value={policy} disabled={!can("admin")} onChange={(e) => setPolicy(e.target.value)}>
          <option value="store">Store unknown faces for review (default)</option><option value="discard">Discard unknown faces (perimeter cameras)</option>
        </select>
      </Field>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />Active (worker ingests this stream)</label>
      <div className="flex gap-2"><Button type="submit" disabled={busy}>{busy ? "Saving..." : "Save"}</Button><Button variant="secondary" onClick={onCancel}>Cancel</Button></div>
    </form>
  );
}

export default function CamerasPage() {
  const { can } = useAuth();
  const [editing, setEditing] = useState<Camera | "new" | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const cams = useLoad(() => api<Camera[] | { items: Camera[] }>("/cameras").then((r) => (Array.isArray(r) ? r : r.items)), [], 10000);
  const status = useLoad(() => api<CameraStatus[]>("/cameras/status"), [], 10000);
  const st = new Map((status.data || []).map((s) => [s.id, s]));

  async function remove(c: Camera) {
    if (!window.confirm(`Delete camera "${c.name}"? Past sightings keep their location text.`)) return;
    try {
      await api(`/cameras/${c.id}`, { method: "DELETE" });
      cams.reload();
    } catch (e) {
      setErr(errorMessage(e));
    }
  }

  async function toggle(c: Camera) {
    try {
      await api(`/cameras/${c.id}`, { method: "PATCH", json: { active: !c.active } });
      cams.reload();
    } catch (e) {
      setErr(errorMessage(e));
    }
  }

  return (
    <>
      <PageHeader title="Cameras" subtitle="Stream status updates from the worker heartbeat." actions={can("operator") ? <Button onClick={() => setEditing("new")}>Add camera</Button> : undefined} />
      <ErrorBox message={cams.error || err} />
      <Card>
        {cams.loading && !cams.data ? <Spinner /> : !cams.data?.length ? <Empty>No cameras yet.</Empty> : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] text-left text-sm">
              <thead className="text-xs uppercase text-slate-500"><tr><th className="pb-2 font-medium">Camera</th><th className="font-medium">Location</th><th className="font-medium">Zone</th><th className="font-medium">Status</th><th className="font-medium">Heartbeat</th><th className="font-medium">FPS</th><th className="font-medium">Sightings / h</th><th className="font-medium">Last error</th><th /></tr></thead>
              <tbody>
                {cams.data.map((c) => (
                  <tr key={c.id} className="border-t border-slate-100 align-top">
                    <td className="py-2 pr-3"><div className="font-medium">{c.name}</div><div className="font-mono text-xs text-slate-500">{c.camera_code}</div>{can("admin") && c.rtsp_url && <div className="max-w-56 truncate text-xs text-slate-500" title={c.rtsp_url}>{c.rtsp_url}</div>}</td>
                    <td className="pr-3">{c.location}</td>
                    <td className="pr-3 text-xs">{c.zone || "other"}{c.unknown_policy === "discard" && <div><Badge tone="inactive">discards unknowns</Badge></div>}</td>
                    <td className="pr-3">{c.active ? <Badge tone={c.status}>{c.status}</Badge> : <Badge tone="inactive">disabled</Badge>}</td>
                    <td className="pr-3">{timeAgo(c.last_heartbeat_at)}</td>
                    <td className="pr-3">{c.fps ? c.fps.toFixed(1) : "-"}</td>
                    <td className="pr-3">{st.get(c.id)?.sightings_last_hour ?? "-"}</td>
                    <td className="max-w-48 truncate pr-3 text-xs text-red-800" title={c.last_error || ""}>{c.last_error || ""}</td>
                    <td className="whitespace-nowrap text-right">
                      {can("operator") && <><Button variant="ghost" onClick={() => setEditing(c)}>Edit</Button><Button variant="ghost" onClick={() => toggle(c)}>{c.active ? "Disable" : "Enable"}</Button></>}
                      {can("admin") && <Button variant="ghost" className="text-red-700" onClick={() => remove(c)}>Delete</Button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {editing && (
        <Modal title={editing === "new" ? "Add camera" : "Edit camera"} onClose={() => setEditing(null)}>
          <CameraForm camera={editing === "new" ? undefined : editing} onCancel={() => setEditing(null)} onSaved={() => { setEditing(null); cams.reload(); }} />
        </Modal>
      )}
    </>
  );
}

"use client";
import Link from "next/link";
import { SightingTable } from "@/components/SightingExplorer";
import { Badge, Card, ErrorBox, PageHeader, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtTime, timeAgo } from "@/lib/format";
import { useLoad } from "@/lib/hooks";
import type { CameraStatus, Overview, Page, Sighting } from "@/lib/types";

function Stat({ label, value, tone, href }: { label: string; value: number | string; tone?: string; href?: string }) {
  const inner = (
    <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
      <div className={`text-2xl font-semibold ${tone || "text-slate-900"}`}>{value}</div>
      <div className="mt-1 text-xs text-slate-600">{label}</div>
    </div>
  );
  return href ? <Link href={href}>{inner}</Link> : inner;
}

export default function OverviewPage() {
  const ov = useLoad(() => api<Overview>("/stats/overview"), [], 10000);
  const recent = useLoad(() => api<Page<Sighting>>("/sightings", { query: { sort: "last_seen_at:desc", limit: 8 } }), [], 5000);
  const cams = useLoad(() => api<CameraStatus[]>("/cameras/status"), [], 10000);
  const o = ov.data;
  const maxHour = Math.max(1, ...(o?.hourly || []).map((h) => h.count));

  return (
    <>
      <PageHeader title="Overview" subtitle="Today's recognition activity across all cameras." />
      <ErrorBox message={ov.error} />
      {!o ? (
        <Spinner />
      ) : (
        <div className="space-y-5">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
            <Stat label="Sightings today" value={o.sightings.today} href="/sightings" />
            <Stat label="Identified today" value={o.sightings.identified_today} tone="text-green-700" />
            <Stat label="Unknown today" value={o.sightings.unknown_today} />
            <Stat label="Needs review" value={o.review_queue} tone={o.review_queue ? "text-amber-700" : undefined} href="/review" />
            <Stat label={`Cameras online (of ${o.cameras.online + o.cameras.offline} monitored)`} value={o.cameras.online} tone="text-brand-700" href="/cameras" />
          </div>
          <div className="grid gap-5 lg:grid-cols-3">
            <Card title="Sightings, last 24 hours" className="lg:col-span-2">
              {o.hourly.length === 0 ? (
                <p className="text-sm text-slate-500">No data yet.</p>
              ) : (
                <div className="flex h-32 items-end gap-1" role="img" aria-label="Hourly sighting counts">
                  {o.hourly.map((h) => (
                    <div key={h.hour} className="flex h-full flex-1 flex-col items-center justify-end" title={`${fmtTime(h.hour)}: ${h.count}`}>
                      <div className="w-full rounded-t bg-brand-600" style={{ height: `${(h.count / maxHour) * 100}%`, minHeight: h.count ? 2 : 0 }} />
                    </div>
                  ))}
                </div>
              )}
              <p className="mt-2 text-xs text-slate-500">
                {o.sightings.last_hour} in the last hour. Engine: <Badge tone={o.engine.ok ? "online" : "error"}>{o.engine.name} {o.engine.ok ? "ok" : "down"}</Badge>
              </p>
            </Card>
            <Card title="Enrolled people">
              <dl className="grid grid-cols-2 gap-2 text-sm">
                <dt className="text-slate-600">Total</dt><dd className="text-right font-medium">{o.persons.total}</dd>
                <dt className="text-slate-600">Students</dt><dd className="text-right font-medium">{o.persons.students}</dd>
                <dt className="text-slate-600">Teachers</dt><dd className="text-right font-medium">{o.persons.teachers}</dd>
                <dt className="text-slate-600">Active</dt><dd className="text-right font-medium">{o.persons.active}</dd>
              </dl>
              <h3 className="mt-4 text-xs font-semibold uppercase text-slate-500">Busiest cameras</h3>
              <ul className="mt-1 space-y-1 text-sm">
                {o.top_cameras.length === 0 && <li className="text-slate-500">No activity yet.</li>}
                {o.top_cameras.map((c) => (
                  <li key={c.camera_id} className="flex justify-between"><span>{c.name}</span><span className="font-medium">{c.count}</span></li>
                ))}
              </ul>
            </Card>
          </div>
        </div>
      )}
      <div className="mt-5 grid gap-5 lg:grid-cols-3">
        <Card title="Recent sightings" className="lg:col-span-2" actions={<Link className="text-xs text-brand-700 hover:underline" href="/live">Open live feed</Link>}>
          <ErrorBox message={recent.error} />
          <div className="overflow-x-auto"><SightingTable items={recent.data?.items || []} /></div>
        </Card>
        <Card title="Camera status">
          <ErrorBox message={cams.error} />
          <ul className="space-y-2 text-sm">
            {(cams.data || []).length === 0 && <li className="text-slate-500">No cameras configured.</li>}
            {(cams.data || []).map((c) => (
              <li key={c.id} className="flex items-center justify-between gap-2">
                <div>
                  <div className="font-medium">{c.name}</div>
                  <div className="text-xs text-slate-500">{c.location} - heartbeat {timeAgo(c.last_heartbeat_at)}</div>
                </div>
                <Badge tone={c.status}>{c.status}</Badge>
              </li>
            ))}
          </ul>
        </Card>
      </div>
    </>
  );
}

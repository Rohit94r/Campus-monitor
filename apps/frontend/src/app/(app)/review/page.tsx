"use client";
import Link from "next/link";
import { useState } from "react";
import { Button, Card, Empty, ErrorBox, Notice, PageHeader, Pagination, Snapshot, Spinner, StatusBadge, inputCls } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fmtDateTime, pct } from "@/lib/format";
import { useDebounced, useLoad } from "@/lib/hooks";
import type { Page, Person, ReviewItem } from "@/lib/types";

const LIMIT = 10;

function ReviewCard({ item, onDone }: { item: ReviewItem; onDone: (msg: string) => void }) {
  const [note, setNote] = useState("");
  const [q, setQ] = useState("");
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const dq = useDebounced(q);
  const search = useLoad(() => (picking && dq.length >= 2 ? api<Page<Person>>("/persons", { query: { q: dq, status: "active", limit: 6 } }) : Promise.resolve(null)), [picking, dq]);
  const top = item.candidates[0];

  async function act(action: "confirm" | "reassign" | "reject", personId?: string) {
    setBusy(true);
    setError(null);
    try {
      await api(`/review/${item.id}/${action}`, { json: { note: note.trim() || undefined, ...(personId ? { person_id: personId } : {}) } });
      onDone(action === "reject" ? "Sighting rejected." : action === "confirm" ? "Match confirmed." : "Sighting reassigned.");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <div className="flex flex-col gap-4 sm:flex-row">
        <Snapshot sightingId={item.id} size={112} />
        <div className="min-w-0 flex-1 space-y-2 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={item.status} />
            <span>{item.camera_name || "Mobile"} - {item.location || "-"}</span>
            <span className="text-slate-500">{fmtDateTime(item.seen_at)}</span>
          </div>
          <div>Best confidence: <strong>{pct(item.confidence)}</strong></div>
          {item.candidates.length > 0 ? (
            <div>
              <div className="text-xs font-semibold uppercase text-slate-500">Candidates</div>
              <ul className="mt-1 space-y-1">
                {item.candidates.map((c) => (
                  <li key={c.person_id} className="flex flex-wrap items-center gap-2">
                    <Link className="text-brand-700 hover:underline" href={`/persons/${c.person_id}`}>{c.name}</Link>
                    <span className="text-xs text-slate-500">{pct(c.confidence)}</span>
                    <Button variant="secondary" disabled={busy} onClick={() => act("reassign", c.person_id)}>Assign to this person</Button>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="text-slate-600">No candidate above the unknown threshold.</p>
          )}
          <ErrorBox message={error} />
          <input className={inputCls} placeholder="Optional note for the audit trail" value={note} onChange={(e) => setNote(e.target.value)} aria-label="Review note" />
          <div className="flex flex-wrap gap-2">
            {item.status === "needs_review" && top && <Button disabled={busy} onClick={() => act("confirm")}>Confirm {top.name}</Button>}
            <Button variant="secondary" disabled={busy} onClick={() => setPicking(!picking)}>Reassign to someone else</Button>
            <Button variant="danger" disabled={busy} onClick={() => act("reject")}>Reject (not a match / not a face)</Button>
          </div>
          {picking && (
            <div className="rounded-md bg-slate-50 p-3">
              <input className={inputCls} placeholder="Search person by name or ID" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search person" />
              <ul className="mt-2 space-y-1">
                {(search.data?.items || []).map((p) => (
                  <li key={p.id} className="flex items-center justify-between gap-2">
                    <span>{p.name} <span className="text-xs text-slate-500">{p.person_code}</span></span>
                    <Button disabled={busy} onClick={() => act("reassign", p.id)}>Assign</Button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}

export default function ReviewPage() {
  const { can } = useAuth();
  const [status, setStatus] = useState("needs_review,unknown");
  const [offset, setOffset] = useState(0);
  const [msg, setMsg] = useState<string | null>(null);
  const { data, error, loading, reload } = useLoad(() => api<Page<ReviewItem>>("/review", { query: { status, limit: LIMIT, offset } }), [status, offset], can("operator") ? 10000 : undefined, can("operator"));

  if (!can("operator")) return <p className="text-sm text-slate-600">Operator or admin role required.</p>;
  return (
    <>
      <PageHeader
        title="Review queue"
        subtitle="Low-confidence matches and unknown faces. Confirm, reassign or reject; each decision is audit-logged."
        actions={
          <select aria-label="Queue filter" className={inputCls} value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
            <option value="needs_review,unknown">Needs review + unknown</option>
            <option value="needs_review">Needs review only</option>
            <option value="unknown">Unknown only</option>
          </select>
        }
      />
      {msg && <Notice>{msg}</Notice>}
      <ErrorBox message={error} />
      {loading && !data ? <Spinner /> : !data?.items.length ? (
        <Card><Empty>The review queue is empty.</Empty></Card>
      ) : (
        <div className="space-y-4">
          {data.items.map((it) => (
            <ReviewCard key={it.id} item={it} onDone={(m) => { setMsg(m); reload(); }} />
          ))}
        </div>
      )}
      {data && <Pagination total={data.total} limit={LIMIT} offset={offset} onChange={setOffset} />}
    </>
  );
}

"use client";
import { useState } from "react";
import { Card, Empty, ErrorBox, Field, PageHeader, Pagination, Spinner, inputCls } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fmtDateTime, localToIso } from "@/lib/format";
import { useDebounced, useLoad } from "@/lib/hooks";
import type { AuditEntry, Page } from "@/lib/types";

const LIMIT = 50;

export default function AuditPage() {
  const { can } = useAuth();
  const [actor, setActor] = useState("");
  const [action, setAction] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [offset, setOffset] = useState(0);
  const [openId, setOpenId] = useState<string | null>(null);
  const dActor = useDebounced(actor);
  const dAction = useDebounced(action);
  const { data, error, loading } = useLoad(
    () => (can("admin") ? api<Page<AuditEntry>>("/audit", { query: { actor: dActor, action: dAction, from: localToIso(from), to: localToIso(to), limit: LIMIT, offset } }) : Promise.resolve(null)),
    [dActor, dAction, from, to, offset, can("admin")],
    undefined,
    can("admin"),
  );

  if (!can("admin")) return <p className="text-sm text-slate-600">Administrator role required.</p>;
  return (
    <>
      <PageHeader title="Audit log" subtitle="Who did what and when. Entries never contain images or embeddings." />
      <Card>
        <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="Actor"><input className={inputCls} value={actor} onChange={(e) => { setActor(e.target.value); setOffset(0); }} /></Field>
          <Field label="Action" hint="e.g. review.confirm, person.create"><input className={inputCls} value={action} onChange={(e) => { setAction(e.target.value); setOffset(0); }} /></Field>
          <Field label="From"><input type="datetime-local" className={inputCls} value={from} onChange={(e) => { setFrom(e.target.value); setOffset(0); }} /></Field>
          <Field label="To"><input type="datetime-local" className={inputCls} value={to} onChange={(e) => { setTo(e.target.value); setOffset(0); }} /></Field>
        </div>
        <ErrorBox message={error} />
        {loading && !data ? <Spinner /> : !data?.items.length ? <Empty>No audit entries match.</Empty> : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] text-left text-sm">
              <thead className="text-xs uppercase text-slate-500"><tr><th className="pb-2 font-medium">Time</th><th className="font-medium">Actor</th><th className="font-medium">Action</th><th className="font-medium">Target</th><th className="font-medium">Details</th><th className="font-medium">IP</th></tr></thead>
              <tbody>
                {data.items.map((a) => (
                  <tr key={a.id} className="border-t border-slate-100 align-top">
                    <td className="whitespace-nowrap py-2 pr-3">{fmtDateTime(a.ts)}</td>
                    <td className="pr-3">{a.actor_username || "system"}<div className="text-xs text-slate-500">{a.actor_role}</div></td>
                    <td className="pr-3 font-mono text-xs">{a.action}</td>
                    <td className="pr-3 text-xs">{a.target_type}{a.target_id ? `: ${a.target_id.slice(0, 8)}` : ""}</td>
                    <td className="max-w-64 pr-3 font-mono text-xs text-slate-600">
                      {a.details ? (
                        <button type="button" className="block w-full text-left" aria-expanded={openId === a.id} onClick={() => setOpenId(openId === a.id ? null : a.id)}>
                          {openId === a.id ? <pre className="whitespace-pre-wrap break-all">{JSON.stringify(a.details, null, 2)}</pre> : <span className="block truncate">{JSON.stringify(a.details)}</span>}
                          <span className="text-brand-700">{openId === a.id ? "collapse" : "expand"}</span>
                        </button>
                      ) : null}
                    </td>
                    <td className="text-xs">{a.ip}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && <Pagination total={data.total} limit={LIMIT} offset={offset} onChange={setOffset} />}
      </Card>
    </>
  );
}

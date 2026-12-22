"use client";
import Link from "next/link";
import { useState } from "react";
import { Badge, Button, Card, Empty, ErrorBox, Field, PageHeader, Pagination, Spinner, inputCls } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fmtDateTime } from "@/lib/format";
import { useDebounced, useLoad } from "@/lib/hooks";
import type { Page, Person } from "@/lib/types";

const LIMIT = 25;

export default function PersonsPage() {
  const { can } = useAuth();
  const [q, setQ] = useState("");
  const [role, setRole] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const dq = useDebounced(q);
  const { data, error, loading } = useLoad(
    () => api<Page<Person>>("/persons", { query: { q: dq, role, status, limit: LIMIT, offset } }),
    [dq, role, status, offset],
  );

  return (
    <>
      <PageHeader
        title="Persons"
        subtitle="Search enrolled students and teachers. Open a profile for last-seen location and movement timeline."
        actions={can("operator") ? <Link href="/persons/new"><Button>Add person</Button></Link> : undefined}
      />
      <Card>
        <div className="mb-4 grid gap-3 sm:grid-cols-3">
          <Field label="Search by name or ID">
            <input className={inputCls} value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
          </Field>
          <Field label="Role">
            <select className={inputCls} value={role} onChange={(e) => { setRole(e.target.value); setOffset(0); }}>
              <option value="">All</option><option value="student">Student</option><option value="teacher">Teacher</option>
            </select>
          </Field>
          <Field label="Status">
            <select className={inputCls} value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
              <option value="">All</option><option value="active">Active</option><option value="inactive">Inactive</option>
            </select>
          </Field>
        </div>
        <ErrorBox message={error} />
        {loading && !data ? <Spinner /> : !data?.items.length ? (
          <Empty>No persons found. {can("operator") ? "Use Add person or the bulk import on the Enrollment page." : ""}</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[680px] text-left text-sm">
              <thead className="text-xs uppercase text-slate-500">
                <tr><th className="pb-2 font-medium">ID</th><th className="font-medium">Name</th><th className="font-medium">Role</th><th className="font-medium">Department</th><th className="font-medium">Images</th><th className="font-medium">Last seen</th><th className="font-medium">Status</th></tr>
              </thead>
              <tbody>
                {data.items.map((p) => (
                  <tr key={p.id} className="border-t border-slate-100">
                    <td className="py-2 pr-3 font-mono text-xs">{p.person_code}</td>
                    <td className="pr-3"><Link className="font-medium text-brand-700 hover:underline" href={`/persons/${p.id}`}>{p.name}</Link></td>
                    <td className="pr-3 capitalize">{p.role}</td>
                    <td className="pr-3">{p.department || "-"}</td>
                    <td className="pr-3">{p.image_count}</td>
                    <td className="pr-3">{p.last_seen ? <><div>{p.last_seen.camera_name || p.last_seen.location || "-"}</div><div className="text-xs text-slate-500">{fmtDateTime(p.last_seen.seen_at)}</div></> : <span className="text-slate-500">never</span>}</td>
                    <td><Badge tone={p.status}>{p.status}</Badge></td>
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

"use client";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import EnrollUploader from "@/components/EnrollUploader";
import { Button, Card, ErrorBox, Field, Notice, PageHeader, inputCls } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Person } from "@/lib/types";

interface BulkReport {
  persons_created?: number;
  persons_existing?: number;
  images_enrolled?: number;
  images_duplicate?: number;
  images_failed?: { path: string; reason: string }[];
  job_id?: string;
  [k: string]: unknown;
}

function QuickEnroll() {
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState("student");
  const [dept, setDept] = useState("");
  const [consent, setConsent] = useState(false);
  const [person, setPerson] = useState<Person | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function create(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setPerson(
        await api<Person>("/persons", {
          json: { person_code: code.trim(), name: name.trim(), role, department: dept.trim() || null, ...(consent ? { consent_recorded_at: new Date().toISOString() } : {}) },
        }),
      );
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  if (person)
    return (
      <div className="space-y-3">
        <Notice>
          Created <strong>{person.name}</strong> ({person.person_code}). Now add photos.
        </Notice>
        <EnrollUploader personId={person.id} />
        <div className="flex gap-2">
          <Link href={`/persons/${person.id}`}><Button variant="secondary">Open profile</Button></Link>
          <Button variant="ghost" onClick={() => { setPerson(null); setCode(""); setName(""); setDept(""); setConsent(false); }}>Enroll another person</Button>
        </div>
      </div>
    );

  return (
    <form onSubmit={create} className="space-y-3">
      <ErrorBox message={error} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Person ID"><input className={inputCls} required value={code} onChange={(e) => setCode(e.target.value)} /></Field>
        <Field label="Full name"><input className={inputCls} required value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Role"><select className={inputCls} value={role} onChange={(e) => setRole(e.target.value)}><option value="student">Student</option><option value="teacher">Teacher</option></select></Field>
        <Field label="Department"><input className={inputCls} value={dept} onChange={(e) => setDept(e.target.value)} /></Field>
      </div>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />Consent obtained and recorded</label>
      <Button type="submit" disabled={busy}>{busy ? "Creating..." : "Create and add photos"}</Button>
    </form>
  );
}

function BulkImport() {
  const [rootPath, setRootPath] = useState("/enrollment");
  const [strict, setStrict] = useState(false);
  const [archive, setArchive] = useState<File | null>(null);
  const [report, setReport] = useState<BulkReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(fromArchive: boolean) {
    setBusy(true);
    setError(null);
    setReport(null);
    try {
      if (fromArchive && archive) {
        const form = new FormData();
        form.append("archive", archive);
        form.append("strict", String(strict));
        setReport(await api<BulkReport>("/enrollment/bulk", { form }));
      } else {
        setReport(await api<BulkReport>("/enrollment/bulk", { json: { root_path: rootPath, strict } }));
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-600">
        Expected layout: <code>students/&lt;id_name&gt;/*.jpg</code> and <code>teachers/&lt;id_name&gt;/*.jpg</code>. Re-running is safe: existing people and identical images are skipped.
      </p>
      <ErrorBox message={error} />
      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-2 rounded-md border border-slate-200 p-3">
          <Field label="Server folder" hint="Must be inside the server's enrollment root.">
            <input className={inputCls} value={rootPath} onChange={(e) => setRootPath(e.target.value)} />
          </Field>
          <Button disabled={busy || !rootPath} onClick={() => run(false)}>{busy ? "Importing..." : "Import from server folder"}</Button>
        </div>
        <div className="space-y-2 rounded-md border border-slate-200 p-3">
          <Field label="Or upload a .zip" hint="Same students/ and teachers/ layout.">
            <input type="file" accept=".zip,application/zip" onChange={(e) => setArchive(e.target.files?.[0] || null)} className="block w-full text-sm" />
          </Field>
          <Button disabled={busy || !archive} onClick={() => run(true)}>{busy ? "Importing..." : "Upload and import"}</Button>
        </div>
      </div>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={strict} onChange={(e) => setStrict(e.target.checked)} />Strict: skip faces that match a different enrolled person</label>
      {report && (
        <div role="status" className="rounded-md border border-slate-200 bg-slate-50 p-3 text-sm">
          {report.job_id ? (
            <p>Import queued as job {report.job_id}.</p>
          ) : (
            <>
              <p className="font-medium">Import report</p>
              <ul className="mt-1 list-disc pl-5">
                <li>People created: {report.persons_created ?? 0}</li>
                <li>People already existing: {report.persons_existing ?? 0}</li>
                <li>Images enrolled: {report.images_enrolled ?? 0}</li>
                <li>Duplicate images skipped: {report.images_duplicate ?? 0}</li>
                <li>Images failed: {report.images_failed?.length ?? 0}</li>
              </ul>
              {!!report.images_failed?.length && (
                <ul className="mt-2 max-h-48 overflow-auto text-xs text-red-800">
                  {report.images_failed.map((f, i) => <li key={i}>{f.path}: {f.reason}</li>)}
                </ul>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}

export default function EnrollmentPage() {
  const { can } = useAuth();
  if (!can("operator")) return <p className="text-sm text-slate-600">Operator or admin role required.</p>;
  return (
    <>
      <PageHeader title="Enrollment" subtitle="Enroll people from their original photos (1-5 clear, front-facing images each). Only enroll people who have consented." />
      <div className="grid gap-5 xl:grid-cols-2">
        <Card title="Enroll one person"><QuickEnroll /></Card>
        <Card title="Bulk import (admin)">
          {can("admin") ? <BulkImport /> : <p className="text-sm text-slate-600">Bulk import is restricted to administrators.</p>}
        </Card>
      </div>
    </>
  );
}

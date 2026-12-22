"use client";
import { useState, type FormEvent } from "react";
import { api, errorMessage } from "@/lib/api";
import type { Person } from "@/lib/types";
import { Button, ErrorBox, Field, inputCls } from "./ui";

export default function PersonForm({ person, onSaved, onCancel }: { person?: Person; onSaved: (p: Person) => void; onCancel?: () => void }) {
  const [code, setCode] = useState(person?.person_code || "");
  const [name, setName] = useState(person?.name || "");
  const [role, setRole] = useState(person?.role || "student");
  const [dept, setDept] = useState(person?.department || "");
  const [email, setEmail] = useState(person?.email || "");
  const [status, setStatus] = useState(person?.status || "active");
  const [consentRef, setConsentRef] = useState(person?.consent_reference || "");
  const [consent, setConsent] = useState(!!person?.consent_recorded_at);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const body = {
      person_code: code.trim(),
      name: name.trim(),
      role,
      department: dept.trim() || null,
      email: email.trim() || null,
      consent_reference: consentRef.trim() || null,
      ...(consent && !person?.consent_recorded_at ? { consent_recorded_at: new Date().toISOString() } : {}),
      ...(person ? { status } : {}),
    };
    try {
      const saved = person
        ? await api<Person>(`/persons/${person.id}`, { method: "PATCH", json: body })
        : await api<Person>("/persons", { json: body });
      onSaved(saved);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      <ErrorBox message={error} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Person ID (e.g. S1001)">
          <input className={inputCls} required maxLength={64} value={code} onChange={(e) => setCode(e.target.value)} />
        </Field>
        <Field label="Full name">
          <input className={inputCls} required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Role">
          <select className={inputCls} value={role} onChange={(e) => setRole(e.target.value as "student" | "teacher")}>
            <option value="student">Student</option>
            <option value="teacher">Teacher</option>
          </select>
        </Field>
        <Field label="Department">
          <input className={inputCls} value={dept} onChange={(e) => setDept(e.target.value)} />
        </Field>
        <Field label="Email (optional)">
          <input className={inputCls} type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
        </Field>
        <Field label="Consent reference" hint="Form or record number proving consent.">
          <input className={inputCls} value={consentRef} onChange={(e) => setConsentRef(e.target.value)} />
        </Field>
        {person && (
          <Field label="Status" hint="Inactive people are excluded from matching.">
            <select className={inputCls} value={status} onChange={(e) => setStatus(e.target.value as "active" | "inactive")}>
              <option value="active">Active</option>
              <option value="inactive">Inactive</option>
            </select>
          </Field>
        )}
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={consent} disabled={!!person?.consent_recorded_at} onChange={(e) => setConsent(e.target.checked)} />
        Consent to face recognition has been obtained and recorded for this person
      </label>
      <div className="flex gap-2">
        <Button type="submit" disabled={busy}>{busy ? "Saving..." : person ? "Save changes" : "Create person"}</Button>
        {onCancel && <Button variant="secondary" onClick={onCancel}>Cancel</Button>}
      </div>
    </form>
  );
}

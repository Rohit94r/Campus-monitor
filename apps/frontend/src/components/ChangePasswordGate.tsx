"use client";
import { useState, type FormEvent } from "react";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Brand } from "./Shell";
import { Button, ErrorBox, Field, inputCls } from "./ui";

const MIN_LEN = 10; // matches backend ChangePasswordRequest

/**
 * Shown instead of the dashboard while the signed-in account has must_change_password set.
 * The backend blocks every other API call with PASSWORD_CHANGE_REQUIRED until this succeeds.
 * A password change revokes all existing sessions, so the user signs in again afterwards.
 */
export default function ChangePasswordGate() {
  const { user, logout } = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (next.length < MIN_LEN) return setError(`New password must be at least ${MIN_LEN} characters.`);
    if (next !== confirm) return setError("New passwords do not match.");
    if (next === current) return setError("New password must differ from the current one.");
    setBusy(true);
    try {
      await api("/auth/change-password", { json: { current_password: current, new_password: next } });
      // Old sessions are revoked by the change. Clear the cookie and do a full reload so the
      // dashboard's own "signed out" redirect cannot race this one.
      await api("/auth/logout", { method: "POST" }).catch(() => undefined);
      window.location.replace("/login?changed=1");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center p-4">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
        <div className="rounded-md bg-brand-900 p-3 text-white">
          <Brand />
        </div>
        <h1 className="text-lg font-semibold">Change your password</h1>
        <p className="text-xs text-slate-600">
          {user?.username ? `Account ${user.username} ` : "This account "}
          is using a temporary password. Set a new one (at least {MIN_LEN} characters) to continue. You will then sign in again.
        </p>
        <ErrorBox message={error} />
        <Field label="Current password">
          <input className={inputCls} type="password" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} />
        </Field>
        <Field label="New password">
          <input className={inputCls} type="password" autoComplete="new-password" required minLength={MIN_LEN} value={next} onChange={(e) => setNext(e.target.value)} />
        </Field>
        <Field label="Confirm new password">
          <input className={inputCls} type="password" autoComplete="new-password" required minLength={MIN_LEN} value={confirm} onChange={(e) => setConfirm(e.target.value)} />
        </Field>
        <Button type="submit" disabled={busy} className="w-full">
          {busy ? "Saving..." : "Change password"}
        </Button>
        <button type="button" className="w-full text-xs text-slate-500 underline" onClick={() => void logout()}>
          Sign out
        </button>
      </form>
    </main>
  );
}

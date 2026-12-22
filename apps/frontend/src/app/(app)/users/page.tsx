"use client";
import { useState, type FormEvent } from "react";
import { Badge, Button, Card, ErrorBox, Field, Modal, PageHeader, Pagination, Spinner, inputCls } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fmtDateTime } from "@/lib/format";
import { useLoad } from "@/lib/hooks";
import type { Page, Role, User } from "@/lib/types";

function UserForm({ user, onSaved, onCancel }: { user?: User; onSaved: () => void; onCancel: () => void }) {
  const [username, setUsername] = useState(user?.username || "");
  const [fullName, setFullName] = useState(user?.full_name || "");
  const [email, setEmail] = useState(user?.email || "");
  const [role, setRole] = useState<Role>(user?.role || "viewer");
  const [password, setPassword] = useState("");
  const [active, setActive] = useState(user?.is_active ?? true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (user) {
        await api(`/users/${user.id}`, { method: "PATCH", json: { role, is_active: active, full_name: fullName || null, email: email || null, ...(password ? { password } : {}) } });
      } else {
        await api("/users", { json: { username: username.trim(), password, role, full_name: fullName || null, email: email || null } });
      }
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
      {!user && <Field label="Username"><input className={inputCls} required value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" /></Field>}
      <Field label="Full name"><input className={inputCls} value={fullName} onChange={(e) => setFullName(e.target.value)} /></Field>
      <Field label="Email"><input className={inputCls} type="email" value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
      <Field label="Role"><select className={inputCls} value={role} onChange={(e) => setRole(e.target.value as Role)}><option value="viewer">Viewer (read only)</option><option value="operator">Operator (enroll, review, capture)</option><option value="admin">Admin (everything)</option></select></Field>
      <Field label={user ? "New password (leave blank to keep)" : "Initial password"} hint="At least 10 characters.">
        <input className={inputCls} type="password" minLength={10} required={!user} value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
      </Field>
      {user && <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />Account active</label>}
      <div className="flex gap-2"><Button type="submit" disabled={busy}>{busy ? "Saving..." : "Save"}</Button><Button variant="secondary" onClick={onCancel}>Cancel</Button></div>
    </form>
  );
}

export default function UsersPage() {
  const { can, user: me } = useAuth();
  const [offset, setOffset] = useState(0);
  const [editing, setEditing] = useState<User | "new" | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const { data, error, loading, reload } = useLoad(() => api<Page<User>>("/users", { query: { limit: 50, offset } }), [offset], undefined, can("admin"));

  if (!can("admin")) return <p className="text-sm text-slate-600">Administrator role required.</p>;

  async function remove(u: User) {
    if (!window.confirm(`Delete user "${u.username}"?`)) return;
    try {
      await api(`/users/${u.id}`, { method: "DELETE" });
      reload();
    } catch (e) {
      setErr(errorMessage(e));
    }
  }

  return (
    <>
      <PageHeader title="Users" subtitle="Dashboard accounts and roles." actions={<Button onClick={() => setEditing("new")}>Add user</Button>} />
      <ErrorBox message={error || err} />
      <Card>
        {loading && !data ? <Spinner /> : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-left text-sm">
              <thead className="text-xs uppercase text-slate-500"><tr><th className="pb-2 font-medium">User</th><th className="font-medium">Role</th><th className="font-medium">Status</th><th className="font-medium">Last login</th><th /></tr></thead>
              <tbody>
                {(data?.items || []).map((u) => (
                  <tr key={u.id} className="border-t border-slate-100">
                    <td className="py-2 pr-3"><div className="font-medium">{u.username}</div><div className="text-xs text-slate-500">{u.full_name || u.email || ""}</div></td>
                    <td className="pr-3 capitalize">{u.role}</td>
                    <td className="pr-3"><Badge tone={u.is_active ? "active" : "inactive"}>{u.is_active ? "active" : "disabled"}</Badge></td>
                    <td className="pr-3">{fmtDateTime(u.last_login_at)}</td>
                    <td className="text-right"><Button variant="ghost" onClick={() => setEditing(u)}>Edit</Button>{u.id !== me?.id && <Button variant="ghost" className="text-red-700" onClick={() => remove(u)}>Delete</Button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && <Pagination total={data.total} limit={50} offset={offset} onChange={setOffset} />}
      </Card>
      {editing && (
        <Modal title={editing === "new" ? "Add user" : `Edit ${editing.username}`} onClose={() => setEditing(null)}>
          <UserForm user={editing === "new" ? undefined : editing} onCancel={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); }} />
        </Modal>
      )}
    </>
  );
}

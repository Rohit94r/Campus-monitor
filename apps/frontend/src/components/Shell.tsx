"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { useAuth } from "@/lib/auth";
import { COLLEGE_LOGO_URL, COLLEGE_NAME } from "@/lib/format";
import type { Role } from "@/lib/types";
import { Button } from "./ui";
import ChangePasswordGate from "./ChangePasswordGate";

const NAV: { href: string; label: string; min: Role }[] = [
  { href: "/", label: "Overview", min: "viewer" },
  { href: "/live", label: "Live sightings", min: "viewer" },
  { href: "/sightings", label: "Sighting search", min: "viewer" },
  { href: "/persons", label: "Persons", min: "viewer" },
  { href: "/enrollment", label: "Enrollment", min: "operator" },
  { href: "/review", label: "Review queue", min: "operator" },
  { href: "/cameras", label: "Cameras", min: "viewer" },
  { href: "/capture", label: "Mobile capture", min: "operator" },
  { href: "/users", label: "Users", min: "admin" },
  { href: "/audit", label: "Audit log", min: "admin" },
];

export function Brand({ small = false }: { small?: boolean }) {
  return (
    <div className="flex items-center gap-2">
      {COLLEGE_LOGO_URL ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={COLLEGE_LOGO_URL} alt="" className={small ? "h-7 w-7" : "h-9 w-9"} />
      ) : (
        // eslint-disable-next-line @next/next/no-img-element
        <img src="/icon.svg" alt="" className={small ? "h-7 w-7" : "h-9 w-9"} />
      )}
      <div className="leading-tight">
        <div className="text-sm font-semibold">{COLLEGE_NAME}</div>
        <div className="text-[11px] opacity-80">CampusFace - consented recognition</div>
      </div>
    </div>
  );
}

export default function Shell({ children }: { children: ReactNode }) {
  const { user, loading, logout, can } = useAuth();
  const router = useRouter();
  const path = usePathname();
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!loading && !user) router.replace(`/login?next=${encodeURIComponent(path)}`);
  }, [loading, user, router, path]);

  if (loading || !user) return <p className="p-10 text-center text-sm text-slate-500">Loading...</p>;
  if (user.must_change_password) return <ChangePasswordGate />;

  const links = NAV.filter((n) => can(n.min));
  const nav = (
    <nav aria-label="Main" className="flex flex-col gap-0.5 p-3">
      {links.map((n) => {
        const active = n.href === "/" ? path === "/" : path.startsWith(n.href);
        return (
          <Link
            key={n.href}
            href={n.href}
            onClick={() => setOpen(false)}
            aria-current={active ? "page" : undefined}
            className={`rounded-md px-3 py-2 text-sm ${active ? "bg-white/15 font-semibold" : "hover:bg-white/10"}`}
          >
            {n.label}
          </Link>
        );
      })}
    </nav>
  );

  return (
    <div className="min-h-screen md:flex">
      <header className="flex items-center justify-between bg-brand-900 px-4 py-2 text-white md:hidden">
        <Brand small />
        <button aria-expanded={open} aria-label="Toggle menu" onClick={() => setOpen(!open)} className="rounded px-3 py-1.5 text-sm hover:bg-white/10">
          Menu
        </button>
      </header>
      <aside className={`${open ? "block" : "hidden"} bg-brand-900 text-white md:sticky md:top-0 md:block md:h-screen md:w-60 md:shrink-0 md:overflow-y-auto`}>
        <div className="hidden p-4 md:block">
          <Brand />
        </div>
        {nav}
        <div className="border-t border-white/10 p-4 text-xs">
          <div className="font-medium">{user.full_name || user.username}</div>
          <div className="mb-2 opacity-80">{user.role}</div>
          <Button
            variant="secondary"
            onClick={async () => {
              await logout();
              router.replace("/login");
            }}
          >
            Sign out
          </Button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 p-4 md:p-6">{children}</main>
    </div>
  );
}

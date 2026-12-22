import { NextResponse, type NextRequest } from "next/server";

/**
 * Defence in depth: dashboard HTML shells are only served when the auth cookie is present.
 * The cookie is httpOnly and signed by the backend; real authorization is always enforced by the API.
 */
const COOKIE = process.env.COOKIE_NAME || "cf_access";

export function proxy(req: NextRequest) {
  if (req.cookies.has(COOKIE)) return NextResponse.next();
  const url = req.nextUrl.clone();
  const next = req.nextUrl.pathname + req.nextUrl.search;
  url.pathname = "/login";
  url.search = `?next=${encodeURIComponent(next)}`;
  return NextResponse.redirect(url);
}

export const config = {
  // Everything except login, API routes, Next internals and static assets.
  matcher: ["/((?!login|api|_next|icon\\.svg|favicon\\.ico|manifest|sw\\.js|.*\\..*).*)"],
};

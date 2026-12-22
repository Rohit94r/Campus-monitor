import { NextRequest } from "next/server";
import { expect, test } from "vitest";
import { proxy } from "./proxy";

test("redirects to /login without cookie", () => {
  const res = proxy(new NextRequest("http://x/persons?q=1"));
  expect(res.status).toBe(307);
  expect(res.headers.get("location")).toContain("/login?next=%2Fpersons%3Fq%3D1");
});

test("passes through with cookie", () => {
  const res = proxy(new NextRequest("http://x/persons", { headers: { cookie: "cf_access=abc" } }));
  expect(res.headers.get("location")).toBeNull();
});

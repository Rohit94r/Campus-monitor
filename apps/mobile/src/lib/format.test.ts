import test from "node:test";
import assert from "node:assert/strict";
import { isInsecure, normalizeBaseUrl, pct, statusLabel } from "./format.ts";

test("pct", () => {
  assert.equal(pct(0.912), "91.2%");
  assert.equal(pct(null), "-");
});
test("statusLabel", () => {
  assert.equal(statusLabel("needs_review"), "Unknown / Needs review");
  assert.equal(statusLabel("unknown"), "Unknown");
  assert.equal(statusLabel("identified"), "Identified");
});
test("normalizeBaseUrl", () => {
  assert.equal(normalizeBaseUrl(" campus.example.edu/ "), "https://campus.example.edu");
  assert.equal(normalizeBaseUrl("http://10.0.0.5:8080/api/v1/"), "http://10.0.0.5:8080");
  assert.equal(isInsecure("http://x"), true);
});

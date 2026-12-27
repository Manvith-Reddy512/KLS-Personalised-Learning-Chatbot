import { describe, expect, it } from "vitest";
import { citeIdFromHref, linkCitations } from "./citations";
import { SSEParser } from "./sse";
import { validateEmail, validatePassword, validateUpload } from "./validation";

describe("SSEParser", () => {
  it("returns one payload per completed event", () => {
    const p = new SSEParser();
    expect(p.push('data: {"a":1}\n\ndata: {"b":2}\n\n')).toEqual(['{"a":1}', '{"b":2}']);
  });
  it("buffers events split across network chunks, at any position", () => {
    const text = 'data: {"token":"Hel"}\n\ndata: {"token":"lo"}\n\ndata: [DONE]\n\n';
    for (let cut = 1; cut < text.length; cut++) {
      const p = new SSEParser();
      expect([...p.push(text.slice(0, cut)), ...p.push(text.slice(cut))]).toEqual(['{"token":"Hel"}', '{"token":"lo"}', "[DONE]"]);
    }
  });
  it("handles CRLF, comments and events without data", () => {
    const p = new SSEParser();
    expect(p.push(': keepalive\r\n\r\ndata: x\r\n\r\nevent: ping\n\n')).toEqual(["x"]);
  });
  it("does not emit an unfinished event", () => {
    const p = new SSEParser();
    expect(p.push("data: partial")).toEqual([]);
    expect(p.push("\n\n")).toEqual(["partial"]);
  });
  it("keeps unicode and does not strip more than one leading space", () => {
    expect(new SSEParser().push('data:  "é ✓"\n\n')).toEqual([' "é ✓"']);
  });
});

describe("citations", () => {
  it("links only valid ids", () => {
    expect(linkCitations("A [1] and [2][3] and [9] and [2020].", [1, 2, 3])).toBe("A [1](#cite-1) and [2](#cite-2)[3](#cite-3) and [9] and [2020].");
  });
  it("parses hrefs", () => {
    expect(citeIdFromHref("#cite-12")).toBe(12);
    expect(citeIdFromHref("https://x.y")).toBeNull();
    expect(citeIdFromHref(undefined)).toBeNull();
  });
});

describe("validation", () => {
  it("mirrors the server password rules", () => {
    expect(validatePassword("short1")).toMatch(/at least 8/);
    expect(validatePassword("onlyletters")).toMatch(/letter and one digit/);
    expect(validatePassword("12345678")).toMatch(/letter and one digit/);
    expect(validatePassword("a1" + "x".repeat(71))).toMatch(/72 bytes/);
    expect(validatePassword("StrongPass123")).toBeNull();
  });
  it("validates email and uploads", () => {
    expect(validateEmail("a@b.co")).toBeNull();
    expect(validateEmail("nope")).not.toBeNull();
    expect(validateUpload({ name: "notes.PDF", size: 10 })).toBeNull();
    expect(validateUpload({ name: "virus.exe", size: 10 })).toMatch(/Unsupported/);
    expect(validateUpload({ name: "a.txt", size: 0 })).toMatch(/empty/);
    expect(validateUpload({ name: "a.txt", size: 26 * 1024 * 1024 })).toMatch(/exceeds/);
    expect(validateUpload({ name: "noext", size: 5 })).toMatch(/Unsupported/);
  });
});

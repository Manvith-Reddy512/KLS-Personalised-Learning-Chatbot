import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Source } from "../api/types";
import MessageBubble, { type UiMessage } from "./MessageBubble";

const src = (id: number, cited: boolean): Source => ({ id, document_id: "d", filename: `f${id}.pdf`, page: id, chunk_indices: [0], score: 0.8, snippet: `snip ${id}`, text: `full ${id}`, cited });
const base: UiMessage = { id: "m1", role: "assistant", content: "", sources: [], grounded: true, created_at: "2026-01-01T00:00:00Z" };
const html = (m: Partial<UiMessage>) => renderToStaticMarkup(<MessageBubble message={{ ...base, ...m }} />);

describe("MessageBubble", () => {
  it("renders markdown and turns valid [n] into citation chips, leaving invalid ones as text", () => {
    const out = html({ content: "**Bold** fact [1] and more [2], but [9] is unknown.", sources: [src(1, true), src(2, true)] });
    expect(out).toContain("<strong>Bold</strong>");
    expect((out.match(/title="Show source \d"/g) ?? []).length).toBe(2);
    expect(out).toContain("[9]");
    expect(out).not.toContain("<script");
  });
  it("shows cited sources first and uncited ones under 'Also retrieved'", () => {
    const out = html({ content: "Answer [1].", sources: [src(1, true), src(2, false)] });
    expect(out).toContain("f1.pdf");
    expect(out).toContain("Also retrieved (1)");
    expect(out.indexOf("Sources")).toBeLessThan(out.indexOf("Also retrieved"));
  });
  it("does not render raw HTML from the model", () => {
    const out = html({ content: "<img src=x onerror=alert(1)> hi <script>alert(1)</script>" });
    expect(out).not.toContain("<img");
    expect(out).not.toContain("<script>");
  });
  it("explains an ungrounded answer and shows errors", () => {
    expect(html({ content: "Nothing found.", grounded: false })).toContain("nothing was generated from them");
    expect(html({ content: "", error: "LLM down" })).toContain("LLM down");
  });
  it("shows a placeholder while waiting for the first token, and no source list yet", () => {
    const out = html({ streaming: true, sources: [src(1, false)] });
    expect(out).toContain("Preparing your answer");
    expect(out).not.toContain("Sources");
  });
  it("renders a user message as plain text", () => {
    expect(html({ role: "user", content: "<b>hi</b>" })).toContain("&lt;b&gt;hi&lt;/b&gt;");
  });
});

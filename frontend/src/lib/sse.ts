/** Incremental Server-Sent-Events parser. Network chunks can split an event anywhere (even mid-character is
 *  handled by the caller's streaming TextDecoder); this class buffers until a blank line ends an event. */
export class SSEParser {
  private buffer = "";

  /** Feed decoded text; returns the `data:` payload of every event completed by it. */
  push(text: string): string[] {
    this.buffer += text;
    const events = this.buffer.split(/\r?\n\r?\n/);
    this.buffer = events.pop() ?? ""; // last piece is an unfinished event
    const out: string[] = [];
    for (const raw of events) {
      const data = raw
        .split(/\r?\n/)
        .filter((l) => l.startsWith("data:"))
        .map((l) => l.slice(5).replace(/^ /, ""))
        .join("\n");
      if (data) out.push(data);
    }
    return out;
  }
}

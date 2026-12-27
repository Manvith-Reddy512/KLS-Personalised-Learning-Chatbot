/** Turns `[2]` markers into markdown links (`[2](#cite-2)`) that the message renderer shows as clickable chips.
 *  Only ids that exist in `validIds` are linked, so stray numbers in brackets stay plain text. */
export function linkCitations(text: string, validIds: Iterable<number>): string {
  const valid = new Set(validIds);
  return text.replace(/\[(\d{1,2})\]/g, (m, n: string) => (valid.has(Number(n)) ? `[${n}](#cite-${n})` : m));
}

export function citeIdFromHref(href: string | undefined): number | null {
  const m = /^#cite-(\d{1,2})$/.exec(href ?? "");
  return m ? Number(m[1]) : null;
}

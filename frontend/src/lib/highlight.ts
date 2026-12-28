/** Splitting text for the search page (#178): the words of the query, and the pieces of a name
 *  or snippet with the parts that match one of them marked. Matching is literal and ignores
 *  case, the same rules the server searches with (see backend/app/core/analysis/search.py). */

export type Segment = { text: string; match: boolean };

/** Same limits as the server: a word longer than this is ignored, and at most 20 words count. */
export const MAX_TERM = 100;
export const MAX_TERMS = 20;

/** Lower-case without changing the string's length, so match positions stay aligned with the
 *  original text even for characters such as "İ" whose lower-case form is longer. */
function foldCase(text: string): string {
  return Array.from(text, (ch) => {
    const lower = ch.toLowerCase();
    return lower.length === ch.length ? lower : ch;
  }).join("");
}

/** The words of a search query as they are matched: lower-case, whitespace-separated,
 *  without duplicates and within the server's limits. */
export function searchTerms(query: string): string[] {
  const words = query
    .toLowerCase()
    .split(/\s+/)
    .filter((w) => w && w.length <= MAX_TERM)
    .slice(0, MAX_TERMS);
  return [...new Set(words)];
}

/** Splits `text` into pieces, flagging the ones that match a search word. Every occurrence of
 *  every word is matched literally (no pattern), so `.`, `*` or `(` are just characters.
 *  Joining the pieces always gives back `text` unchanged. */
export function highlight(text: string, terms: readonly string[]): Segment[] {
  const needles = [...new Set(terms.map(foldCase).filter(Boolean))].sort(
    (a, b) => b.length - a.length
  );
  const haystack = foldCase(text);
  const spans: [number, number][] = [];
  let from = 0;
  while (needles.length && from < text.length) {
    // Leftmost occurrence wins; at the same spot the longer word does.
    let bestAt = -1;
    let bestLen = 0;
    for (const needle of needles) {
      const at = haystack.indexOf(needle, from);
      if (at === -1) continue;
      if (bestAt === -1 || at < bestAt || (at === bestAt && needle.length > bestLen)) {
        bestAt = at;
        bestLen = needle.length;
      }
    }
    if (bestAt === -1) break;
    const end = bestAt + bestLen;
    const last = spans[spans.length - 1];
    if (last && bestAt <= last[1]) {
      if (end > last[1]) last[1] = end;
    } else {
      spans.push([bestAt, end]);
    }
    from = bestAt + 1;
  }

  const parts: Segment[] = [];
  let pos = 0;
  for (const [start, end] of spans) {
    if (start > pos) parts.push({ text: text.slice(pos, start), match: false });
    parts.push({ text: text.slice(start, end), match: true });
    pos = end;
  }
  if (pos < text.length) parts.push({ text: text.slice(pos), match: false });
  return parts;
}

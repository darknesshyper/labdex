/** Splitting text for the search page (#178): the words of the query, and the pieces of a name
 *  or snippet with the parts that match one of them marked. Matching is literal and ignores
 *  case, the same rules the server searches with (see backend/app/core/analysis/search.py). */

export type Segment = { text: string; match: boolean };

/** Same limits as the server: a word longer than this is ignored, and at most 20 words count. */
export const MAX_TERM = 100;
export const MAX_TERMS = 20;

/** The characters Python's `str.split()` separates words on: like `\s`, minus U+FEFF, plus
 *  U+001C–U+001F and U+0085, so the query is split exactly where the server splits it. */
const WHITESPACE =
  /[\t\n\v\f\r \u001c-\u001f\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+/;

/** Lower-cases the whole string as the server does, so contextual forms such as
 *  "ΟΣ" → "ος" match, and records for every UTF-16 unit of the result which character of the
 *  original text it came from. A character whose lower-case form is longer ("İ" → "i̇") maps
 *  as a whole, so highlights keep the original offsets and never split a character. */
function foldCase(text: string): { folded: string; start: number[]; end: number[] } {
  const folded = text.toLowerCase();
  const start: number[] = [];
  const end: number[] = [];
  let at = 0;
  for (const ch of text) {
    const next = at + ch.length;
    for (let i = 0; i < ch.toLowerCase().length; i++) {
      start.push(at);
      end.push(next);
    }
    at = next;
  }
  return { folded, start, end };
}

/** The words of a search query as they are matched: lower-case, whitespace-separated,
 *  without duplicates and within the server's limits. Lengths count code points as Python
 *  does, so a word of supplementary-plane characters is not dropped too early. */
export function searchTerms(query: string): string[] {
  const words = query
    .toLowerCase()
    .split(WHITESPACE)
    .filter((w) => w && Array.from(w).length <= MAX_TERM)
    .slice(0, MAX_TERMS);
  return [...new Set(words)];
}

/** Splits `text` into pieces, flagging the ones that match a search word. Every occurrence of
 *  every word is matched literally (no pattern), so `.`, `*` or `(` are just characters.
 *  Joining the pieces always gives back `text` unchanged. */
export function highlight(text: string, terms: readonly string[]): Segment[] {
  const needles = [...new Set(terms.map((t) => t.toLowerCase()).filter(Boolean))].sort(
    (a, b) => b.length - a.length
  );
  const { folded: haystack, start, end } = foldCase(text);
  const spans: [number, number][] = [];
  let from = 0;
  while (needles.length && from < haystack.length) {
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
    const matchStart = start[bestAt];
    const matchEnd = end[bestAt + bestLen - 1];
    const last = spans[spans.length - 1];
    if (last && matchStart <= last[1]) {
      if (matchEnd > last[1]) last[1] = matchEnd;
    } else {
      spans.push([matchStart, matchEnd]);
    }
    from = bestAt + 1;
  }

  const parts: Segment[] = [];
  let pos = 0;
  for (const [spanStart, spanEnd] of spans) {
    if (spanStart > pos) parts.push({ text: text.slice(pos, spanStart), match: false });
    parts.push({ text: text.slice(spanStart, spanEnd), match: true });
    pos = spanEnd;
  }
  if (pos < text.length) parts.push({ text: text.slice(pos), match: false });
  return parts;
}

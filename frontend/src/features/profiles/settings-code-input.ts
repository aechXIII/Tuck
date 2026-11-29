// characters chat apps slip into text that nobody can see; a code split by one still reads
const INVISIBLE = /[\u00ad\u200b-\u200d\u2060\ufeff]/gu;
// a code's settings and 3-byte check come after its task letter, never fewer than this
const LEAST_CODE_TAIL = 5;

function codeShaped(word: string, leastTail: number): boolean {
  if ([...word].length > 1024 || !word.startsWith("Tuck")) return false;
  const rest = word.slice(4);
  for (let at = 0; at < rest.length - 1; at++) {
    if ("CUM".includes(rest[at] ?? "") && /[0-9]/.test(rest[at + 1] ?? "") && rest.length - at - 2 >= leastTail) return true;
  }
  return false;
}

/**
 * Code-shaped words only; Python checks whether they are valid settings. A code wrapped over two
 * lines is also offered joined to the word after it, as the native clipboard read does.
 */
export function settingsCodeText(text: string): string {
  const pieces = text.replace(INVISIBLE, "").split(/[^\p{L}\p{N}]/u).filter(Boolean);
  const words: string[] = [];
  pieces.forEach((piece, at) => {
    if (!piece.startsWith("Tuck")) return;
    if (codeShaped(piece, 0)) words.push(piece);
    const next = pieces[at + 1];
    if (next && !next.startsWith("Tuck") && codeShaped(piece + next, LEAST_CODE_TAIL)) words.push(piece + next);
  });
  return words.slice(0, 8).join("\n");
}

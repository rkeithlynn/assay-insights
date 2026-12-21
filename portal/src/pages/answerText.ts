/**
 * An answer's text as paragraphs and simple lists (owner, 2026-12-07). The model's line
 * breaks and its "- " or "1. " lines become paragraphs and list items. Everything stays text:
 * nothing of an answer is ever read as HTML, a link or an image.
 *
 * Words between two asterisks on each side are bold (owner, 2026-12-20: models write
 * **bold** though they are told to answer in plain sentences). `inlineRuns` cuts a line into
 * runs of text, each bold or not; the page makes an element of each run and puts its text
 * in as text. No other mark is read.
 */

export type Block = { kind: "p"; text: string } | { kind: "ul" | "ol"; items: string[] };

const BULLET = /^\s*(?:[-*•])\s+(.*)$/;
const NUMBERED = /^\s*\d{1,3}[.)]\s+(.*)$/;

export function answerBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  const endParagraph = () => {
    if (paragraph.length) blocks.push({ kind: "p", text: paragraph.join(" ") });
    paragraph = [];
  };
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    const bullet = BULLET.exec(raw);
    const numbered = bullet ? null : NUMBERED.exec(raw);
    const item = bullet?.[1] ?? numbered?.[1];
    if (item !== undefined) {
      endParagraph();
      const kind = bullet ? "ul" : "ol";
      const last = blocks.at(-1);
      if (last && last.kind === kind) last.items.push(item.trim());
      else blocks.push({ kind, items: [item.trim()] });
    } else if (line === "") {
      endParagraph();
    } else {
      paragraph.push(line);
    }
  }
  endParagraph();
  return blocks;
}

export type Run = { text: string; bold: boolean };

const MARK = "**";

/** A line as runs of text, the words between a pair of `**` bold. A pair counts only when
 * something stands between its marks, with no space just inside either mark and no
 * asterisk in it; any other asterisk stays as it was typed. One pass over the line. */
export function inlineRuns(text: string): Run[] {
  const runs: Run[] = [];
  let plain = "";
  let at = 0;
  while (at < text.length) {
    const open = text.indexOf(MARK, at);
    if (open < 0) break;
    const close = text.indexOf(MARK, open + MARK.length);
    if (close < 0) break;
    const inner = text.slice(open + MARK.length, close);
    if (inner !== "" && inner === inner.trim() && !inner.includes("*")) {
      plain += text.slice(at, open);
      if (plain) runs.push({ text: plain, bold: false });
      plain = "";
      runs.push({ text: inner, bold: true });
      at = close + MARK.length;
    } else {
      // Not a pair: the first mark is text, and the search goes on after it.
      plain += text.slice(at, open + MARK.length);
      at = open + MARK.length;
    }
  }
  plain += text.slice(at);
  if (plain) runs.push({ text: plain, bold: false });
  return runs;
}

export const NOT_ANSWERED = "The documents do not answer this question.";

/** What an answer says. For a question the documents do not answer, the fixed sentence is
 * said once: not added when the answer's own words already say it. */
export function answerWords(answered: boolean, answer: string): string {
  const own = answer.trim();
  if (answered) return own;
  if (/\bdo(?:es)? not answer\b/i.test(own)) return own;
  return own ? `${own}\n\n${NOT_ANSWERED}` : NOT_ANSWERED;
}

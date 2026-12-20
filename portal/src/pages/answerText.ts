/**
 * An answer's text as paragraphs and simple lists (owner, 2026-12-07). The model's line
 * breaks and its "- " or "1. " lines become paragraphs and list items. Everything stays text:
 * nothing of an answer is ever read as HTML, a link or an image.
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

export const NOT_ANSWERED = "The documents do not answer this question.";

/** What an answer says. For a question the documents do not answer, the fixed sentence is
 * said once: not added when the answer's own words already say it. */
export function answerWords(answered: boolean, answer: string): string {
  const own = answer.trim();
  if (answered) return own;
  if (/\bdo(?:es)? not answer\b/i.test(own)) return own;
  return own ? `${own}\n\n${NOT_ANSWERED}` : NOT_ANSWERED;
}

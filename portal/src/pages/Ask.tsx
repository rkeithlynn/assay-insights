/**
 * Ask (BUILD_SPEC.md sections 9 and 11; the demo slice of 2026-12-07): the user's own
 * conversations on the left, the conversation in the middle. An answer arrives whole and
 * cites document and page; a citation opens the PDF at that page in a new tab. The PDF.js
 * viewer with the passage highlighted comes after the demo.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Grid from "@cloudscape-design/components/grid";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Spinner from "@cloudscape-design/components/spinner";
import Textarea from "@cloudscape-design/components/textarea";
import { useCallback, useEffect, useState } from "react";

import { type Answer, call, type Conversation } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import { answerBlocks, answerWords, inlineRuns } from "./answerText";

export const MAX_QUESTION_CHARS = 2000;

/** "Conversation of 7 Dec, 14:05 · 3 questions", in the browser's own time zone. */
export function conversationLabel(c: Conversation): string {
  const when = new Date(c.last_asked_at ?? c.created_at).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
  const count = c.questions === 1 ? "1 question" : `${c.questions} questions`;
  return `${when} · ${count}`;
}

type Citation = Answer["citations"][number];

/** When a cited document was received, in the browser's own time zone: its date, and its
 * time as well when asked. Nothing for an answer stored before the date was kept. */
export function receivedText(received: string | null | undefined, withTime = false): string | null {
  if (!received) return null;
  const at = new Date(received);
  if (Number.isNaN(at.getTime())) return null;
  const date = at.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  if (!withTime) return date;
  return `${date}, ${at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}`;
}

/** A citation as its file name, when the document was received, and the page (owner,
 * 2026-12-20: two documents can have one file name, and each keeps its own link). */
export function citationLabel(c: Citation, withTime = false): string {
  const received = receivedText(c.received_at, withTime);
  return received === null ? `${c.file_name}, page ${c.page}` : `${c.file_name} (received ${received}), page ${c.page}`;
}

/** Each citation's label. Where two would read the same with the date alone (documents of
 * one name received on one day), those say the time too. Never fewer links than citations. */
export function citationLabels(citations: Citation[]): string[] {
  const plain = citations.map((c) => citationLabel(c));
  return citations.map((c) => {
    const label = citationLabel(c);
    return plain.filter((other) => other === label).length > 1 ? citationLabel(c, true) : label;
  });
}

/** What an answer drew on, for every user (owner, 2026-12-20): how many of the ready
 * documents the answer model was sent anything of. Nothing for an answer from before it
 * was kept. */
export function drewOnText(d: Answer["drew_on"]): string | null {
  if (!d) return null;
  const n = (v: number) => v.toLocaleString("en-US");
  return `Drew on ${n(d.documents)} of ${n(d.ready_documents)} ready ${d.ready_documents === 1 ? "document" : "documents"}`;
}

/** A list answer's own line (owner, 2026-12-22), for every user. A list, a count or a filter
 * is answered by code from the extracted fields of every ready document: the line names the
 * fields that were treated as the asked thing, gives the code's counts, and says how many
 * ready documents the list does not cover at all (general forms are not covered). */
export function listingText(l: Answer["listing"], answer?: string): string | null {
  if (!l) return null;
  const n = (v: number) => v.toLocaleString("en-US");
  const documents = (v: number) => `${n(v)} ${v === 1 ? "document" : "documents"}`;
  // A list by the signed date (owner, 2026-12-22): the documents that lack it because they
  // have no audit trail are said in those words, never as "no such field". They are part of
  // `no_field`; a plan that names the signed date alone has one field and no other to lack.
  const trail = l.no_audit_trail ?? null;
  // The numbers add up to the ready documents (owner, 2026-12-22): matched, did not match,
  // lacked the field, could not be compared.
  const counts = [`${n(l.matched)} matched`, `${n(l.not_matched)} did not match`];
  if (trail === null || l.fields.length > 1) counts.push(`${n(l.no_field - (trail ?? 0))} had no such field`);
  if (trail !== null) counts.push(`${n(trail)} had no audit trail`);
  if (l.not_compared > 0) counts.push(`${n(l.not_compared)} had a value that could not be compared`);
  const fields = l.fields.length === 1 ? "this field" : "these fields";
  // What ran, in the code's own words (owner, 2026-12-22): every condition with its field,
  // its comparison and its value, and the order. Nothing here is the model's sentence.
  // They stand above the rows, in the answer itself (owner, 2026-12-22): the line repeats
  // them only for an answer whose text does not have them, as one stored before that.
  const ran: string[] = [];
  const conditions = l.conditions ?? null;
  const above = answer ?? "";
  const stated =
    conditions !== null &&
    conditions.every((c) => above.includes(c)) &&
    (!l.sorted_by || above.includes(l.sorted_by)) &&
    (conditions.length > 0 || Boolean(l.sorted_by));
  if (conditions !== null && !stated) {
    if (conditions.length === 0) ran.push("No condition.");
    else if (conditions.length === 1) ran.push(`Condition: ${conditions[0]}.`);
    else ran.push(`Conditions, every one of which a document had to meet: ${conditions.join("; ")}.`);
  }
  if (!stated && l.sorted_by) ran.push(`Sorted by ${l.sorted_by}.`);
  if (!stated && l.first_only) ran.push("Only the first of that order is listed, with the documents that share it, 50 at most.");
  return (
    `Searched all ${documents(l.ready_documents).replace(" ", " ready ")} by ${fields}: ${l.fields.join("; ")}. ` +
    (ran.length > 0 ? `${ran.join(" ")} ` : "") +
    `${counts.join("; ")}. ` +
    // By the signed date alone every ready document is searched, a general form too: the
    // sentence about general forms would not be true of it (owner, 2026-12-22).
    (trail !== null && l.fields.length === 1
      ? "The signed date is read from any document's audit trail, a general form's included."
      : `General forms are not covered: ${n(l.not_covered)} of the ${n(l.ready_documents)} ${l.not_covered === 1 ? "has" : "have"} no built-in form.`)
  );
}

/** A cost in dollars: cents and as many places as a small amount needs, up to six. */
export function costText(cost: string | number): string {
  const value = Number(cost);
  return `$${value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: value < 0.01 ? 6 : 4 })}`;
}

/** What a question cost (tenant admins only; owner, 2026-12-07): the answer model, the
 * tokens of the answer and of the question's embedding, and the cost of both. */
export function usageText(u: NonNullable<Answer["usage"]>): string {
  const n = (v: number) => v.toLocaleString("en-US");
  return [
    u.model ?? "Answer model not recorded",
    `answer ${n(u.answer_tokens_in)} tokens in, ${n(u.answer_tokens_out)} out`,
    `question embedding ${n(u.embedding_tokens_in)} tokens in, ${n(u.embedding_tokens_out)} out`,
    `cost ${costText(u.cost)}`,
  ].join(" · ");
}

/** A duration in seconds, to one decimal place: 3,800 milliseconds reads "3.8 s". */
export function secondsText(ms: number): string {
  return `${(ms / 1000).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} s`;
}

/** How long a question took (tenant admins only, beside its cost; owner, 2026-12-19): all
 * of it, then the parts that were measured: the wait for the database, the search (the
 * question's embedding and the vector query) and the answer model. Nothing for a question
 * asked before the timings were recorded.
 *
 * When all three parts were measured, the rest of the total is named too (owner,
 * 2026-12-20): "storage and records" is the API's own work between them: its requests for
 * storage credentials, the conversation's earlier answers read, this answer's record
 * written, and its database statements. */
export function timingText(u: NonNullable<Answer["usage"]>): string | null {
  if (typeof u.total_ms !== "number") return null;
  const { db_wait_ms: database, search_ms: search, answer_ms: answer } = u;
  const rest =
    typeof database === "number" && typeof search === "number" && typeof answer === "number"
      ? Math.max(0, u.total_ms - database - search - answer)
      : null;
  const parts = [
    typeof u.db_wait_ms === "number" ? `database ${secondsText(u.db_wait_ms)}` : null,
    typeof u.search_ms === "number" ? `search ${secondsText(u.search_ms)}` : null,
    typeof u.answer_ms === "number" ? `answer model ${secondsText(u.answer_ms)}` : null,
    rest !== null ? `storage and records ${secondsText(rest)}` : null,
  ].filter((part): part is string => part !== null);
  const total = `took ${secondsText(u.total_ms)}`;
  return parts.length > 0 ? `${total} · ${parts.join(" · ")}` : total;
}

/** A line of an answer: its runs of text, the bold ones in a `strong` element. Each run's
 * text is put in as text: nothing of an answer is ever read as HTML. */
function Inline({ text }: { text: string }) {
  return <>{inlineRuns(text).map((run, i) => (run.bold ? <strong key={i}>{run.text}</strong> : run.text))}</>;
}

/** An answer as paragraphs and lists, all of it text (never HTML, a link or an image). */
export function AnswerText({ answered, answer }: { answered: boolean; answer: string }) {
  return (
    <div data-testid="answer">
      {answerBlocks(answerWords(answered, answer)).map((block, i) =>
        block.kind === "p" ? (
          <p key={i} style={ANSWER_PARAGRAPH}>
            <Inline text={block.text} />
          </p>
        ) : block.kind === "ul" ? (
          <ul key={i} style={ANSWER_LIST}>
            {block.items.map((item, j) => (
              <li key={j}>
                <Inline text={item} />
              </li>
            ))}
          </ul>
        ) : (
          <ol key={i} style={ANSWER_LIST}>
            {block.items.map((item, j) => (
              <li key={j}>
                <Inline text={item} />
              </li>
            ))}
          </ol>
        ),
      )}
    </div>
  );
}

/** An answer's citations, one link each: two documents of one file name keep their own. */
function Citations({ citations, onOpen }: { citations: Citation[]; onOpen: (c: Citation) => void }) {
  const labels = citationLabels(citations);
  return (
    <>
      {citations.map((c, i) => (
        <Button key={`${c.document_id}-${c.page}`} variant="inline-link" iconName="file" onClick={() => onOpen(c)}>
          {labels[i] ?? citationLabel(c)}
        </Button>
      ))}
    </>
  );
}

const ANSWER_PARAGRAPH = { margin: "0 0 8px 0" } as const;
const ANSWER_LIST = { margin: "0 0 8px 0", paddingInlineStart: "24px" } as const;

export function Ask() {
  const { api } = useSession();
  const fetchConversations = useCallback(
    async (): Promise<Conversation[]> => call(api.GET("/api/chat/conversations")),
    [api],
  );
  const { data: conversations, error, reload } = useLoad(fetchConversations);
  const [current, setCurrent] = useState<string | null>(null);
  const [messages, setMessages] = useState<Answer[]>([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (current === null) return;
    let open = true;
    call(api.GET("/api/chat/conversations/{conversation_id}/messages", { params: { path: { conversation_id: current } } })).then(
      (found) => {
        if (open) setMessages(found);
      },
      (caught: unknown) => {
        if (open) setProblem(messageFor(caught));
      },
    );
    return () => {
      open = false;
    };
  }, [api, current]);

  // A conversation's messages are loaded when it is opened; until they arrive it shows none.
  const openConversation = (id: string) => {
    if (id === current) return;
    setMessages([]);
    setProblem(null);
    setCurrent(id);
  };

  const start = async () => {
    setProblem(null);
    try {
      const created = await call(api.POST("/api/chat/conversations"));
      await reload();
      openConversation(created.id);
    } catch (caught) {
      setProblem(messageFor(caught));
    }
  };

  const ask = async () => {
    const text = question.trim();
    if (!text || busy) return;
    setBusy(true);
    setProblem(null);
    try {
      let id = current;
      if (id === null) {
        const created = await call(api.POST("/api/chat/conversations"));
        id = created.id;
        setMessages([]);
        setCurrent(id);
      }
      const answer = await call(
        api.POST("/api/chat/conversations/{conversation_id}/messages", {
          params: { path: { conversation_id: id } },
          body: { question: text },
        }),
      );
      setMessages((before) => [...before, answer]);
      setQuestion("");
      await reload();
    } catch (caught) {
      setProblem(messageFor(caught));
    } finally {
      setBusy(false);
    }
  };

  const openCitation = async (c: Answer["citations"][number]) => {
    setProblem(null);
    try {
      const link = await call(api.GET("/api/documents/{document_id}/pdf-url", { params: { path: { document_id: c.document_id } } }));
      window.open(`${link.url}#page=${c.page}`, "_blank", "noopener,noreferrer");
    } catch (caught) {
      setProblem(messageFor(caught));
    }
  };

  return (
    <ContentLayout header={<Header variant="h1" description="Ask a question about your processed documents.">Ask</Header>}>
      <Grid gridDefinition={[{ colspan: { default: 12, s: 4 } }, { colspan: { default: 12, s: 8 } }]}>
        <Container
          header={
            <Header variant="h2" actions={<Button onClick={() => void start()}>New conversation</Button>}>
              Conversations
            </Header>
          }
        >
          {error && <Alert type="error">{error}</Alert>}
          {conversations === null && !error && <Spinner />}
          {conversations !== null && conversations.length === 0 && <Box color="text-body-secondary">No conversations yet.</Box>}
          <SpaceBetween size="xs">
            {(conversations ?? []).map((c) => (
              <Button
                key={c.id}
                variant={c.id === current ? "primary" : "normal"}
                onClick={() => openConversation(c.id)}
                ariaLabel={`Open the conversation of ${conversationLabel(c)}`}
              >
                {conversationLabel(c)}
              </Button>
            ))}
          </SpaceBetween>
        </Container>
        <Container header={<Header variant="h2">{current ? "Conversation" : "New conversation"}</Header>}>
          <SpaceBetween size="l">
            {problem && (
              <Alert type="error" dismissible onDismiss={() => setProblem(null)}>
                {problem}
              </Alert>
            )}
            {messages.length === 0 && !busy && (
              <Box color="text-body-secondary">
                Ask about the documents your organization has processed, for example who signed an agreement or which loans
                have a rate above a level. Each answer cites the document and page it comes from.
              </Box>
            )}
            {messages.map((m) => (
              <SpaceBetween size="xs" key={m.id}>
                <Box variant="strong">{m.question}</Box>
                <AnswerText answered={m.answered} answer={m.answer} />
                {listingText(m.listing, m.answer) !== null && (
                  <Box variant="small" color="text-body-secondary" data-testid="answer-listing">
                    {listingText(m.listing, m.answer)}
                  </Box>
                )}
                {listingText(m.listing, m.answer) === null && drewOnText(m.drew_on) !== null && (
                  <Box variant="small" color="text-body-secondary" data-testid="answer-drew-on">
                    {drewOnText(m.drew_on)}
                  </Box>
                )}
                {m.usage && (
                  <Box variant="small" color="text-body-secondary" data-testid="answer-usage">
                    {usageText(m.usage)}
                  </Box>
                )}
                {m.usage && timingText(m.usage) !== null && (
                  <Box variant="small" color="text-body-secondary" data-testid="answer-timing">
                    {timingText(m.usage)}
                  </Box>
                )}
                {m.citations.length > 0 && (
                  <SpaceBetween size="xs" direction="horizontal">
                    <Citations citations={m.citations} onOpen={(c) => void openCitation(c)} />
                  </SpaceBetween>
                )}
              </SpaceBetween>
            ))}
            {busy && (
              <Box>
                <Spinner /> Finding the answer in your documents...
              </Box>
            )}
            <SpaceBetween size="xs">
              <Textarea
                value={question}
                onChange={({ detail }) => setQuestion(detail.value.slice(0, MAX_QUESTION_CHARS))}
                placeholder="Ask a question"
                ariaLabel="Your question"
                rows={3}
                disabled={busy}
              />
              <Button variant="primary" onClick={() => void ask()} disabled={busy || !question.trim()} loading={busy}>
                Ask
              </Button>
            </SpaceBetween>
          </SpaceBetween>
        </Container>
      </Grid>
    </ContentLayout>
  );
}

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
import { answerBlocks, answerWords } from "./answerText";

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

export function citationLabel(c: Answer["citations"][number]): string {
  return `${c.file_name}, page ${c.page}`;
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
 * asked before the timings were recorded. */
export function timingText(u: NonNullable<Answer["usage"]>): string | null {
  if (typeof u.total_ms !== "number") return null;
  const parts = [
    typeof u.db_wait_ms === "number" ? `database ${secondsText(u.db_wait_ms)}` : null,
    typeof u.search_ms === "number" ? `search ${secondsText(u.search_ms)}` : null,
    typeof u.answer_ms === "number" ? `answer model ${secondsText(u.answer_ms)}` : null,
  ].filter((part): part is string => part !== null);
  const total = `took ${secondsText(u.total_ms)}`;
  return parts.length > 0 ? `${total} · ${parts.join(" · ")}` : total;
}

/** An answer as paragraphs and lists, all of it text (never HTML, a link or an image). */
function AnswerText({ answered, answer }: { answered: boolean; answer: string }) {
  return (
    <div data-testid="answer">
      {answerBlocks(answerWords(answered, answer)).map((block, i) =>
        block.kind === "p" ? (
          <p key={i} style={ANSWER_PARAGRAPH}>
            {block.text}
          </p>
        ) : block.kind === "ul" ? (
          <ul key={i} style={ANSWER_LIST}>
            {block.items.map((item, j) => (
              <li key={j}>{item}</li>
            ))}
          </ul>
        ) : (
          <ol key={i} style={ANSWER_LIST}>
            {block.items.map((item, j) => (
              <li key={j}>{item}</li>
            ))}
          </ol>
        ),
      )}
    </div>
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
                    {m.citations.map((c) => (
                      <Button
                        key={`${c.document_id}-${c.page}`}
                        variant="inline-link"
                        iconName="file"
                        onClick={() => void openCitation(c)}
                      >
                        {citationLabel(c)}
                      </Button>
                    ))}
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

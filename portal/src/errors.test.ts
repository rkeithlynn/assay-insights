import { describe, expect, it } from "vitest";

import { ApiError } from "./api/client";
import { messageFor, SIGN_IN_AGAIN } from "./errors";

describe("messageFor", () => {
  it("says a refused Process again may be about a few minutes ago, not only about now", () => {
    // The API refuses while an attempt runs, and for a few minutes after its last step: until
    // the pipeline sets a final status, a finished document still reads as processing. So the
    // message must not claim that something is running, nor tell the user to wait for an end
    // they cannot see (owner, 2026-11-27).
    const message = messageFor(new ApiError(409, "attempt_running"));
    expect(message).toBe("This document is being processed, or was a few minutes ago. Try again shortly.");
    expect(message).not.toContain("when it has finished");
  });

  it("shows plain words for a code it knows and the code for one it does not", () => {
    expect(messageFor(new ApiError(409, "not_reprocessable"))).toBe("This document cannot be processed again.");
    expect(messageFor(new ApiError(500, "something_new"))).toBe("The request failed (something_new).");
    expect(messageFor(new Error("offline"))).toBe("Something went wrong. Check your connection and try again.");
  });

  it("treats a session the API calls too old as one to sign in again from", () => {
    expect(messageFor(new ApiError(401, "session_expired"))).toBe("Your session has ended. Sign in again.");
    expect(SIGN_IN_AGAIN.has("session_expired")).toBe(true);
  });

  it("says why a question was not sent when it could cost more than the cap, and what to do", () => {
    // Refused before any model was called (owner, 2026-12-13): the message says that nothing
    // was sent, that the reason is the cost limit for one question with the selected model,
    // and who can change the model. It names no amount: the cap is the stack's.
    const message = messageFor(new ApiError(409, "question_over_cost_cap"));
    expect(message).toBe(
      "This question was not sent. With the AI query model your organization selected, one question could cost more than the limit set for a single question. A tenant admin can choose a less costly model in Settings.",
    );
    expect(message).not.toMatch(/[$0-9]/);
  });
});

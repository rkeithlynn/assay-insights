/**
 * The set-up page against a stand-in for Cognito's public API (owner, 2026-12-21). What is
 * held here: the calls it makes, in order; that it stops when the code is verified; that it
 * never answers the set-up challenge and never keeps a token; and what it says at each
 * refusal.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DONE, HAS_APP, NOT_HERE, PASSWORDS_DIFFER, SETUP_EXPIRED, TOO_MANY, WRONG_CODE, WRONG_PASSWORD } from "../setup";
import { SetUp } from "./SetUp";

type Body = Record<string, unknown>;
interface Call {
  operation: string;
  body: Body;
}
type Reply = Body | { error: string; message?: string };

/** Cognito, answering each operation from a list of replies, in order. */
function cognito(replies: Record<string, Reply[]>) {
  const calls: Call[] = [];
  const left = Object.fromEntries(Object.entries(replies).map(([k, v]) => [k, [...v]]));
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      const target = (init.headers as Record<string, string>)["X-Amz-Target"] ?? "";
      const operation = target.split(".").pop() ?? "";
      calls.push({ operation, body: JSON.parse(init.body as string) as Body });
      expect(url).toBe("https://cognito-idp.us-east-1.amazonaws.com/");
      const reply = left[operation]?.shift();
      if (!reply) return Promise.resolve(new Response(JSON.stringify({ __type: "UnexpectedCall" }), { status: 400 }));
      if ("error" in reply) {
        return Promise.resolve(
          new Response(JSON.stringify({ __type: reply.error, message: reply.message ?? reply.error }), { status: 400 }),
        );
      }
      return Promise.resolve(new Response(JSON.stringify(reply), { status: 200 }));
    }),
  );
  return calls;
}

const NEW_PASSWORD = { ChallengeName: "NEW_PASSWORD_REQUIRED", Session: "session-1" };
const MFA_SETUP = { ChallengeName: "MFA_SETUP", Session: "session-2" };
const SECRET = { SecretCode: "JBSWY3DPEHPK3PXP", Session: "session-3" };
// What Cognito returns for a verified code: a session that would complete the sign-in.
const VERIFIED = { Status: "SUCCESS", Session: "session-4" };

function renderPage() {
  const onSignIn = vi.fn();
  render(<SetUp region="us-east-1" clientId="setup-client" onSignIn={onSignIn} />);
  return onSignIn;
}

async function enter(password = "Temporary1!") {
  await userEvent.type(screen.getByLabelText("Email"), "ada@example.test");
  await userEvent.type(screen.getByLabelText("Password"), password);
  await userEvent.click(screen.getByRole("button", { name: "Continue" }));
}

async function choose(first = "Chosen-password-1!", second = first) {
  await userEvent.type(await screen.findByLabelText("New password"), first);
  await userEvent.type(screen.getByLabelText("New password, again"), second);
  await userEvent.click(screen.getByRole("button", { name: "Continue" }));
}

async function code(value = "123456") {
  await userEvent.type(await screen.findByLabelText("2. Enter the 6-digit code the app shows"), value);
  await userEvent.click(screen.getByRole("button", { name: "Verify" }));
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.sessionStorage.clear();
  window.localStorage.clear();
});

describe("a new user's set-up", () => {
  it("makes four calls, in order, and stops when the code is verified", async () => {
    const calls = cognito({
      InitiateAuth: [NEW_PASSWORD],
      RespondToAuthChallenge: [MFA_SETUP],
      AssociateSoftwareToken: [SECRET],
      VerifySoftwareToken: [VERIFIED],
    });
    const onSignIn = renderPage();
    await enter();
    await choose();
    // The QR code names the entry "Assay Insights" with the email typed.
    expect(await screen.findByAltText("QR code for your authenticator app")).toBeInTheDocument();
    await code();
    expect(await screen.findByText(DONE)).toBeInTheDocument();

    expect(calls.map((c) => c.operation)).toEqual([
      "InitiateAuth",
      "RespondToAuthChallenge",
      "AssociateSoftwareToken",
      "VerifySoftwareToken",
    ]);
    expect(calls[0]?.body).toEqual({
      ClientId: "setup-client",
      AuthFlow: "USER_PASSWORD_AUTH",
      AuthParameters: { USERNAME: "ada@example.test", PASSWORD: "Temporary1!" },
    });
    expect(calls[1]?.body).toEqual({
      ClientId: "setup-client",
      ChallengeName: "NEW_PASSWORD_REQUIRED",
      Session: "session-1",
      ChallengeResponses: { USERNAME: "ada@example.test", NEW_PASSWORD: "Chosen-password-1!" },
    });
    // The app's secret and its first code go with the challenge's session, never a token.
    expect(calls[2]?.body).toEqual({ Session: "session-2" });
    expect(calls[3]?.body).toEqual({ Session: "session-3", UserCode: "123456", FriendlyDeviceName: "Assay Insights" });
    // Then the usual sign-in, when the user asks for it.
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(onSignIn).toHaveBeenCalledOnce();
  });

  it("never answers the set-up challenge, which is what would complete the sign-in", async () => {
    const calls = cognito({
      InitiateAuth: [NEW_PASSWORD],
      RespondToAuthChallenge: [MFA_SETUP],
      AssociateSoftwareToken: [SECRET],
      VerifySoftwareToken: [VERIFIED],
    });
    renderPage();
    await enter();
    await choose();
    await code();
    await screen.findByText(DONE);
    const answered = calls.filter((c) => c.operation === "RespondToAuthChallenge").map((c) => c.body.ChallengeName);
    expect(answered).toEqual(["NEW_PASSWORD_REQUIRED"]);
    // The session Cognito returned with the verified code is in no later request.
    expect(JSON.stringify(calls)).not.toContain("session-4");
  });

  it("keeps nothing in the browser's storage, at any step", async () => {
    cognito({
      InitiateAuth: [NEW_PASSWORD],
      RespondToAuthChallenge: [MFA_SETUP],
      AssociateSoftwareToken: [SECRET],
      VerifySoftwareToken: [VERIFIED],
    });
    renderPage();
    await enter();
    expect(window.sessionStorage.length + window.localStorage.length).toBe(0);
    await choose();
    await screen.findByAltText("QR code for your authenticator app");
    expect(window.sessionStorage.length + window.localStorage.length).toBe(0);
    await code();
    await screen.findByText(DONE);
    expect(window.sessionStorage.length + window.localStorage.length).toBe(0);
  });
});

describe("a set-up that is resumed", () => {
  it("goes straight to the app for a user who already chose a password, or whose app was reset", async () => {
    // Cognito answers such a user's own password with the set-up challenge at once.
    const calls = cognito({ InitiateAuth: [MFA_SETUP], AssociateSoftwareToken: [SECRET], VerifySoftwareToken: [VERIFIED] });
    renderPage();
    await enter("Chosen-password-1!");
    await code();
    expect(await screen.findByText(DONE)).toBeInTheDocument();
    expect(calls.map((c) => c.operation)).toEqual(["InitiateAuth", "AssociateSoftwareToken", "VerifySoftwareToken"]);
    expect(screen.queryByLabelText("New password")).not.toBeInTheDocument();
  });

  it("says so, and asks for nothing more, when the account already has an app", async () => {
    const calls = cognito({ InitiateAuth: [{ ChallengeName: "SOFTWARE_TOKEN_MFA", Session: "session-9" }] });
    const onSignIn = renderPage();
    await enter("Chosen-password-1!");
    expect(await screen.findByText(HAS_APP)).toBeInTheDocument();
    // No code is asked for here, and the challenge is not answered.
    expect(calls.map((c) => c.operation)).toEqual(["InitiateAuth"]);
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(onSignIn).toHaveBeenCalledOnce();
  });

  it("does not read or keep tokens if Cognito issues them", async () => {
    // What a pool that does not require MFA would answer.
    const calls = cognito({
      InitiateAuth: [{ AuthenticationResult: { AccessToken: "access-token-x", RefreshToken: "refresh-token-x" } }],
    });
    renderPage();
    await enter("Chosen-password-1!");
    expect(await screen.findByText(NOT_HERE)).toBeInTheDocument();
    expect(calls).toHaveLength(1);
    expect(document.body.textContent).not.toContain("token-x");
    expect(window.sessionStorage.length + window.localStorage.length).toBe(0);
  });
});

describe("what the page says when Cognito refuses", () => {
  it("a wrong email or password: one fixed sentence, and the form stays", async () => {
    cognito({ InitiateAuth: [{ error: "NotAuthorizedException", message: "Incorrect username or password." }] });
    renderPage();
    await enter("wrong");
    expect(await screen.findByTestId("setup-error")).toHaveTextContent(WRONG_PASSWORD);
    expect(screen.getByLabelText("Email")).toHaveValue("ada@example.test");
    // Nothing Cognito said is shown.
    expect(screen.queryByText(/Incorrect username/)).not.toBeInTheDocument();
  });

  it("too many attempts: its own sentence", async () => {
    cognito({ InitiateAuth: [{ error: "NotAuthorizedException", message: "Password attempts exceeded" }] });
    renderPage();
    await enter("wrong");
    expect(await screen.findByTestId("setup-error")).toHaveTextContent(TOO_MANY);
  });

  it("two new passwords that differ: no call is made", async () => {
    const calls = cognito({ InitiateAuth: [NEW_PASSWORD] });
    renderPage();
    await enter();
    await choose("Chosen-password-1!", "Chosen-password-2!");
    expect(await screen.findByTestId("setup-error")).toHaveTextContent(PASSWORDS_DIFFER);
    expect(calls.map((c) => c.operation)).toEqual(["InitiateAuth"]);
  });

  it("a wrong code: the same QR code stays, and the next code can be tried", async () => {
    const calls = cognito({
      InitiateAuth: [MFA_SETUP],
      AssociateSoftwareToken: [SECRET],
      VerifySoftwareToken: [{ error: "EnableSoftwareTokenMFAException", message: "Code mismatch" }, VERIFIED],
    });
    renderPage();
    await enter("Chosen-password-1!");
    await code("000000");
    expect(await screen.findByTestId("setup-error")).toHaveTextContent(WRONG_CODE);
    expect(screen.getByAltText("QR code for your authenticator app")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("2. Enter the 6-digit code the app shows"));
    await code("123456");
    expect(await screen.findByText(DONE)).toBeInTheDocument();
    // One secret was asked for: a wrong code does not start the app's set-up again.
    expect(calls.filter((c) => c.operation === "AssociateSoftwareToken")).toHaveLength(1);
  });

  it.each(["VerifySoftwareToken", "AssociateSoftwareToken", "RespondToAuthChallenge"])(
    "a challenge that expired, at %s: the fixed sentence, and the first step again",
    async (operation) => {
      const expired = { error: "NotAuthorizedException", message: "Invalid session for the user, session is expired." };
      const replies: Record<string, Reply[]> = {
        InitiateAuth: [NEW_PASSWORD],
        RespondToAuthChallenge: [MFA_SETUP],
        AssociateSoftwareToken: [SECRET],
        VerifySoftwareToken: [VERIFIED],
      };
      replies[operation] = [expired];
      cognito(replies);
      renderPage();
      await enter();
      await choose();
      if (operation === "VerifySoftwareToken") await code();
      expect(await screen.findByTestId("setup-error")).toHaveTextContent(SETUP_EXPIRED);
      // Back at the first step, with the email kept and no password, secret or code on the page.
      expect(screen.getByLabelText("Email")).toHaveValue("ada@example.test");
      expect(screen.getByLabelText("Password")).toHaveValue("");
      expect(screen.queryByAltText("QR code for your authenticator app")).not.toBeInTheDocument();
      expect(document.body.textContent).not.toContain(SECRET.SecretCode);
    },
  );

  it("after an expiry, the new password resumes at the app", async () => {
    const calls = cognito({
      InitiateAuth: [NEW_PASSWORD, MFA_SETUP],
      RespondToAuthChallenge: [MFA_SETUP],
      AssociateSoftwareToken: [SECRET, { SecretCode: "KRSXG5CTMVRXEZLU", Session: "session-7" }],
      VerifySoftwareToken: [{ error: "NotAuthorizedException" }, VERIFIED],
    });
    renderPage();
    await enter();
    await choose();
    await code();
    await screen.findByTestId("setup-error");
    await userEvent.type(screen.getByLabelText("Password"), "Chosen-password-1!");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    await code("654321");
    expect(await screen.findByText(DONE)).toBeInTheDocument();
    // The second secret's session carried the second code.
    expect(calls.at(-1)?.body).toEqual({ Session: "session-7", UserCode: "654321", FriendlyDeviceName: "Assay Insights" });
  });
});

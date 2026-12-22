/**
 * The tenant portal's set-up page (owner, 2026-12-21): where a new user chooses a password and
 * sets up an authenticator app, so that the app's entry is named "Assay Insights" with the
 * user's email. Cognito's own set-up page names the entry after the pool's sign-in address.
 *
 * The page talks to Cognito's public API with the tenant pool's set-up client, which allows
 * the plain password flow and nothing else. **It stops when the app's first code is verified.**
 * It never completes the sign-in and never holds a token: the user then signs in the usual
 * way, with the password and a code.
 *
 * This file is the page's words and rules, with no React in it.
 */

import { CognitoError } from "./cognito";
import type { ActivePool } from "./config";

/** The page's path on the tenant portal. The invitation links to it
 * (infra/assay_infra/invitation.py, SETUP_PATH). */
export const SETUP_PATH = "/setup";

export function setupUrl(host: string): string {
  return `https://${host}${SETUP_PATH}`;
}

/** The set-up page exists on the tenant portal alone, and only when the stack has given the
 * pool a set-up client. */
export function setupClient(pool: ActivePool | null): string | null {
  return pool?.kind === "tenant" && pool.setupClientId ? pool.setupClientId : null;
}

export type SetupStep = "enter" | "password" | "app" | "done" | "has-app" | "not-here";

// Cognito gives a challenge's session 15 minutes (the client's setting, the longest AWS
// allows). After that every call with it is refused, and the set-up starts again.
export const SETUP_EXPIRED =
  "This set-up was open for too long and has expired. Start again with your email and password. " +
  "If you already chose a new password, use that one. If your app already lists Assay Insights " +
  "from this attempt, delete that entry: you will scan a new code.";
export const WRONG_PASSWORD =
  "That email or password is not right. If you already chose a new password on this page, use " +
  "that one. If your temporary password is more than a few days old, ask your administrator to " +
  "send the invitation again.";
export const TOO_MANY = "Too many attempts. Wait a few minutes and try again.";
export const WRONG_CODE = "That code did not match. Check the time on your phone and enter the next code the app shows.";
export const PASSWORD_RULES =
  "The new password does not meet the password rules: at least 12 characters with upper and lower " +
  "case letters, a number and a symbol.";
export const PASSWORDS_DIFFER = "The two passwords are not the same.";
export const SOMETHING_WRONG = "Something went wrong. Try again.";
export const HAS_APP =
  "This account already has an authenticator app. Sign in with your password and a code from the app.";
export const NOT_HERE = "This account cannot be set up on this page. Sign in instead.";
export const DONE =
  "Your authenticator app is set up. Now sign in with your email, your password and a 6-digit code from the app.";

export interface SetupFailure {
  message: string;
  /** The challenge is over: back to the first step. */
  restart: boolean;
}

/** What to say after a call to Cognito failed at this step, and whether to start again.
 * Fixed sentences: nothing Cognito said is shown. */
export function setupFailure(step: SetupStep, error: unknown): SetupFailure {
  if (!(error instanceof CognitoError)) return { message: SOMETHING_WRONG, restart: false };
  const tooMany =
    error.code === "LimitExceededException" ||
    error.code === "TooManyRequestsException" ||
    /attempts exceeded/i.test(error.message);
  if (tooMany) return { message: TOO_MANY, restart: false };
  switch (error.code) {
    case "NotAuthorizedException":
    case "UserNotFoundException":
      // At the first step it is the email or the password. At a later one the email and the
      // password were already accepted, so it is the challenge's session that has ended.
      return step === "enter"
        ? { message: WRONG_PASSWORD, restart: false }
        : { message: SETUP_EXPIRED, restart: true };
    case "InvalidPasswordException":
    case "PasswordHistoryPolicyViolationException":
      return { message: PASSWORD_RULES, restart: false };
    case "CodeMismatchException":
    case "EnableSoftwareTokenMFAException":
      return { message: WRONG_CODE, restart: false };
    case "ExpiredCodeException":
    case "InvalidSessionException":
      return { message: SETUP_EXPIRED, restart: true };
    default:
      return { message: SOMETHING_WRONG, restart: false };
  }
}

export const isCode = (value: string): boolean => /^\d{6}$/.test(value.trim());

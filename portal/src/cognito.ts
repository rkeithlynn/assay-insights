/**
 * Cognito user API calls made with the signed-in user's own access token (scope
 * aws.cognito.signin.user.admin). They go straight to Cognito, so a password never passes
 * through the Assay Insights API (owner decision D3, build step 5).
 *
 * - ChangePassword (user menu), followed by `POST /api/auth/password-changed` for the audit.
 * - AssociateSoftwareToken, VerifySoftwareToken and SetUserMFAPreference: TOTP setup, which
 *   managed login does not offer when the pool's MFA is optional (the tenant pool).
 *
 * And, with no token at all, the set-up page's calls (owner, 2026-12-21; `setup.ts`): a first
 * sign-in on the tenant pool's set-up client, as far as the authenticator app's first code.
 * **Nothing here completes that sign-in or reads a token**: no call answers the `MFA_SETUP`
 * challenge, and an answer that carries tokens is reported as such with the tokens unread.
 */

export class CognitoError extends Error {
  constructor(
    readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "CognitoError";
  }
}

type Body = Record<string, unknown>;

async function cognito(region: string, operation: string, body: Body): Promise<Body> {
  const response = await fetch(`https://cognito-idp.${region}.amazonaws.com/`, {
    method: "POST",
    headers: {
      "Content-Type": "application/x-amz-json-1.1",
      "X-Amz-Target": `AWSCognitoIdentityProviderService.${operation}`,
    },
    body: JSON.stringify(body),
  });
  const payload = (await response.json().catch(() => ({}))) as Body;
  if (!response.ok) {
    const type = typeof payload.__type === "string" ? payload.__type : "UnknownError";
    const code = type.split("#").pop() ?? type;
    throw new CognitoError(code, typeof payload.message === "string" ? payload.message : code);
  }
  return payload;
}

export async function changePassword(
  region: string,
  accessToken: string,
  previous: string,
  proposed: string,
): Promise<void> {
  await cognito(region, "ChangePassword", {
    AccessToken: accessToken,
    PreviousPassword: previous,
    ProposedPassword: proposed,
  });
}

/** Starts TOTP setup; returns the shared secret to show as a QR code. */
export async function associateSoftwareToken(region: string, accessToken: string): Promise<string> {
  const result = await cognito(region, "AssociateSoftwareToken", { AccessToken: accessToken });
  if (typeof result.SecretCode !== "string") throw new CognitoError("NoSecret", "No secret returned");
  return result.SecretCode;
}

export async function verifySoftwareToken(
  region: string,
  accessToken: string,
  code: string,
): Promise<void> {
  const result = await cognito(region, "VerifySoftwareToken", {
    AccessToken: accessToken,
    UserCode: code,
    FriendlyDeviceName: "Assay Insights",
  });
  if (result.Status !== "SUCCESS") throw new CognitoError("CodeMismatchException", "Wrong code");
  await cognito(region, "SetUserMFAPreference", {
    AccessToken: accessToken,
    SoftwareTokenMfaSettings: { Enabled: true, PreferredMfa: true },
  });
}

/** What Cognito answered to a step of the set-up page's sign-in. Never a token. */
export type SetupAnswer =
  | { kind: "new-password"; session: string }
  | { kind: "mfa-setup"; session: string }
  // The account already has an authenticator app: Cognito asks for its code.
  | { kind: "has-app" }
  // Tokens were issued (a pool that does not require MFA). They are not read or kept.
  | { kind: "signed-in" }
  | { kind: "other" };

function setupAnswer(result: Body): SetupAnswer {
  const session = typeof result.Session === "string" ? result.Session : "";
  if (result.ChallengeName === "NEW_PASSWORD_REQUIRED" && session) return { kind: "new-password", session };
  if (result.ChallengeName === "MFA_SETUP" && session) return { kind: "mfa-setup", session };
  if (result.ChallengeName === "SOFTWARE_TOKEN_MFA") return { kind: "has-app" };
  if (result.AuthenticationResult !== undefined) return { kind: "signed-in" };
  return { kind: "other" };
}

/** The email and a password (the temporary one, or the one already chosen), on the set-up
 * client: the plain password flow, over TLS to Cognito, where Cognito's own page sends it. */
export async function startSetup(
  region: string,
  clientId: string,
  email: string,
  password: string,
): Promise<SetupAnswer> {
  return setupAnswer(
    await cognito(region, "InitiateAuth", {
      ClientId: clientId,
      AuthFlow: "USER_PASSWORD_AUTH",
      AuthParameters: { USERNAME: email, PASSWORD: password },
    }),
  );
}

/** The new password, in answer to the new-password challenge. */
export async function chooseSetupPassword(
  region: string,
  clientId: string,
  session: string,
  email: string,
  password: string,
): Promise<SetupAnswer> {
  return setupAnswer(
    await cognito(region, "RespondToAuthChallenge", {
      ClientId: clientId,
      ChallengeName: "NEW_PASSWORD_REQUIRED",
      Session: session,
      ChallengeResponses: { USERNAME: email, NEW_PASSWORD: password },
    }),
  );
}

/** A secret for the authenticator app, asked for with the set-up challenge's session. */
export async function associateForSetup(
  region: string,
  session: string,
): Promise<{ secret: string; session: string }> {
  const result = await cognito(region, "AssociateSoftwareToken", { Session: session });
  if (typeof result.SecretCode !== "string" || typeof result.Session !== "string") {
    throw new CognitoError("NoSecret", "No secret returned");
  }
  return { secret: result.SecretCode, session: result.Session };
}

/** The app's first code. **The set-up ends here**: the session Cognito returns would
 * complete the sign-in, and it is not read. */
export async function verifyForSetup(region: string, session: string, code: string): Promise<void> {
  const result = await cognito(region, "VerifySoftwareToken", {
    Session: session,
    UserCode: code,
    FriendlyDeviceName: "Assay Insights",
  });
  if (result.Status !== "SUCCESS") throw new CognitoError("CodeMismatchException", "Wrong code");
}

/** The otpauth URI an authenticator app scans. */
export function totpUri(secret: string, account: string): string {
  const issuer = "Assay Insights";
  const label = encodeURIComponent(`${issuer}:${account}`);
  const params = new URLSearchParams({ secret, issuer });
  return `otpauth://totp/${label}?${params.toString()}`;
}

export function cognitoMessage(error: unknown): string {
  if (!(error instanceof CognitoError)) return "Something went wrong. Try again.";
  switch (error.code) {
    case "NotAuthorizedException":
      return "The current password is wrong, or your session has ended.";
    case "InvalidPasswordException":
      return "The new password does not meet the password rules: at least 12 characters with upper and lower case letters, a number and a symbol, and not one of your last 5.";
    case "LimitExceededException":
    case "TooManyRequestsException":
      return "Too many attempts. Wait a few minutes and try again.";
    case "CodeMismatchException":
    case "EnableSoftwareTokenMFAException":
      return "That code did not match. Check the time on your device and try the next code.";
    default:
      return "Something went wrong. Try again.";
  }
}

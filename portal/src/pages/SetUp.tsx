/**
 * The tenant portal's set-up page (owner, 2026-12-21; `setup.ts` has its words and rules).
 *
 * A new user enters their email and temporary password, chooses a password, scans a QR code
 * and enters the app's first code. The QR code is drawn in the browser and names the entry
 * "Assay Insights" with the user's email; the secret goes nowhere but Cognito and the app.
 *
 * - **It stops when the code is verified.** Nothing here completes the sign-in, and no token
 *   is asked for, read or stored. The user then signs in the usual way.
 * - It also serves a user who chose a password here and left (the temporary password is then
 *   refused, and the new one resumes at the app), and a user whose authenticator an admin
 *   reset (their own password resumes at the app).
 * - A challenge lasts 15 minutes at Cognito. After that the page says so and starts again.
 * - Passwords are held only until the call that needs them has been made.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { type SyntheticEvent, useCallback, useMemo, useState } from "react";

import {
  associateForSetup,
  chooseSetupPassword,
  type SetupAnswer,
  startSetup,
  totpUri,
  verifyForSetup,
} from "../cognito";
import {
  DONE,
  HAS_APP,
  isCode,
  NOT_HERE,
  PASSWORDS_DIFFER,
  setupFailure,
  type SetupStep,
} from "../setup";
import { qrDataUrl } from "./MfaSetup";

export function SetUp({
  region,
  clientId,
  onSignIn,
}: {
  region: string;
  clientId: string;
  /** Leaves the page for the usual sign-in. */
  onSignIn: () => void;
}) {
  const [step, setStep] = useState<SetupStep>("enter");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [chosen, setChosen] = useState("");
  const [again, setAgain] = useState("");
  const [session, setSession] = useState("");
  const [secret, setSecret] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const qr = useMemo(() => (secret ? qrDataUrl(totpUri(secret, email.trim())) : null), [secret, email]);

  /** Back to the first step, with nothing of the attempt kept but the email. */
  const restart = useCallback((message: string) => {
    setStep("enter");
    setPassword("");
    setChosen("");
    setAgain("");
    setSession("");
    setSecret("");
    setCode("");
    setError(message);
  }, []);

  const failed = useCallback(
    (at: SetupStep, caught: unknown) => {
      const failure = setupFailure(at, caught);
      if (failure.restart) restart(failure.message);
      else setError(failure.message);
    },
    [restart],
  );

  /** What Cognito asked for next. The app's secret is asked for as soon as it may be. */
  const follow = useCallback(
    async (answer: SetupAnswer) => {
      switch (answer.kind) {
        case "new-password":
          setSession(answer.session);
          setStep("password");
          return;
        case "mfa-setup": {
          const associated = await associateForSetup(region, answer.session);
          setSecret(associated.secret);
          setSession(associated.session);
          setStep("app");
          return;
        }
        case "has-app":
          setSession("");
          setStep("has-app");
          return;
        default:
          // Tokens, or a challenge this page does not answer: nothing of it is kept.
          setSession("");
          setStep("not-here");
      }
    },
    [region],
  );

  const run = useCallback(
    async (at: SetupStep, work: () => Promise<void>) => {
      setBusy(true);
      setError(null);
      try {
        await work();
      } catch (caught) {
        failed(at, caught);
      } finally {
        setBusy(false);
      }
    },
    [failed],
  );

  const enter = (event: SyntheticEvent) => {
    event.preventDefault();
    if (!email.trim() || !password) return;
    void run("enter", async () => {
      const answer = await startSetup(region, clientId, email.trim(), password);
      setPassword("");
      // "app", not "enter": the email and password were accepted, so a refusal from here on
      // is the challenge's own.
      await follow(answer).catch((caught: unknown) => failed("app", caught));
    });
  };

  const choose = (event: SyntheticEvent) => {
    event.preventDefault();
    if (!chosen) return;
    if (chosen !== again) {
      setError(PASSWORDS_DIFFER);
      return;
    }
    void run("password", async () => {
      const answer = await chooseSetupPassword(region, clientId, session, email.trim(), chosen);
      setChosen("");
      setAgain("");
      await follow(answer).catch((caught: unknown) => failed("app", caught));
    });
  };

  const verify = (event: SyntheticEvent) => {
    event.preventDefault();
    if (!isCode(code)) return;
    void run("app", async () => {
      await verifyForSetup(region, session, code.trim());
      // Verified: the set-up ends here. The challenge's session and the secret are dropped.
      setSession("");
      setSecret("");
      setCode("");
      setStep("done");
    });
  };

  const signIn = (
    <Button variant="primary" onClick={onSignIn}>
      Sign in
    </Button>
  );

  return (
    <Container header={<Header variant="h1">Set up your account</Header>}>
      <SpaceBetween size="l">
        {error && (
          <Alert type="error" data-testid="setup-error">
            {error}
          </Alert>
        )}
        {step === "enter" && (
          <form onSubmit={enter}>
            <SpaceBetween size="m">
              <Box>
                Enter the email and temporary password from your invitation. If you already chose a new
                password on this page, enter that one.
              </Box>
              <FormField label="Email">
                <Input
                  value={email}
                  type="email"
                  autoComplete="username"
                  onChange={({ detail }) => setEmail(detail.value)}
                />
              </FormField>
              <FormField label="Password">
                <Input
                  value={password}
                  type="password"
                  autoComplete="current-password"
                  onChange={({ detail }) => setPassword(detail.value)}
                />
              </FormField>
              <SpaceBetween direction="horizontal" size="xs">
                <Button variant="primary" loading={busy} disabled={!email.trim() || !password}>
                  Continue
                </Button>
                <Button variant="link" formAction="none" onClick={onSignIn}>
                  Sign in instead
                </Button>
              </SpaceBetween>
            </SpaceBetween>
          </form>
        )}
        {step === "password" && (
          <form onSubmit={choose}>
            <SpaceBetween size="m">
              <Box>
                Choose a new password: at least 12 characters, with upper and lower case letters, a number
                and a symbol.
              </Box>
              <FormField label="New password">
                <Input
                  value={chosen}
                  type="password"
                  autoComplete="new-password"
                  onChange={({ detail }) => setChosen(detail.value)}
                />
              </FormField>
              <FormField label="New password, again">
                <Input
                  value={again}
                  type="password"
                  autoComplete="new-password"
                  onChange={({ detail }) => setAgain(detail.value)}
                />
              </FormField>
              <Button variant="primary" loading={busy} disabled={!chosen || !again}>
                Continue
              </Button>
            </SpaceBetween>
          </form>
        )}
        {step === "app" && (
          <>
            <Box>
              1. Scan this code with an authenticator app on your phone (for example Microsoft Authenticator,
              Google Authenticator or 1Password). The app will list it as Assay Insights with your email.
            </Box>
            {qr && <img src={qr} alt="QR code for your authenticator app" width={220} height={220} />}
            <ExpandableSection headerText="Can't scan the code?">
              <Box variant="code">{secret}</Box>
            </ExpandableSection>
            <form onSubmit={verify}>
              <FormField label="2. Enter the 6-digit code the app shows">
                <SpaceBetween direction="horizontal" size="xs">
                  <Input
                    value={code}
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    onChange={({ detail }) => setCode(detail.value)}
                  />
                  <Button variant="primary" loading={busy} disabled={!isCode(code)}>
                    Verify
                  </Button>
                </SpaceBetween>
              </FormField>
            </form>
          </>
        )}
        {step === "done" && (
          <>
            <Alert type="success" header="Your account is set up">
              {DONE}
            </Alert>
            {signIn}
          </>
        )}
        {step === "has-app" && (
          <>
            <Alert type="info">{HAS_APP}</Alert>
            {signIn}
          </>
        )}
        {step === "not-here" && (
          <>
            <Alert type="info">{NOT_HERE}</Alert>
            {signIn}
          </>
        )}
      </SpaceBetween>
    </Container>
  );
}

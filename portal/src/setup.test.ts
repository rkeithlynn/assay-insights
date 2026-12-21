import { describe, expect, it } from "vitest";

import { CognitoError } from "./cognito";
import source from "./cognito.ts?raw";
import type { ActivePool } from "./config";
import { parseConfig, poolFor } from "./config";
import {
  isCode,
  PASSWORD_RULES,
  SETUP_EXPIRED,
  SETUP_PATH,
  setupClient,
  setupFailure,
  setupUrl,
  SOMETHING_WRONG,
  TOO_MANY,
  WRONG_CODE,
  WRONG_PASSWORD,
} from "./setup";

const pool = (over: Partial<ActivePool>): ActivePool => ({
  kind: "tenant",
  userPoolId: "us-east-1_T",
  clientId: "portal-client",
  loginUrl: "https://signin.example.test",
  region: "us-east-1",
  host: "portal.example.test",
  idleTimeoutMinutes: 30,
  ...over,
});

describe("where the set-up page is", () => {
  it("is on the tenant portal, at /setup", () => {
    expect(SETUP_PATH).toBe("/setup");
    expect(setupUrl("portal.example.test")).toBe("https://portal.example.test/setup");
  });

  it("exists only for a tenant pool that has a set-up client", () => {
    expect(setupClient(pool({ setupClientId: "setup-client" }))).toBe("setup-client");
    expect(setupClient(pool({}))).toBeNull();
    expect(setupClient(pool({ kind: "platform", setupClientId: "setup-client" }))).toBeNull();
    expect(setupClient(null)).toBeNull();
  });

  it("config.json gives the tenant pool its set-up client, and both portals the tenant host", () => {
    const config = parseConfig({
      region: "us-east-1",
      hosts: { tenant: "portal.example.test", admin: "admin.portal.example.test" },
      pools: {
        tenant: {
          userPoolId: "us-east-1_T",
          clientId: "tenant-client",
          loginUrl: "https://t.example.test",
          setupClientId: "setup-client",
        },
        platform: { userPoolId: "us-east-1_P", clientId: "platform-client", loginUrl: "https://p.example.test" },
      },
    });
    expect(setupClient(poolFor(config, "portal.example.test"))).toBe("setup-client");
    const admin = poolFor(config, "admin.portal.example.test");
    expect(setupClient(admin)).toBeNull();
    expect(admin.tenantHost).toBe("portal.example.test");
  });

  it("a set-up client that is not a name is refused with the rest of the config", () => {
    const raw = (setupClientId: unknown) => ({
      region: "us-east-1",
      hosts: { tenant: "t", admin: "a" },
      pools: {
        tenant: { userPoolId: "p", clientId: "c", loginUrl: "https://t.example.test", setupClientId },
        platform: { userPoolId: "p", clientId: "c", loginUrl: "https://p.example.test" },
      },
    });
    expect(() => parseConfig(raw(""))).toThrow();
    expect(() => parseConfig(raw(7))).toThrow();
    expect(parseConfig(raw("s")).pools.tenant.setupClientId).toBe("s");
  });
});

describe("what a refusal means at each step", () => {
  const refused = (code: string, message = code) => new CognitoError(code, message);

  it("at the first step it is the email or the password; later it is the challenge that ended", () => {
    expect(setupFailure("enter", refused("NotAuthorizedException"))).toEqual({ message: WRONG_PASSWORD, restart: false });
    expect(setupFailure("enter", refused("UserNotFoundException"))).toEqual({ message: WRONG_PASSWORD, restart: false });
    for (const step of ["password", "app"] as const) {
      expect(setupFailure(step, refused("NotAuthorizedException"))).toEqual({ message: SETUP_EXPIRED, restart: true });
    }
  });

  it("the lockout has its own sentence, at any step, and never restarts", () => {
    for (const step of ["enter", "password", "app"] as const) {
      expect(setupFailure(step, refused("NotAuthorizedException", "Password attempts exceeded"))).toEqual({
        message: TOO_MANY,
        restart: false,
      });
      expect(setupFailure(step, refused("LimitExceededException"))).toEqual({ message: TOO_MANY, restart: false });
      expect(setupFailure(step, refused("TooManyRequestsException"))).toEqual({ message: TOO_MANY, restart: false });
    }
  });

  it("a password the pool refuses, and a code that does not match, keep the step", () => {
    expect(setupFailure("password", refused("InvalidPasswordException"))).toEqual({ message: PASSWORD_RULES, restart: false });
    expect(setupFailure("app", refused("CodeMismatchException"))).toEqual({ message: WRONG_CODE, restart: false });
    expect(setupFailure("app", refused("EnableSoftwareTokenMFAException"))).toEqual({ message: WRONG_CODE, restart: false });
  });

  it("anything else, and anything that is not Cognito's answer, is one plain sentence", () => {
    expect(setupFailure("app", refused("InternalErrorException"))).toEqual({ message: SOMETHING_WRONG, restart: false });
    expect(setupFailure("enter", new TypeError("Failed to fetch"))).toEqual({ message: SOMETHING_WRONG, restart: false });
  });

  it("no sentence repeats what Cognito said", () => {
    const said = "a message from Cognito with an address in it: someone@example.test";
    for (const code of ["NotAuthorizedException", "InvalidPasswordException", "CodeMismatchException", "Other"]) {
      for (const step of ["enter", "password", "app"] as const) {
        expect(setupFailure(step, refused(code, said)).message).not.toContain("someone@example.test");
      }
    }
  });

  it("a code is six digits", () => {
    expect(isCode("123456")).toBe(true);
    expect(isCode(" 123456 ")).toBe(true);
    for (const not of ["12345", "1234567", "12345a", ""]) expect(isCode(not)).toBe(false);
  });
});

describe("the calls the set-up page can make", () => {
  it("answers one challenge only, the new password's; never the set-up challenge", () => {
    const answered = [...source.matchAll(/ChallengeName: "([A-Z_]+)"/g)].map((m) => m[1]);
    expect(answered).toEqual(["NEW_PASSWORD_REQUIRED"]);
    expect(source.match(/"RespondToAuthChallenge"/g)).toHaveLength(1);
  });

  it("reads no token out of an answer", () => {
    // The one mention is the test for their presence.
    expect(source.match(/AuthenticationResult/g)).toHaveLength(1);
    expect(source).toContain("result.AuthenticationResult !== undefined");
    for (const token of ["AccessToken:", "IdToken", "RefreshToken"]) {
      const setup = source.slice(source.indexOf("export type SetupAnswer"), source.indexOf("/** The otpauth URI"));
      expect(setup).not.toContain(token);
    }
  });

  it("uses the plain password flow and no other", () => {
    expect([...source.matchAll(/AuthFlow: "([A-Z_]+)"/g)].map((m) => m[1])).toEqual(["USER_PASSWORD_AUTH"]);
  });
});

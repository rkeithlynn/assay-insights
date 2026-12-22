/**
 * Where the set-up page shows (owner, 2026-12-21): at /setup on the tenant portal, when the
 * stack has given the pool a set-up client; nowhere else. And how it hands over to the usual
 * sign-in.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const manager = vi.hoisted(() => ({
  signinRedirectCallback: vi.fn(),
  getUser: vi.fn(),
  signinSilent: vi.fn(),
  removeUser: vi.fn(),
  revokeTokens: vi.fn(),
  signinRedirect: vi.fn(),
  events: { addUserLoaded: vi.fn(), addSilentRenewError: vi.fn(), addAccessTokenExpired: vi.fn() },
}));
const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("./api/client", async (actual) => ({
  ...(await actual<typeof import("./api/client")>()),
  apiClient: () => api,
}));
const redirectTo = vi.hoisted(() => vi.fn());
vi.mock("./auth", async (actual) => ({
  ...(await actual<typeof import("./auth")>()),
  userManager: () => manager,
  redirectTo,
}));
const active = vi.hoisted((): { pool: Record<string, unknown> } => ({ pool: {} }));
vi.mock("./config", async (actual) => ({
  ...(await actual<typeof import("./config")>()),
  loadConfig: () => Promise.resolve({}),
  poolFor: () => active.pool,
}));
vi.mock("./App", () => ({ App: () => <p>signed in</p> }));

import { SIGN_IN_MARK_KEY } from "./auth";
import { Root } from "./Root";

const TENANT = {
  kind: "tenant",
  region: "us-east-1",
  host: "portal.example.test",
  loginUrl: "https://signin.example.test",
  clientId: "portal-client",
  idleTimeoutMinutes: 30,
};

beforeEach(() => {
  manager.getUser.mockResolvedValue(null);
});

afterEach(() => {
  vi.clearAllMocks();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/");
});

describe("the set-up page", () => {
  it("shows at /setup on the tenant portal, and reads no session to do it", async () => {
    active.pool = { ...TENANT, setupClientId: "setup-client" };
    window.history.replaceState(null, "", "/setup");
    render(<Root />);
    expect(await screen.findByRole("heading", { name: "Set up your account" })).toBeInTheDocument();
    expect(manager.getUser).not.toHaveBeenCalled();
    expect(api.GET).not.toHaveBeenCalled();
    expect(window.location.pathname).toBe("/setup");
  });

  it("hands over to the usual sign-in, through Cognito's logout first, from the portal's root", async () => {
    active.pool = { ...TENANT, setupClientId: "setup-client" };
    window.history.replaceState(null, "", "/setup");
    render(<Root />);
    await userEvent.click(await screen.findByRole("button", { name: "Sign in instead" }));
    expect(window.location.pathname).toBe("/");
    expect(redirectTo).toHaveBeenCalledOnce();
    expect(String(redirectTo.mock.calls[0]?.[0])).toContain("https://signin.example.test/logout");
    expect(window.sessionStorage.getItem(SIGN_IN_MARK_KEY)).not.toBeNull();
  });

  it("is not there for a tenant pool with no set-up client: the path means nothing", async () => {
    active.pool = { ...TENANT };
    window.history.replaceState(null, "", "/setup");
    render(<Root />);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByText("Set up your account")).not.toBeInTheDocument();
    expect(window.location.pathname).toBe("/");
  });

  it("is not there on the admin portal, whatever its config says", async () => {
    active.pool = { ...TENANT, kind: "platform", setupClientId: "setup-client" };
    window.history.replaceState(null, "", "/setup");
    render(<Root />);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByText("Set up your account")).not.toBeInTheDocument();
    expect(window.location.pathname).toBe("/");
  });
});

describe("the sign-in screen", () => {
  it("links to the set-up page on the tenant portal", async () => {
    active.pool = { ...TENANT, setupClientId: "setup-client" };
    render(<Root />);
    const link = await screen.findByRole("link", { name: "Set up your account" });
    expect(link).toHaveAttribute("href", "/setup");
  });

  it("has no such link where there is no set-up page", async () => {
    active.pool = { ...TENANT, kind: "platform" };
    render(<Root />);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Set up your account" })).not.toBeInTheDocument();
  });
});

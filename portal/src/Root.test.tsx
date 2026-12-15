import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ErrorResponse } from "oidc-client-ts";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  GET: vi.fn(),
  POST: vi.fn(),
}));
const manager = vi.hoisted(() => ({
  signinRedirectCallback: vi.fn(),
  getUser: vi.fn(),
  signinSilent: vi.fn(),
  removeUser: vi.fn(),
  revokeTokens: vi.fn(),
  signinRedirect: vi.fn(),
  events: { addUserLoaded: vi.fn(), addSilentRenewError: vi.fn(), addAccessTokenExpired: vi.fn() },
}));

// What the portal hands the API client to call when the API says a session is too old.
const hooks = vi.hoisted(() => ({ sessionExpired: undefined as (() => void) | undefined }));
vi.mock("./api/client", async (actual) => ({
  ...(await actual<typeof import("./api/client")>()),
  apiClient: (_token: unknown, onSessionExpired?: () => void) => {
    hooks.sessionExpired = onSessionExpired;
    return api;
  },
}));
const redirectTo = vi.hoisted(() => vi.fn());
vi.mock("./auth", async (actual) => ({
  ...(await actual<typeof import("./auth")>()),
  userManager: () => manager,
  redirectTo,
}));
vi.mock("./config", async (actual) => ({
  ...(await actual<typeof import("./config")>()),
  loadConfig: () => Promise.resolve({}),
  poolFor: () => ({ kind: "tenant", region: "us-east-1", host: "portal.example.test", idleTimeoutMinutes: 30 }),
}));
vi.mock("./App", async () => {
  const { useSession } = await import("./session");
  return {
    App: () => {
      const { signOut } = useSession();
      return (
        <>
          <p>signed in</p>
          <button onClick={() => void signOut()}>Sign out</button>
        </>
      );
    },
  };
});

import {
  IDLE_NOTE_KEY,
  Root,
  SESSION_ENDED,
  SIGN_IN_NOT_COMPLETED,
  SIGNED_OUT_ELSEWHERE,
  signedOutIdle,
} from "./Root";
import { SIGN_IN_MARK_KEY, SIGN_IN_MARK_MS } from "./auth";
import { SIGN_OUT_CHANNEL } from "./signout";

const ME = {
  mfa_required: false,
  pool: "tenant",
  role: "tenant-user",
  tenant: { id: "00000000-0000-4000-8000-000000000001", name: "Example Tenant" },
  user: { id: "00000000-0000-4000-8000-000000000002", name: "Ada", email: "ada@example.test" },
};
const USER = { expired: false, access_token: "token", refresh_token: "refresh" };
const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });

const sessionStarts = () => api.POST.mock.calls.filter(([path]) => path === "/api/auth/session-started");

// Another tab of the same portal, as the browser would see it.
let otherTab: BroadcastChannel;
let heardByOtherTab: unknown[];

beforeEach(() => {
  api.GET.mockImplementation(() => ok(ME));
  api.POST.mockImplementation(() => ok(undefined));
  manager.signinRedirectCallback.mockResolvedValue(USER);
  manager.getUser.mockResolvedValue(USER);
  manager.revokeTokens.mockResolvedValue(undefined);
  manager.removeUser.mockResolvedValue(undefined);
  heardByOtherTab = [];
  otherTab = new BroadcastChannel(SIGN_OUT_CHANNEL);
  otherTab.onmessage = (event: MessageEvent<unknown>) => heardByOtherTab.push(event.data);
});

afterEach(() => {
  otherTab.close();
  vi.clearAllMocks();
  window.sessionStorage.removeItem(SIGN_IN_MARK_KEY);
  window.history.replaceState(null, "", "/");
});

const posts = (path: string) => api.POST.mock.calls.filter(([p]) => p === path);
const settle = () => new Promise((resolve) => setTimeout(resolve, 50));

describe("session start", () => {
  it("is reported once after a sign-in redirect", async () => {
    window.history.replaceState(null, "", "/auth/callback?code=abc&state=xyz");
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    expect(manager.signinRedirectCallback).toHaveBeenCalledOnce();
    expect(sessionStarts()).toHaveLength(1);
    // The callback's code leaves the address bar.
    expect(window.location.pathname).toBe("/");
  });

  it("is not reported when a signed-in tab reloads", async () => {
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    expect(manager.getUser).toHaveBeenCalledOnce();
    expect(sessionStarts()).toHaveLength(0);
  });

  it("is not reported when the account check refuses the user", async () => {
    window.history.replaceState(null, "", "/auth/callback?code=abc&state=xyz");
    api.GET.mockImplementation(() =>
      Promise.resolve({ error: { detail: "tenant_suspended" }, response: { ok: false, status: 403 } }),
    );
    render(<Root />);
    expect(await screen.findByText("Access refused")).toBeInTheDocument();
    expect(sessionStarts()).toHaveLength(0);
  });

  it("never holds up the sign-in when the report fails", async () => {
    window.history.replaceState(null, "", "/auth/callback?code=abc&state=xyz");
    api.POST.mockImplementation(() => Promise.reject(new TypeError("network down")));
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    expect(sessionStarts()).toHaveLength(1);
  });
});

describe("sign-out across tabs", () => {
  it("tells the portal's other tabs, and the tab that signed out ignores its own message", async () => {
    render(<Root />);
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    await vi.waitFor(() => expect(redirectTo).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(heardByOtherTab).toEqual([{ type: "signed-out", reason: "user" }]));
    // This tab: one sign-out row, its own refresh token revoked once, then Cognito's logout.
    expect(posts("/api/auth/signed-out")).toHaveLength(1);
    expect(manager.revokeTokens).toHaveBeenCalledExactlyOnceWith(["refresh_token"]);
    expect(String(redirectTo.mock.calls[0]?.[0])).toContain("/logout?");
    await settle();
    expect(manager.revokeTokens).toHaveBeenCalledOnce();
  });

  it("ends this tab's session when another tab signs out", async () => {
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    otherTab.postMessage({ type: "signed-out" });
    expect(await screen.findByText(SIGNED_OUT_ELSEWHERE)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    // Its own refresh token revoked and its tokens cleared...
    expect(manager.revokeTokens).toHaveBeenCalledExactlyOnceWith(["refresh_token"]);
    expect(manager.removeUser).toHaveBeenCalledOnce();
    // ...but no second sign-out row, and no trip to Cognito's logout from this tab.
    expect(posts("/api/auth/signed-out")).toHaveLength(0);
    expect(redirectTo).not.toHaveBeenCalled();
  });

  it("still ends this tab's session if the revocation fails", async () => {
    manager.revokeTokens.mockRejectedValue(new Error("offline"));
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    otherTab.postMessage({ type: "signed-out" });
    expect(await screen.findByText(SIGNED_OUT_ELSEWHERE)).toBeInTheDocument();
    expect(manager.removeUser).toHaveBeenCalledOnce();
  });

  it("says why when another tab signed out for inactivity", async () => {
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    otherTab.postMessage({ type: "signed-out", reason: "idle_timeout" });
    expect(await screen.findByText(signedOutIdle(30))).toBeInTheDocument();
    expect(posts("/api/auth/signed-out")).toHaveLength(0);
  });

  it.each([{ type: "something-else" }, "signed-out", null, 42])("ignores any other message (%j)", async (data) => {
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    otherTab.postMessage(data);
    await settle();
    expect(screen.getByText("signed in")).toBeInTheDocument();
    expect(manager.revokeTokens).not.toHaveBeenCalled();
    expect(manager.removeUser).not.toHaveBeenCalled();
  });
});

describe("idle timeout", () => {
  afterEach(() => {
    vi.useRealTimers();
    window.sessionStorage.clear();
  });

  it("warns 2 minutes before, then signs out as the button does, recorded as idle", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(28 * 60_000);
    expect(await screen.findByText("Are you still there?")).toBeInTheDocument();
    expect(posts("/api/auth/signed-out")).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(2 * 60_000);
    await vi.waitFor(() => expect(redirectTo).toHaveBeenCalledOnce());
    expect(posts("/api/auth/signed-out")).toEqual([
      ["/api/auth/signed-out", { body: { reason: "idle_timeout", idle_minutes: 30 } }],
    ]);
    await vi.waitFor(() => expect(heardByOtherTab).toEqual([{ type: "signed-out", reason: "idle_timeout" }]));
    expect(manager.revokeTokens).toHaveBeenCalledExactlyOnceWith(["refresh_token"]);
    // The sign-in screen this tab comes back to will say why.
    expect(window.sessionStorage.getItem(IDLE_NOTE_KEY)).toBe("30");
  });

  it("Stay signed in counts as activity", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(29 * 60_000);
    await userEvent.click(await screen.findByRole("button", { name: "Stay signed in" }));
    await vi.advanceTimersByTimeAsync(5 * 60_000);
    expect(posts("/api/auth/signed-out")).toHaveLength(0);
    expect(redirectTo).not.toHaveBeenCalled();
  });

  it("shows the reason on the sign-in screen after an idle sign-out", async () => {
    window.sessionStorage.setItem(IDLE_NOTE_KEY, "30");
    manager.getUser.mockResolvedValue(null);
    render(<Root />);
    expect(await screen.findByText(signedOutIdle(30))).toBeInTheDocument();
    expect(window.sessionStorage.getItem(IDLE_NOTE_KEY)).toBeNull();
  });
});

describe("a refresh that is refused", () => {
  // What Cognito's token endpoint answers for a refresh token it will not take: one rotated
  // out by another tab that shares it, expired after 8 hours, or revoked.
  const refused = () => new ErrorResponse({ error: "invalid_grant", error_description: "Refresh token has been revoked" });
  // The library's events, as it raises them.
  const raise = (event: "addSilentRenewError" | "addAccessTokenExpired", ...args: unknown[]) => {
    const [handler] = manager.events[event].mock.calls.at(-1) as [(...a: unknown[]) => void];
    handler(...args);
  };
  // The sign-in screen with the reason, and nothing else: no app, no error page.
  const expectSignInScreen = async () => {
    expect(await screen.findByText(SESSION_ENDED)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByText("signed in")).toBeNull();
    expect(screen.queryByText("Something went wrong")).toBeNull();
    expect(screen.queryByText("Access refused")).toBeNull();
  };

  it("says in plain words that the session ended", () => {
    expect(SESSION_ENDED).toBe("Your session has ended. Sign in again to continue.");
  });

  it("in an open tab, goes to the sign-in screen with the reason, once, and stays there", async () => {
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    // The background refresh, a minute before the access token expires, is refused.
    raise("addSilentRenewError", refused());
    await expectSignInScreen();
    // The dead tokens are cleared; nothing is retried, recorded or redirected.
    expect(manager.removeUser).toHaveBeenCalledOnce();
    await settle();
    expect(manager.signinSilent).not.toHaveBeenCalled();
    expect(manager.signinRedirect).not.toHaveBeenCalled();
    expect(redirectTo).not.toHaveBeenCalled();
    expect(posts("/api/auth/signed-out")).toHaveLength(0);
    // The portal's other tabs are not signed out: only this tab's session ended.
    expect(heardByOtherTab).toEqual([]);
    await expectSignInScreen();
  });

  it("signs in again from that screen with one click, through Cognito's logout first", async () => {
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    raise("addSilentRenewError", refused());
    await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    // Since 2026-12-13 (owner): the click goes to Cognito's logout endpoint, which ends
    // managed login's own session, and leaves a mark; the sign-in itself starts when the
    // browser is back at the portal's root (the tests below).
    expect(redirectTo).toHaveBeenCalledOnce();
    expect(String(redirectTo.mock.calls[0]?.[0])).toContain("/logout?");
    expect(manager.signinRedirect).not.toHaveBeenCalled();
    expect(window.sessionStorage.getItem(SIGN_IN_MARK_KEY)).not.toBeNull();
  });

  it("when a tab is reloaded with an expired session, shows the same screen without loading the app", async () => {
    manager.getUser.mockResolvedValue({ ...USER, expired: true });
    manager.signinSilent.mockRejectedValue(refused());
    render(<Root />);
    await expectSignInScreen();
    // One try, the dead tokens cleared, and the API never called with them.
    expect(manager.signinSilent).toHaveBeenCalledOnce();
    expect(manager.removeUser).toHaveBeenCalledOnce();
    expect(api.GET).not.toHaveBeenCalled();
    await settle();
    expect(manager.signinSilent).toHaveBeenCalledOnce();
  });

  it("keeps the app open after a refresh that got no answer, and tries once more when the token expires", async () => {
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    // Offline for a moment: not a refusal. The access token still has about a minute.
    raise("addSilentRenewError", new TypeError("Failed to fetch"));
    await settle();
    expect(screen.getByText("signed in")).toBeInTheDocument();
    expect(manager.removeUser).not.toHaveBeenCalled();
    // The token expires and the one retry works: the session goes on.
    manager.signinSilent.mockResolvedValue(USER);
    raise("addAccessTokenExpired");
    await settle();
    expect(manager.signinSilent).toHaveBeenCalledOnce();
    expect(screen.getByText("signed in")).toBeInTheDocument();
  });

  it("goes to the sign-in screen when the token expires and the retry is refused too", async () => {
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    manager.signinSilent.mockRejectedValue(refused());
    raise("addAccessTokenExpired");
    await expectSignInScreen();
    expect(manager.signinSilent).toHaveBeenCalledOnce();
    expect(manager.removeUser).toHaveBeenCalledOnce();
  });

  it("keeps the stored tokens when the retry got no answer, so a reload can try again", async () => {
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    manager.signinSilent.mockRejectedValue(new TypeError("Failed to fetch"));
    raise("addAccessTokenExpired");
    await expectSignInScreen();
    expect(manager.removeUser).not.toHaveBeenCalled();
  });

  it("shows no message to someone who simply has no session", async () => {
    manager.getUser.mockResolvedValue(null);
    render(<Root />);
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByText(SESSION_ENDED)).toBeNull();
  });
});

describe("sign-in goes through Cognito's logout first", () => {
  it("starts the sign-in when the browser is back from the logout endpoint with the mark", async () => {
    window.sessionStorage.setItem(SIGN_IN_MARK_KEY, String(Date.now()));
    manager.getUser.mockResolvedValue(null);
    render(<Root />);
    await vi.waitFor(() => expect(manager.signinRedirect).toHaveBeenCalledOnce());
    // The mark is used once, and nothing was sent to the logout endpoint a second time.
    expect(window.sessionStorage.getItem(SIGN_IN_MARK_KEY)).toBeNull();
    expect(redirectTo).not.toHaveBeenCalled();
    expect(api.GET).not.toHaveBeenCalled();
  });

  it("starts nothing from a mark a tab left long ago, and removes it", async () => {
    window.sessionStorage.setItem(SIGN_IN_MARK_KEY, String(Date.now() - SIGN_IN_MARK_MS - 1000));
    manager.getUser.mockResolvedValue(null);
    render(<Root />);
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
    await settle();
    expect(manager.signinRedirect).not.toHaveBeenCalled();
    expect(window.sessionStorage.getItem(SIGN_IN_MARK_KEY)).toBeNull();
  });

  it("removes the mark and starts nothing in a tab that is signed in", async () => {
    window.sessionStorage.setItem(SIGN_IN_MARK_KEY, String(Date.now()));
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    expect(manager.signinRedirect).not.toHaveBeenCalled();
    expect(window.sessionStorage.getItem(SIGN_IN_MARK_KEY)).toBeNull();
  });

  it("the first sign-in of a tab with no session goes the same way", async () => {
    manager.getUser.mockResolvedValue(null);
    render(<Root />);
    await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    expect(redirectTo).toHaveBeenCalledOnce();
    expect(String(redirectTo.mock.calls[0]?.[0])).toContain("/logout?");
    expect(manager.signinRedirect).not.toHaveBeenCalled();
  });
});

describe("a session the API calls too old", () => {
  it("ends on the sign-in screen with the reason, whichever page asked", async () => {
    render(<Root />);
    expect(await screen.findByText("signed in")).toBeInTheDocument();
    expect(hooks.sessionExpired).toBeTypeOf("function");
    hooks.sessionExpired?.();
    expect(await screen.findByText(SESSION_ENDED)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByText("signed in")).toBeNull();
    // The tokens are of no further use: removed. Nothing is redirected or recorded.
    expect(manager.removeUser).toHaveBeenCalledOnce();
    expect(redirectTo).not.toHaveBeenCalled();
    expect(posts("/api/auth/signed-out")).toHaveLength(0);
  });

  it("shows the same screen when the account check itself is refused for it", async () => {
    api.GET.mockImplementation(() =>
      Promise.resolve({ error: { detail: "session_expired" }, response: { ok: false, status: 401 } }),
    );
    render(<Root />);
    expect(await screen.findByText("Your session has ended. Sign in again.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(manager.removeUser).toHaveBeenCalledOnce();
  });
});

// Owner, 2026-12-14. Cognito issues no token when its pre-token trigger cannot read what it
// needs (the pool's MFA setting, with nothing remembered): the sign-in comes back to the
// portal with nothing to show for it. The user is told to try again, on the sign-in screen;
// never an error page, and never the MFA set-up screen.
describe("a sign-in that came back with no token", () => {
  it("says in plain words that it could not be completed", () => {
    expect(SIGN_IN_NOT_COMPLETED).toBe("Sign-in could not be completed. Try again.");
  });

  it("shows the sign-in screen with the reason, and loads nothing", async () => {
    window.history.replaceState(null, "", "/auth/callback?error=invalid_request&state=xyz");
    manager.signinRedirectCallback.mockRejectedValue(new Error("invalid_request"));
    render(<Root />);
    expect(await screen.findByText(SIGN_IN_NOT_COMPLETED)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByText("signed in")).toBeNull();
    expect(screen.queryByText("The portal could not start. Reload the page.")).toBeNull();
    // The account was never asked for, no session was reported, and the callback's address
    // has left the address bar, so a reload does not send the same answer again.
    expect(api.GET).not.toHaveBeenCalled();
    expect(sessionStarts()).toHaveLength(0);
    expect(window.location.pathname).toBe("/");
    expect(window.location.search).toBe("");
  });

  it("tries again from that screen with one click, through Cognito's logout first", async () => {
    window.history.replaceState(null, "", "/auth/callback?error=invalid_request&state=xyz");
    manager.signinRedirectCallback.mockRejectedValue(new Error("invalid_request"));
    render(<Root />);
    await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    expect(redirectTo).toHaveBeenCalledOnce();
    expect(String(redirectTo.mock.calls[0]?.[0])).toContain("/logout?");
    expect(window.sessionStorage.getItem(SIGN_IN_MARK_KEY)).not.toBeNull();
  });

  it("a portal that cannot start at all still says that, and not this", async () => {
    manager.getUser.mockRejectedValue(new Error("storage is not available"));
    render(<Root />);
    expect(await screen.findByText("The portal could not start. Reload the page.")).toBeInTheDocument();
    expect(screen.queryByText(SIGN_IN_NOT_COMPLETED)).toBeNull();
  });
});

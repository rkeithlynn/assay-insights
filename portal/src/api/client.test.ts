import { afterEach, describe, expect, it, vi } from "vitest";

import { apiClient, SESSION_EXPIRED, saysSessionExpired } from "./client";

const answer = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

// The client asks its own origin ("/api/..."). Outside a browser a request needs a whole
// address, so the tests give it the portal's.
class PortalRequest extends Request {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === "string" ? new URL(input, "https://portal.example.test") : input, init);
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("saysSessionExpired", () => {
  it("is true for a 401 with the API's code, and for nothing else", async () => {
    expect(await saysSessionExpired(answer(401, { detail: SESSION_EXPIRED }))).toBe(true);
    expect(await saysSessionExpired(answer(401, { detail: "invalid_token" }))).toBe(false);
    expect(await saysSessionExpired(answer(403, { detail: SESSION_EXPIRED }))).toBe(false);
    expect(await saysSessionExpired(answer(403, { detail: "session_revoked" }))).toBe(false);
    expect(await saysSessionExpired(answer(200, { detail: SESSION_EXPIRED }))).toBe(false);
    expect(await saysSessionExpired(new Response("not JSON", { status: 401 }))).toBe(false);
    expect(await saysSessionExpired(answer(401, null))).toBe(false);
  });

  it("leaves the answer readable for the page that asked", async () => {
    const response = answer(401, { detail: SESSION_EXPIRED });
    await saysSessionExpired(response);
    expect(await response.json()).toEqual({ detail: SESSION_EXPIRED });
  });
});

describe("apiClient", () => {
  it("sends the access token and tells the portal when the API calls the session too old", async () => {
    const fetched = vi.fn((request: Request) => {
      expect(request.headers.get("Authorization")).toBe("Bearer token-value");
      return Promise.resolve(answer(401, { detail: SESSION_EXPIRED }));
    });
    vi.stubGlobal("Request", PortalRequest);
    vi.stubGlobal("fetch", fetched);
    const expired = vi.fn();
    const { error, response } = await apiClient(() => "token-value", expired).GET("/api/me");
    expect(response.status).toBe(401);
    expect(error).toEqual({ detail: SESSION_EXPIRED });
    expect(fetched).toHaveBeenCalledOnce();
    expect(expired).toHaveBeenCalledOnce();
  });

  it("does not for another refusal, and works without the hook", async () => {
    vi.stubGlobal("Request", PortalRequest);
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(answer(401, { detail: "invalid_token" }))),
    );
    const expired = vi.fn();
    expect((await apiClient(() => "t", expired).GET("/api/me")).response.status).toBe(401);
    expect(expired).not.toHaveBeenCalled();
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(answer(401, { detail: SESSION_EXPIRED }))),
    );
    expect((await apiClient(() => null).GET("/api/me")).response.status).toBe(401);
  });
});

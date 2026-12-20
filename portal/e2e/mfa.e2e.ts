/**
 * The portal's own MFA set-up screen shows only to a user whose token says they have no MFA
 * (owner, 2026-12-14).
 *
 * The tenant pool requires MFA, so Cognito's own page has a new user set up an authenticator
 * app at their first sign-in. On 2026-12-14 the portal then asked such a user to set up a
 * second one: their token said `mfa: false`, and `GET /me` therefore said `mfa_required`.
 * The token is now right (the pre-token trigger). Held here, in the production build:
 *
 * - a tenant user whose `GET /me` does not say `mfa_required` lands on Home and is never shown
 *   the set-up screen, and the portal asks Cognito for no new authenticator secret;
 * - one whose `GET /me` does say it still gets the screen: the API's refusal of a tenant
 *   token without MFA is the backstop, and this is where it leads.
 */

import { expect, test } from "@playwright/test";

import { open, signIn, type Persona } from "./fixtures";

const SET_UP = "Set up multi-factor authentication";
const TENANT_ROLES: Persona[] = ["tenant-admin", "tenant-user"];

for (const persona of TENANT_ROLES) {
  test(`${persona}: a user Cognito has enrolled is not asked to set up MFA again`, async ({ page, context }) => {
    const toCognito: string[] = [];
    page.on("request", (request) => {
      const target = request.headers()["x-amz-target"];
      if (target) toCognito.push(target);
    });
    await signIn(context, persona);
    await open(page, persona, "/");
    await page.getByText("Welcome, Ada Lovelace", { exact: false }).first().waitFor();
    await expect(page.getByText(SET_UP)).toHaveCount(0);
    // No new secret is asked for: that request is what replaced the first authenticator app.
    expect(toCognito.filter((target) => target.endsWith("AssociateSoftwareToken"))).toEqual([]);
  });

  test(`${persona}: a token without MFA still leads to the set-up screen`, async ({ page, context }) => {
    await signIn(context, persona, { mfaRequired: true });
    await open(page, persona, "/");
    await page.getByText(SET_UP).waitFor();
    await expect(page.getByText("Welcome, Ada Lovelace", { exact: false })).toHaveCount(0);
  });
}

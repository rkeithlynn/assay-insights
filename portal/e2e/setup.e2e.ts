/**
 * The tenant portal's set-up page (owner, 2026-12-21), in the production build, with a
 * stand-in for Cognito's public API: a new user's password and authenticator app.
 *
 * Held here: the page shows at /setup on the tenant portal and nowhere on the admin portal;
 * it makes four calls to Cognito and stops when the code is verified; it fits both widths;
 * and the Reset MFA dialog says which link to follow.
 */

import { expect, type Page, type Route, test, type TestInfo } from "@playwright/test";

import { HOSTS, open, signIn } from "./fixtures";

const COGNITO = "https://cognito-idp.us-east-1.amazonaws.com/";
const REPLIES: Record<string, unknown> = {
  InitiateAuth: { ChallengeName: "NEW_PASSWORD_REQUIRED", Session: "session-1" },
  RespondToAuthChallenge: { ChallengeName: "MFA_SETUP", Session: "session-2" },
  AssociateSoftwareToken: { SecretCode: "JBSWY3DPEHPK3PXP", Session: "session-3" },
  VerifySoftwareToken: { Status: "SUCCESS", Session: "session-4" },
};

function shot(info: TestInfo, file: string): string {
  return `${info.project.outputDir}/screens/${file}`;
}

/** Cognito's API, answered here; what was asked of it is kept. */
async function cognito(page: Page): Promise<string[]> {
  const asked: string[] = [];
  await page.context().route(COGNITO, async (route: Route) => {
    const operation = (route.request().headers()["x-amz-target"] ?? "").split(".").pop() ?? "";
    asked.push(operation);
    const reply = REPLIES[operation];
    if (reply === undefined) return route.fulfill({ status: 400, json: { __type: "UnexpectedCall" } });
    return route.fulfill({ json: reply, headers: { "access-control-allow-origin": "*" } });
  });
  return asked;
}

async function fits(page: Page): Promise<void> {
  const [scroll, client] = await page.evaluate(() => [
    document.documentElement.scrollWidth,
    document.documentElement.clientWidth,
  ]);
  expect(scroll).toBeLessThanOrEqual(client);
}

test("the set-up page takes a new user as far as the verified code, and no further", async ({ page, context }, info) => {
  await signIn(context, "tenant-user", { signedIn: false });
  const asked = await cognito(page);
  await page.goto(`http://${HOSTS.tenant}/setup`);
  await page.getByRole("heading", { name: "Set up your account" }).waitFor();
  await fits(page);
  await page.screenshot({ path: shot(info, `${info.project.name}-setup-enter.png`), animations: "disabled" });

  await page.getByLabel("Email").fill("ada@example.test");
  await page.getByLabel("Password", { exact: true }).fill("Temporary1!");
  await page.getByRole("button", { name: "Continue" }).click();

  await page.getByLabel("New password", { exact: true }).fill("Chosen-password-1!");
  await page.getByLabel("New password, again").fill("Chosen-password-1!");
  await fits(page);
  await page.getByRole("button", { name: "Continue" }).click();

  // The QR code, drawn in the browser, whole and inside the window.
  const qr = page.getByAltText("QR code for your authenticator app");
  await qr.waitFor();
  const box = await qr.boundingBox();
  const width = page.viewportSize()?.width ?? 0;
  expect(box?.width).toBe(220);
  expect((box?.x ?? -1) >= 0 && (box?.x ?? 0) + (box?.width ?? 0) <= width).toBe(true);
  await expect(page.getByText("The app will list it as Assay Insights with your email.", { exact: false })).toBeVisible();
  await fits(page);
  await page.screenshot({ path: shot(info, `${info.project.name}-setup-app.png`), animations: "disabled" });

  await page.getByLabel("2. Enter the 6-digit code the app shows").fill("123456");
  await page.getByRole("button", { name: "Verify" }).click();
  await page.getByText("Your account is set up").waitFor();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  await page.screenshot({ path: shot(info, `${info.project.name}-setup-done.png`), animations: "disabled" });

  // Four calls, and never an answer to the set-up challenge: that would complete the sign-in.
  expect(asked).toEqual(["InitiateAuth", "RespondToAuthChallenge", "AssociateSoftwareToken", "VerifySoftwareToken"]);
  // Nothing of it is kept in the browser.
  const kept = await page.evaluate(() => window.sessionStorage.length + window.localStorage.length);
  expect(kept).toBe(0);
});

test("the tenant sign-in screen links to the set-up page; the admin portal has neither", async ({ browser }, info) => {
  const tenant = await browser.newContext({ viewport: info.project.use.viewport ?? null });
  const tenantPage = await tenant.newPage();
  await signIn(tenant, "tenant-user", { signedIn: false });
  await open(tenantPage, "tenant-user", "/");
  const link = tenantPage.getByRole("link", { name: "Set up your account" });
  await expect(link).toBeVisible();
  await link.click();
  await tenantPage.getByRole("heading", { name: "Set up your account" }).waitFor();
  expect(new URL(tenantPage.url()).pathname).toBe("/setup");
  await tenant.close();

  const admin = await browser.newContext({ viewport: info.project.use.viewport ?? null });
  const adminPage = await admin.newPage();
  await signIn(admin, "master-admin", { signedIn: false });
  await adminPage.goto(`http://${HOSTS.admin}/setup`);
  await adminPage.getByRole("heading", { name: "Sign in" }).waitFor();
  await expect(adminPage.getByText("Set up your account")).toHaveCount(0);
  expect(new URL(adminPage.url()).pathname).toBe("/");
  await admin.close();
});

test("tenant-admin-users: the Reset MFA dialog says which link the user should follow", async ({ page, context }, info) => {
  await signIn(context, "tenant-admin");
  await open(page, "tenant-admin", "/users");
  // User Number 2 is a tenant user (fixtures.ts).
  await page.getByRole("button", { name: "Actions for User Number 2" }).click();
  await page.getByRole("menuitem", { name: "Reset MFA" }).click();
  const dialog = page.getByRole("dialog").filter({ visible: true });
  await expect(dialog).toContainText("They must set one up again before they can sign in.");
  await expect(dialog.getByTestId("reset-mfa-link")).toHaveText(`https://${HOSTS.tenant}/setup`);
  await page.waitForTimeout(400);
  await fits(page);
  await page.screenshot({ path: shot(info, `${info.project.name}-users-reset-mfa.png`), animations: "disabled" });
});

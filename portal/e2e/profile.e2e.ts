/**
 * A tenant's profile (owner, 2026-12-13), rendered: the tenant admin's form on Settings, and
 * the read-only panel on a tenant's page in the admin portal.
 *
 * - Settings: the legal name is words and no field; the EIN shows in full; the page says
 *   that nothing is sent to the three addresses; no field is cut off or outside its panel.
 * - The admin portal, for both master roles: the EIN as its last four digits and never in
 *   full; the same sentence; only the master admin has "Change legal name".
 *
 * Each is saved as a screenshot (`screens/` in the output directory), at each width.
 */

import { expect, test, type Locator, type Page, type TestInfo } from "@playwright/test";

import { open, signIn, type Persona } from "./fixtures";

const SENTENCE = "Nothing is sent to these addresses yet. They are kept for later use.";
const FIELDS = [
  "Display name",
  "EIN",
  "Phone",
  "Address line 1",
  "Address line 2",
  "City",
  "ZIP code",
  "Primary contact email",
  "Billing email",
  "Alerts email",
];

function shot(info: TestInfo, file: string): string {
  return `${info.project.outputDir}/screens/${file}`;
}

/** Nothing of the page scrolls sideways, and `inner` lies inside `outer`. */
async function inside(page: Page, inner: Locator, outer: Locator, what: string): Promise<void> {
  const a = await inner.boundingBox();
  const b = await outer.boundingBox();
  if (!a || !b) throw new Error(`${what}: no box`);
  expect(a.x, `${what} starts inside its panel`).toBeGreaterThanOrEqual(b.x - 1);
  expect(a.x + a.width, `${what} ends inside its panel`).toBeLessThanOrEqual(b.x + b.width + 1);
  const sideways = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(sideways, "the page does not scroll sideways").toBeLessThanOrEqual(1);
}

test("tenant admin: the organization profile on Settings", async ({ page, context }, info) => {
  await signIn(context, "tenant-admin");
  await open(page, "tenant-admin", "/settings");
  const heading = page.getByRole("heading", { name: "Organization profile" });
  await expect(heading).toBeVisible();
  const panel = page.locator("div").filter({ has: heading }).filter({ has: page.getByRole("button", { name: "Save profile" }) }).last();

  // The legal name is words, with why it cannot be changed here.
  await expect(page.getByTestId("legal-name")).toHaveText("Infinity Loans of the Greater Metropolitan Area, LLC");
  await expect(page.getByText("Only Assay Insights can change the legal name.")).toBeVisible();
  expect(await page.getByRole("textbox", { name: "Legal name" }).count()).toBe(0);

  // Every field is there, whole and inside the panel. The EIN is in full: this is the
  // tenant's own admin.
  for (const name of FIELDS) {
    const field = page.getByRole("textbox", { name, exact: true });
    await expect(field, name).toBeVisible();
    await inside(page, field, panel, name);
  }
  await expect(page.getByRole("textbox", { name: "EIN" })).toHaveValue("00-1234567");
  // An address of ordinary length shows whole in its field: nothing of it is cut off.
  for (const name of ["Primary contact email", "Billing email", "Alerts email", "Address line 1"]) {
    const fits = await page.getByRole("textbox", { name, exact: true }).evaluate((el) => el.scrollWidth <= el.clientWidth + 1);
    expect(fits, `${name} shows its value whole`).toBe(true);
  }
  await expect(page.getByRole("textbox", { name: "Phone" })).toHaveValue("(404) 555-0100");
  await expect(page.getByText("United States", { exact: true })).toBeVisible();

  // Nothing is sent to the addresses, and the page says so beside them.
  const sentence = page.getByTestId("nothing-is-sent");
  await expect(sentence).toContainText(SENTENCE);
  const note = await sentence.boundingBox();
  const email = await page.getByRole("textbox", { name: "Primary contact email" }).boundingBox();
  if (!note || !email) throw new Error("the sentence or the field has no box");
  expect(note.y, "the sentence stands above the three addresses").toBeLessThan(email.y);

  // Nothing changed yet: nothing to save.
  await expect(page.getByRole("button", { name: "Save profile" })).toBeDisabled();
  await heading.scrollIntoViewIfNeeded();
  await page.screenshot({ path: shot(info, `${info.project.name}-tenant-admin-settings-profile.png`), animations: "disabled" });
  await page.getByRole("textbox", { name: "Alerts email" }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: shot(info, `${info.project.name}-tenant-admin-settings-profile-addresses.png`), animations: "disabled" });

  // A value that is not in its form is said at once, and cannot be saved.
  await page.getByRole("textbox", { name: "EIN" }).fill("123-45-6789");
  await expect(page.getByText("That has the form of a Social Security number.", { exact: false })).toBeVisible();
  await expect(page.getByRole("button", { name: "Save profile" })).toBeDisabled();
  await page.getByRole("textbox", { name: "EIN" }).fill("00-7654321");
  await expect(page.getByRole("button", { name: "Save profile" })).toBeEnabled();
});

test("a tenant user has no Settings, and so no profile form", async ({ page, context }) => {
  await signIn(context, "tenant-user");
  await open(page, "tenant-user", "/");
  await expect(page.getByText("Welcome, Ada Lovelace")).toBeVisible();
  expect(await page.getByRole("link", { name: "Settings" }).count()).toBe(0);
});

for (const persona of ["master-admin", "master-user"] as const satisfies readonly Persona[]) {
  test(`${persona}: a tenant's profile, with the EIN as its last four digits`, async ({ page, context }, info) => {
    await signIn(context, persona);
    const asked: string[] = [];
    page.on("response", (response) => {
      if (new URL(response.url()).pathname.startsWith("/api/")) asked.push(response.url());
    });
    await open(page, persona, "/tenants");
    await page.getByRole("radio", { name: "Infinity Loans" }).check();
    const heading = page.getByRole("heading", { name: "Profile", exact: true });
    await expect(heading).toBeVisible();
    await expect(page.getByText("••-•••4567")).toBeVisible();
    // Never in full, anywhere on the page.
    expect(await page.getByText("00-1234567").count()).toBe(0);
    expect(await page.content()).not.toContain("00-1234567");

    await expect(page.getByText("Infinity Loans of the Greater Metropolitan Area, LLC")).toBeVisible();
    await expect(page.getByText("Springfield, GA 30301-0001")).toBeVisible();
    await expect(page.getByText("(404) 555-0100")).toBeVisible();
    await expect(page.getByTestId("nothing-is-sent")).toHaveText(SENTENCE);

    // The longest values wrap inside the panel: nothing is cut off or pushed out of it.
    const panel = page.locator("div").filter({ has: heading }).filter({ has: page.getByTestId("nothing-is-sent") }).last();
    for (const text of ["operations.office@infinity-loans.example.test", "Infinity Loans of the Greater Metropolitan Area, LLC"]) {
      await inside(page, page.getByText(text).first(), panel, text);
    }

    const change = page.getByRole("button", { name: "Change legal name" });
    if (persona === "master-admin") {
      await expect(change).toBeVisible();
    } else {
      expect(await change.count(), "the master user changes nothing").toBe(0);
    }
    await heading.scrollIntoViewIfNeeded();
    await page.screenshot({ path: shot(info, `${info.project.name}-${persona}-tenant-profile.png`), animations: "disabled" });

    if (persona === "master-admin") {
      await change.click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByRole("textbox", { name: "Legal name" })).toHaveValue(
        "Infinity Loans of the Greater Metropolitan Area, LLC",
      );
      // The same name is nothing to save.
      await expect(dialog.getByRole("button", { name: "Change legal name" })).toBeDisabled();
      await dialog.getByRole("textbox", { name: "Legal name" }).fill("Infinity Loans, LLC");
      await expect(dialog.getByRole("button", { name: "Change legal name" })).toBeEnabled();
      await page.screenshot({ path: shot(info, `${info.project.name}-master-admin-tenant-legal-name.png`), animations: "disabled" });
    }
    // The page asked for the profile as master roles are answered with it.
    expect(asked.some((url) => /\/api\/admin\/tenants\/[^/]+\/profile$/.test(new URL(url).pathname))).toBe(true);
    expect(asked.some((url) => new URL(url).pathname === "/api/settings/profile")).toBe(false);
  });
}

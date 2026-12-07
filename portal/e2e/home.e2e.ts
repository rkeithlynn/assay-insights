/**
 * The two home pages and their backdrop, rendered (owner, 2026-12-01 and 2026-12-02).
 *
 * The tenant portal's Home and the admin portal's Tenants (where its roles land) each have a
 * decorative drawing under their content. Checked here, in the production build:
 *
 * - at 1280 and 1800 px wide, and at 480 px, a width the portal had no rendered check for;
 * - the drawing is under the content and never behind it, at any length of the Tenants table
 *   (five tenants, and fifteen), and nothing of it is cut off by the content;
 * - it is hidden from assistive technology, has no text and no animation, and comes from the
 *   portal's own origin or a data: URL, so the content security policy is as it was;
 * - the two portals' drawings are different files;
 * - the page does not scroll sideways, and the backdrop never makes a short page scroll;
 * - no other screen has a backdrop.
 *
 * Each home page is saved as a screenshot (`screens/` in the output directory), at each width.
 */

import { expect, test, type BrowserContext, type Page, type TestInfo } from "@playwright/test";

import { HOSTS, open, signIn, type Persona } from "./fixtures";

const NARROW = { width: 480, height: 800 };
/** Below this much room the drawing is not drawn (backdrop.css). */
const ROOM_FOR_ART = 160;

interface HomePage {
  id: string;
  persona: Persona;
  path: string;
  ready: string;
  art: "tenant" | "admin";
}

const HOMES: HomePage[] = [
  { id: "home-tenant-admin", persona: "tenant-admin", path: "/", ready: "Welcome, Ada Lovelace", art: "tenant" },
  { id: "home-tenant-user", persona: "tenant-user", path: "/", ready: "Welcome, Ada Lovelace", art: "tenant" },
  { id: "home-master-admin", persona: "master-admin", path: "/tenants", ready: "Northwind Credit", art: "admin" },
];

/** Fifteen tenants, as the admin API lists them: a table longer than a 1280 by 800 window. */
const FIFTEEN = Array.from({ length: 15 }, (_, i) => ({
  id: `00000000-0000-4000-8000-0000000001${String(i).padStart(2, "0")}`,
  name: i === 14 ? "Zenith Lending" : `Example Lender ${i + 1}`,
  kind: "business",
  status: "active",
  users: i + 1,
  documents: i * 10,
  created_at: "2026-11-23T10:00:00Z",
}));

function shot(info: TestInfo, file: string): string {
  return `${info.project.outputDir}/screens/${file}`;
}

async function show(page: Page, context: BrowserContext, home: HomePage): Promise<void> {
  await signIn(context, home.persona);
  await open(page, home.persona, home.path);
  await page.getByText(home.ready, { exact: false }).first().waitFor();
  await page.evaluate(() => document.fonts.ready);
}

interface Facts {
  hidden: string | null;
  text: string;
  images: number;
  drawn: boolean;
  background: string;
  animation: string;
  transition: string;
  contentBottom: number;
  roomTop: number;
  roomHeight: number;
  roomRight: number;
  viewportWidth: number;
  viewportHeight: number;
  pageWidth: number;
  pageHeight: number;
}

async function facts(page: Page, art: HomePage["art"]): Promise<Facts> {
  return page.getByTestId("home-backdrop").evaluate((backdrop, kind) => {
    const content = backdrop.querySelector(".home-backdrop__content") as HTMLElement;
    const room = backdrop.querySelector(".home-backdrop__room") as HTMLElement;
    const drawing = room.querySelector(`.home-backdrop__art--${kind}`) as HTMLElement;
    const style = getComputedStyle(drawing);
    const roomBox = room.getBoundingClientRect();
    return {
      hidden: room.getAttribute("aria-hidden"),
      text: room.textContent,
      images: room.querySelectorAll("img, svg, picture, canvas, video").length,
      drawn: style.display !== "none",
      background: style.backgroundImage,
      animation: style.animationName,
      transition: style.transitionDuration,
      contentBottom: content.getBoundingClientRect().bottom,
      roomTop: roomBox.top,
      roomHeight: roomBox.height,
      roomRight: roomBox.right,
      viewportWidth: window.innerWidth,
      viewportHeight: window.innerHeight,
      pageWidth: document.documentElement.scrollWidth,
      pageHeight: document.documentElement.scrollHeight,
    };
  }, art);
}

/** What holds on every home page, at every width and every length of its content. */
function checkBackdrop(found: Facts): void {
  // Decorative: hidden from assistive technology, with no text and no image element.
  expect(found.hidden, "the backdrop is hidden from assistive technology").toBe("true");
  expect(found.text, "the backdrop has no text").toBe("");
  expect(found.images, "the backdrop is a CSS background, not an image element").toBe(0);
  // The portal's own file: from its own origin, or inlined. Nothing from elsewhere.
  const own = new RegExp(`^url\\("(data:image/svg\\+xml|http://(${HOSTS.tenant}|${HOSTS.admin})/assets/)`);
  expect(found.background, "the drawing is the portal's own file").toMatch(own);
  // One background image. (An inlined drawing has `url(#...)` references of its own inside.)
  expect(/"\),\s*url\("/.test(found.background), "one drawing").toBe(false);
  // No animation.
  expect(found.animation, "nothing is animated").toBe("none");
  expect(found.transition, "nothing is animated").toBe("0s");
  // Under the content, never behind it.
  expect(found.roomTop, "the drawing's room begins where the content ends").toBeGreaterThanOrEqual(found.contentBottom - 1);
  // Drawn only where there is room for it to read as a drawing.
  expect(found.drawn, `the drawing is drawn only with ${ROOM_FOR_ART} px of room or more`).toBe(
    found.roomHeight >= ROOM_FOR_ART,
  );
  // The page does not scroll sideways for it.
  expect(found.roomRight, "the backdrop is inside the window").toBeLessThanOrEqual(found.viewportWidth);
  expect(found.pageWidth, "the page does not scroll sideways").toBeLessThanOrEqual(found.viewportWidth);
}

for (const home of HOMES) {
  test(`${home.id}: the backdrop is under the content`, async ({ page, context }, info) => {
    await show(page, context, home);
    await page.screenshot({ path: shot(info, `${info.project.name}-${home.id}.png`), animations: "disabled" });
    const found = await facts(page, home.art);
    checkBackdrop(found);
    // A short page: the drawing is there, and the page does not scroll for its sake.
    expect(found.drawn, "the drawing is drawn").toBe(true);
    expect(found.pageHeight, "the backdrop does not make the page scroll").toBeLessThanOrEqual(found.viewportHeight);
    // The words of the page are where they were: visible, and not under the drawing.
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  });

  test(`${home.id}: at 480 px wide`, async ({ page, context }, info) => {
    // One narrow run is enough: the width is set here, whichever project runs it.
    test.skip(info.project.name !== "1280", "the narrow check runs once");
    await page.setViewportSize(NARROW);
    await show(page, context, home);
    await page.screenshot({ path: shot(info, `480-${home.id}.png`), animations: "disabled" });
    const found = await facts(page, home.art);
    expect(found.viewportWidth).toBe(NARROW.width);
    checkBackdrop(found);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    // The page's own words fit the narrow window: nothing is cut off at its right edge.
    const heading = await page.getByRole("heading", { level: 1 }).boundingBox();
    expect(heading && heading.x + heading.width, "the heading is inside the window").toBeLessThanOrEqual(NARROW.width);
  });
}

// Owner, 2026-12-07: the sentence about a later release is gone, and a row of large buttons
// opens the main screens, each only for the roles that see it in the navigation.
const BUTTONS: Record<string, string[]> = {
  "tenant-admin": ["Ask", "Upload", "Ingestion history", "Users"],
  "tenant-user": ["Ask", "Ingestion history"],
};

for (const home of [HOMES[0], HOMES[1]] as HomePage[]) {
  test(`${home.id}: no word of a later release, and a button for each of the role's screens`, async ({ page, context }) => {
    await show(page, context, home);
    await expect(page.getByText(/arrives in a later release/)).toHaveCount(0);
    await expect(page.getByText(/uploads and ingestion history arrive/)).toHaveCount(0);
    // Owner, 2026-12-07: the sentence beside the Users button is gone too.
    await expect(page.getByText(/invite and manage your organization/)).toHaveCount(0);
    const row = page.getByTestId("home-buttons");
    const names = await row.getByRole("button").evaluateAll((buttons) =>
      buttons.map((b) => b.querySelector(".home-button-title")?.textContent ?? ""),
    );
    expect(names).toEqual(BUTTONS[home.persona]);
    const width = page.viewportSize()?.width ?? 0;
    for (const name of BUTTONS[home.persona] ?? []) {
      // Its accessible name holds its screen's name; its picture is hidden from assistive
      // technology and is the portal's own file.
      const button = row.getByRole("button", { name: new RegExp(`^${name}`) });
      await expect(button).toBeVisible();
      const box = await button.boundingBox();
      expect(box && box.x + box.width, `${name} fits the window`).toBeLessThanOrEqual(width);
      const art = button.locator("img");
      await expect(art).toHaveAttribute("aria-hidden", "true");
      const src = (await art.getAttribute("src")) ?? "";
      expect(src.startsWith("data:") || src.startsWith("/"), `${name}: ${src.slice(0, 30)}`).toBe(true);
    }
    // From the keyboard: Enter on the first button opens its screen.
    await row.getByRole("button").first().focus();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/ask$/);
  });
}

test("the home page's buttons fit a narrow window", async ({ page, context }) => {
  await page.setViewportSize(NARROW);
  await show(page, context, HOMES[0] as HomePage);
  for (const button of await page.getByTestId("home-buttons").getByRole("button").all()) {
    const box = await button.boundingBox();
    expect(box && box.x + box.width).toBeLessThanOrEqual(NARROW.width);
  }
});

test("the two portals' drawings are different", async ({ browser }) => {
  const seen: string[] = [];
  for (const home of [HOMES[0], HOMES[2]] as HomePage[]) {
    const context = await browser.newContext();
    const page = await context.newPage();
    await show(page, context, home);
    seen.push((await facts(page, home.art)).background);
    await context.close();
  }
  expect(seen[0], "the tenant portal's drawing is not the admin portal's").not.toBe(seen[1]);
});

test("a long Tenants table: the drawing is never behind it or cut off by it", async ({ page, context }, info) => {
  const home = HOMES[2] as HomePage;
  await signIn(context, home.persona);
  // Registered after the stand-in API, so it answers first.
  await context.route("**/api/admin/tenants", (route) => route.fulfill({ json: { tenants: FIFTEEN } }));
  await open(page, home.persona, home.path);
  await page.getByText("Zenith Lending").waitFor();
  await page.evaluate(() => document.fonts.ready);
  await expect(page.getByRole("row")).toHaveCount(16); // the header and fifteen tenants
  await page.screenshot({ path: shot(info, `${info.project.name}-${home.id}-fifteen.png`), fullPage: true, animations: "disabled" });
  const found = await facts(page, home.art);
  checkBackdrop(found);
  // The last row is in the page, above whatever room is left for the drawing.
  const last = await page.getByText("Zenith Lending").boundingBox();
  expect(last && last.y + last.height, "the table ends above the drawing's room").toBeLessThanOrEqual(found.roomTop + 1);
});

test("no other screen has a backdrop", async ({ page, context }) => {
  await signIn(context, "tenant-admin");
  await open(page, "tenant-admin", "/users");
  await page.getByText("User Number 9").waitFor();
  await expect(page.getByTestId("home-backdrop")).toHaveCount(0);
  await open(page, "tenant-admin", "/settings");
  await page.getByText("Claude Sonnet").first().waitFor();
  await expect(page.getByTestId("home-backdrop")).toHaveCount(0);
});

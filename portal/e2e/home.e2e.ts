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
 * - the welcome heading stands on a navy band, a button lifts slightly under the pointer (and
 *   stays put for a viewer who asked for less motion), and a primary button is gold with navy
 *   words (owner, 2026-12-13).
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

// --- The bolder look, second step (owner, 2026-12-13) ---------------------------------------

const WHITE = "rgb(255, 255, 255)";
const NAVY = "rgb(20, 33, 61)";
const GOLD = "rgb(242, 182, 50)";

for (const home of [HOMES[0], HOMES[1]] as HomePage[]) {
  test(`${home.id}: the welcome heading stands on a navy band`, async ({ page, context }) => {
    await show(page, context, home);
    const band = page.getByTestId("home-welcome");
    const heading = band.getByRole("heading", { level: 1, name: "Welcome, Ada Lovelace" });
    await expect(heading).toBeVisible();
    // White words on the banner's navy: the colour behind the gradient is navy too, so the
    // words read even where a gradient is not drawn.
    const look = await band.evaluate((element) => {
      const style = getComputedStyle(element);
      const title = element.querySelector("h1") as HTMLElement;
      const other = document.querySelector("h2") as HTMLElement;
      return {
        colour: style.backgroundColor,
        image: style.backgroundImage,
        words: getComputedStyle(title).color,
        font: getComputedStyle(title).fontFamily,
        otherFont: getComputedStyle(other).fontFamily,
        size: getComputedStyle(title).fontSize,
      };
    });
    expect(look.colour, "the band is navy").toBe(NAVY);
    expect(look.image, "the band has the banner's gradient").toMatch(/^linear-gradient\(/);
    expect(look.words, "the heading is white").toBe(WHITE);
    expect(look.font, "the heading is in the portal's own font").toBe(look.otherFont);
    expect(look.size).toBe("24px");
    // The band is behind the heading, across the content, above the buttons, inside the window.
    const bandBox = await band.boundingBox();
    const headingBox = await heading.boundingBox();
    const buttons = await page.getByTestId("home-buttons").boundingBox();
    const width = page.viewportSize()?.width ?? 0;
    if (!bandBox || !headingBox || !buttons) throw new Error("the band, its heading or the buttons are not drawn");
    expect(headingBox.x).toBeGreaterThan(bandBox.x);
    expect(headingBox.y).toBeGreaterThan(bandBox.y);
    expect(headingBox.x + headingBox.width).toBeLessThanOrEqual(bandBox.x + bandBox.width);
    expect(headingBox.y + headingBox.height).toBeLessThan(bandBox.y + bandBox.height);
    expect(bandBox.y + bandBox.height, "the band is above the buttons").toBeLessThanOrEqual(buttons.y);
    expect(bandBox.x + bandBox.width, "the band is inside the window").toBeLessThanOrEqual(width);
    expect(Math.abs(bandBox.width - buttons.width), "the band is as wide as the content").toBeLessThan(60);
  });
}

test("the welcome band fits a narrow window, with a long name on it", async ({ page, context }, info) => {
  test.skip(info.project.name !== "1280", "the narrow check runs once");
  await page.setViewportSize(NARROW);
  await show(page, context, HOMES[0] as HomePage);
  const band = await page.getByTestId("home-welcome").boundingBox();
  const heading = await page.getByRole("heading", { level: 1 }).boundingBox();
  if (!band || !heading) throw new Error("the band or its heading is not drawn");
  expect(band.x + band.width).toBeLessThanOrEqual(NARROW.width);
  expect(heading.x + heading.width).toBeLessThanOrEqual(band.x + band.width);
  const pageWidth = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(pageWidth, "the page does not scroll sideways").toBeLessThanOrEqual(NARROW.width);
});

test("a home button lifts slightly under the pointer, and no other button moves", async ({ page, context }, info) => {
  await show(page, context, HOMES[0] as HomePage);
  const buttons = page.getByTestId("home-buttons").getByRole("button");
  const first = buttons.nth(0);
  const second = buttons.nth(1);
  const at = (target: typeof first) =>
    target.evaluate((element) => {
      const style = getComputedStyle(element);
      return { transform: style.transform, shadow: style.boxShadow, top: element.getBoundingClientRect().top };
    });
  const before = await at(first);
  expect(before.transform, "at rest a button is where it is laid out").toBe("none");
  expect(before.shadow).toBe("none");
  await first.hover();
  // The lift takes 120 ms: wait until it has ended.
  await expect.poll(async () => (await at(first)).transform).toBe("matrix(1, 0, 0, 1, 0, -3)");
  const lifted = await at(first);
  expect(lifted.shadow, "a lifted button has a soft shadow").not.toBe("none");
  expect(before.top - lifted.top, "three pixels, no more").toBeCloseTo(3, 1);
  expect((await at(second)).transform, "the button beside it stays").toBe("none");
  // The lift moves nothing else: the page does not scroll and its width is as it was.
  const pageWidth = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(pageWidth).toBeLessThanOrEqual(page.viewportSize()?.width ?? 0);
  await page.screenshot({ path: shot(info, `${info.project.name}-home-tenant-admin-hover.png`) });
  // Still a button from the keyboard and to the pointer: a click opens its screen.
  await first.click();
  await expect(page).toHaveURL(/\/ask$/);
});

test("for a viewer who asked for less motion, a home button changes colour and stays where it is", async ({ page, context }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await show(page, context, HOMES[0] as HomePage);
  const first = page.getByTestId("home-buttons").getByRole("button").first();
  const border = () => first.evaluate((element) => getComputedStyle(element).borderTopColor);
  const resting = await border();
  await first.hover();
  await expect.poll(border).not.toBe(resting);
  const style = await first.evaluate((element) => {
    const computed = getComputedStyle(element);
    return { transform: computed.transform, transition: computed.transitionDuration };
  });
  expect(style.transform, "it does not move").toBe("none");
  expect(style.transition, "and nothing is animated").toBe("0s");
});

const PRIMARY: { persona: Persona; path: string; button: string }[] = [
  { persona: "tenant-admin", path: "/users", button: "Invite user" },
  { persona: "master-admin", path: "/tenants", button: "Add tenant" },
  // A filter bar's Apply is a primary button on all four pages that have one (owner, 2026-12-13).
  { persona: "tenant-admin", path: "/ingestion", button: "Apply" },
  { persona: "master-admin", path: "/ingestion", button: "Apply" },
  { persona: "master-admin", path: "/audit", button: "Apply" },
  { persona: "master-admin", path: "/billing", button: "Apply" },
];

for (const primary of PRIMARY) {
  test(`a primary button is gold with navy words: ${primary.button} (${primary.persona} ${primary.path})`, async ({ page, context }) => {
    await signIn(context, primary.persona);
    await open(page, primary.persona, primary.path);
    const button = page.getByRole("button", { name: primary.button, exact: true });
    await expect(button).toBeVisible();
    // Opening a history or Billing selects Apply, which leaves the pointer on it: the button
    // is read at rest, with the pointer away.
    await page.mouse.move(0, 0);
    const look = () =>
      button.evaluate((element) => {
        const style = getComputedStyle(element);
        return { background: style.backgroundColor, words: style.color };
      });
    await expect.poll(async () => (await look()).background, { message: "the theme's gold" }).toBe(GOLD);
    expect((await look()).words, "navy on gold: 8.8 to 1").toBe(NAVY);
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

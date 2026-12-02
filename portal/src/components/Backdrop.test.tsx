import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Backdrop } from "./Backdrop";

// The home page's backdrop (owner, 2026-12-01): decorative, under the page's content, one
// drawing for each portal. How it looks is a rendered check (portal/e2e/home.e2e.ts).
describe("the home page's backdrop", () => {
  it("keeps the page's content as it is, and first", () => {
    render(
      <Backdrop kind="tenant">
        <h1>Welcome</h1>
      </Backdrop>,
    );
    const backdrop = screen.getByTestId("home-backdrop");
    expect(screen.getByRole("heading", { name: "Welcome" })).toBeInTheDocument();
    // The content comes before the drawing's room, in the page and for a screen reader.
    expect(backdrop.firstElementChild).toContainElement(screen.getByRole("heading"));
    expect(backdrop.lastElementChild).toBe(screen.getByTestId("home-backdrop-art"));
  });

  it("is hidden from assistive technology, with no text and no image element", () => {
    render(
      <Backdrop kind="admin">
        <p>Tenants</p>
      </Backdrop>,
    );
    const art = screen.getByTestId("home-backdrop-art");
    expect(art).toHaveAttribute("aria-hidden", "true");
    expect(art.textContent).toBe("");
    expect(art.querySelector("img, svg, picture, canvas, video")).toBeNull();
    expect(screen.queryByRole("img")).toBeNull();
  });

  it("draws the tenant portal's drawing in the tenant portal and the admin portal's in the admin portal", () => {
    const { unmount } = render(<Backdrop kind="tenant">x</Backdrop>);
    expect(screen.getByTestId("home-backdrop-art").firstElementChild).toHaveClass("home-backdrop__art--tenant");
    expect(screen.getByTestId("home-backdrop-art").firstElementChild).not.toHaveClass("home-backdrop__art--admin");
    unmount();
    render(<Backdrop kind="admin">x</Backdrop>);
    expect(screen.getByTestId("home-backdrop-art").firstElementChild).toHaveClass("home-backdrop__art--admin");
  });
});

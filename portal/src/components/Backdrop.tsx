/**
 * The home page's backdrop (owner, 2026-12-01): a decorative graphic on a data insights
 * theme, one for each portal, so that an admin can tell at a glance which portal they are
 * in. The tenant portal's is navy with gold accents; the admin portal's bronze and gold.
 *
 * It sits in a block of its own under the page's content, and takes whatever height is left
 * in the window. So it is never behind text or a control, and never cut off by one: where
 * little room is left it is not drawn at all (`backdrop.css`). Each drawing fades out at its
 * top, the side nearest the content.
 *
 * Decorative: a CSS background on an element that is hidden from assistive technology
 * (`aria-hidden`), with no text in it. No animation. The drawings are the portal's own
 * files (`assets/home-backdrop-*.svg`, drawn by `scripts/make_home_backdrops.py`), bundled
 * by Vite: served from the portal's own origin or inlined as a data: URL, both already in
 * the content security policy's img-src. Nothing is loaded from elsewhere.
 */

import type { ReactNode } from "react";

import "./backdrop.css";

export type BackdropKind = "tenant" | "admin";

export function Backdrop({ kind, children }: { kind: BackdropKind; children: ReactNode }) {
  return (
    <div className="home-backdrop" data-testid="home-backdrop">
      <div className="home-backdrop__content">{children}</div>
      <div className="home-backdrop__room" aria-hidden="true" data-testid="home-backdrop-art">
        <div className={`home-backdrop__art home-backdrop__art--${kind}`} />
      </div>
    </div>
  );
}

/**
 * A pane that slides out from the right of the screen (envelope types, slice 1; owner,
 * 2026-12-06): Cloudscape's split panel in its side position, the "split view" pattern
 * (select an item in a table, see its details beside the table).
 *
 * The split panel belongs to the app layout, which the shell renders, while what it shows
 * belongs to a page. So the shell hosts it (`useSidePaneHost`) and a page asks for it by
 * rendering `<SidePane>` with a component that renders a `SplitPanel`. The component is
 * rendered by the app layout, so it keeps its own state while the pane is open and closed,
 * as long as the page keeps asking.
 *
 * The pane is always on the side (`position: "side"`, no preferences button to move it to
 * the bottom), and closed it is hidden altogether (the panel's `closeBehavior: "hide"`): no
 * trigger is left at the edge of the screen. Cloudscape itself moves it below the content
 * on a window too narrow for both (under about 700 px).
 *
 * On a window too narrow for the pane's own tables beside the navigation (under
 * `navigationClosesBelow`: 1488 px in the tenant portal), the navigation closes while the pane
 * is open, and comes back as it was when the pane closes (owner, 2026-12-06). The viewer may
 * still open it while the pane is open; that choice lasts until the pane closes. A table in the
 * pane that is still too wide for it scrolls sideways inside the pane, on its own.
 *
 * A page rendered outside the shell (a component test) brings its own app layout for the
 * pane, so it works the same there.
 */

import AppLayout, { type AppLayoutProps } from "@cloudscape-design/components/app-layout";
import type { SplitPanelProps } from "@cloudscape-design/components/split-panel";
import { createContext, type ReactNode, useContext, useEffect, useState } from "react";

import "./sidePane.css";

export interface SidePaneRequest {
  open: boolean;
  /** A component that renders a Cloudscape `SplitPanel`. */
  panel: ReactNode;
  /** The pane's own close button was used. */
  onClose: () => void;
}

type Ask = (request: SidePaneRequest | null) => void;

const SidePaneContext = createContext<Ask | null>(null);

/** The pane is on the side, always. */
export const SIDE_PANE_PREFERENCES: AppLayoutProps.SplitPanelPreferences = { position: "side" };

/** What every pane's `SplitPanel` sets: hidden when closed, no way to move it to the bottom. */
export const SIDE_PANE_PANEL: Pick<SplitPanelProps, "closeBehavior" | "hidePreferencesButton"> = {
  closeBehavior: "hide",
  hidePreferencesButton: true,
};

/** What goes inside a pane's `SplitPanel`: its tables keep their words whole where they fit
 * (`sidePane.css`). A plain element, since Cloudscape's own components take no class. */
export function SidePaneContent({ children }: { children: ReactNode }) {
  return <div className="side-pane-content">{children}</div>;
}

/** The pane's width when it first opens: as wide as the dialog it replaced (820 px) where
 * the window has room, and otherwise what is left once the navigation (open, or closed to its
 * rail) and the table's key columns have theirs. The viewer can drag it wider or narrower;
 * Cloudscape keeps at least 280 px for the content beside it. */
export const PANE_MAX_WIDTH = 820;
export const PANE_MIN_WIDTH = 320;
/** What the history table's key columns need beside the pane (File name, Status and the
 * selection column, with the layout's own gaps): measured, they fit in 450 px. */
export const ROOM_FOR_THE_TABLE = 450;
/** What a closed navigation still takes: Cloudscape's rail with the button that opens it
 * (60 px, measured in the rendered check). */
export const CLOSED_NAVIGATION_WIDTH = 60;
export function defaultPaneWidth(windowWidth: number, navigationWidth: number): number {
  return Math.round(
    Math.min(PANE_MAX_WIDTH, Math.max(PANE_MIN_WIDTH, windowWidth - navigationWidth - ROOM_FOR_THE_TABLE)),
  );
}

/** The window width below which the navigation closes while the pane is open: under it, the
 * pane could not have its full 820 px beside the open navigation and the table's key columns
 * (1488 px for the tenant portal's 218 px navigation). Its tables are as wide as the dialog's
 * were, so at 820 px they fit. */
export function navigationClosesBelow(navigationWidth: number): number {
  return PANE_MAX_WIDTH + navigationWidth + ROOM_FOR_THE_TABLE;
}

/** Cloudscape's own breakpoint below which the navigation starts closed. */
const MOBILE_BELOW = 688;

function windowWidth(): number {
  return typeof window === "undefined" ? 1280 : window.innerWidth;
}

/** The shell's side of it: the props for its app layout (the pane, and the navigation's
 * state, which the pane can close for a while), and the provider for its content. */
export function useSidePaneHost(navigationWidth: number): {
  layout: Pick<
    AppLayoutProps,
    | "splitPanel"
    | "splitPanelOpen"
    | "onSplitPanelToggle"
    | "splitPanelPreferences"
    | "splitPanelSize"
    | "onSplitPanelResize"
    | "navigationOpen"
    | "onNavigationChange"
  >;
  provide: (children: ReactNode) => ReactNode;
} {
  const [request, setRequest] = useState<SidePaneRequest | null>(null);
  const [width, setWidth] = useState(windowWidth);
  // The viewer's own choice for the navigation, and the one made while the pane crowds it.
  const [navigation, setNavigation] = useState(() => windowWidth() >= MOBILE_BELOW);
  const [navigationBesidePane, setNavigationBesidePane] = useState<boolean | null>(null);
  // A width the viewer dragged the pane to; until then the pane takes its default.
  const [dragged, setDragged] = useState<number | null>(null);
  const open = request?.open ?? false;

  useEffect(() => {
    const measure = () => setWidth(window.innerWidth);
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, []);
  // A choice made while the pane was open lasts until it closes (reset as the pane closes, in
  // the render that closes it).
  const [wasOpen, setWasOpen] = useState(open);
  if (wasOpen !== open) {
    setWasOpen(open);
    if (!open) setNavigationBesidePane(null);
  }

  const crowded = open && width < navigationClosesBelow(navigationWidth);
  const navigationOpen = crowded ? (navigationBesidePane ?? false) : navigation;
  return {
    layout: {
      splitPanel: request?.panel,
      splitPanelOpen: open,
      onSplitPanelToggle: ({ detail }) => {
        if (!detail.open) request?.onClose();
      },
      splitPanelPreferences: SIDE_PANE_PREFERENCES,
      splitPanelSize: dragged ?? defaultPaneWidth(width, navigationOpen ? navigationWidth : CLOSED_NAVIGATION_WIDTH),
      onSplitPanelResize: ({ detail }) => setDragged(detail.size),
      navigationOpen,
      onNavigationChange: ({ detail }) => {
        if (crowded) setNavigationBesidePane(detail.open);
        else setNavigation(detail.open);
      },
    },
    provide: (children) => <SidePaneContext.Provider value={setRequest}>{children}</SidePaneContext.Provider>,
  };
}

/**
 * A page's side pane. `children` is a component that renders a `SplitPanel`; it stays
 * mounted while the page does, and the pane shows it while `open`.
 */
export function SidePane({ open, onClose, children }: { open: boolean; onClose: () => void; children: ReactNode }) {
  const ask = useContext(SidePaneContext);
  // Every render: the shell then renders the panel with this render's props. The shell's own
  // re-render does not render the page again (its children are the same), so this ends here.
  useEffect(() => {
    ask?.({ open, onClose, panel: children });
  });
  useEffect(() => () => ask?.(null), [ask]);
  if (ask) return null;
  return (
    <AppLayout
      navigationHide
      toolsHide
      content={null}
      splitPanel={children}
      splitPanelOpen={open}
      splitPanelPreferences={SIDE_PANE_PREFERENCES}
      onSplitPanelToggle={({ detail }) => {
        if (!detail.open) onClose();
      }}
    />
  );
}

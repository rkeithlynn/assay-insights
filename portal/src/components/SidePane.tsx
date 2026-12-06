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
 * the window has room, and otherwise what is left once the navigation and the table's key
 * columns have theirs (590 px in a window 1280 px wide). The viewer can drag it wider or
 * narrower; Cloudscape keeps at least 280 px for the content beside it. */
export const PANE_MAX_WIDTH = 820;
export const PANE_MIN_WIDTH = 320;
export const ROOM_BESIDE_THE_PANE = 690;
export function defaultPaneWidth(windowWidth: number): number {
  return Math.round(Math.min(PANE_MAX_WIDTH, Math.max(PANE_MIN_WIDTH, windowWidth - ROOM_BESIDE_THE_PANE)));
}

/** The shell's side of it: the props for its app layout, and the provider for its content. */
export function useSidePaneHost(): {
  layout: Pick<
    AppLayoutProps,
    "splitPanel" | "splitPanelOpen" | "onSplitPanelToggle" | "splitPanelPreferences" | "splitPanelSize" | "onSplitPanelResize"
  >;
  provide: (children: ReactNode) => ReactNode;
} {
  const [request, setRequest] = useState<SidePaneRequest | null>(null);
  const [size, setSize] = useState(() => defaultPaneWidth(typeof window === "undefined" ? 1280 : window.innerWidth));
  return {
    layout: {
      splitPanel: request?.panel,
      splitPanelOpen: request?.open ?? false,
      onSplitPanelToggle: ({ detail }) => {
        if (!detail.open) request?.onClose();
      },
      splitPanelPreferences: SIDE_PANE_PREFERENCES,
      splitPanelSize: size,
      onSplitPanelResize: ({ detail }) => setSize(detail.size),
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

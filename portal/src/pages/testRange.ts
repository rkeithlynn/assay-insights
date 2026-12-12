/**
 * For tests that render a history: choose a Received range and apply it, as a viewer does
 * (owner, 2026-12-07 and 2026-12-08: the filter opens with "Last 24 hours" chosen, and nothing is
 * asked for until Apply).
 * Synchronous, so a render helper can call it straight after rendering.
 */

import { fireEvent, screen } from "@testing-library/react";

export function applyRange(label = "Last 7 days"): void {
  fireEvent.click(screen.getByText("Last 24 hours"));
  fireEvent.click(screen.getByText(label));
  // The picker's own Apply (its words come from Cloudscape's messages, which jsdom has not).
  const pickerApply = document.querySelector('button[class*="awsui_apply-button"]');
  if (!pickerApply) throw new Error("the range picker's Apply button is not there");
  fireEvent.click(pickerApply);
  const barApply = document.querySelector("[data-testid=filter-apply] button");
  if (!barApply) throw new Error("the filter's Apply button is not there");
  fireEvent.click(barApply);
}

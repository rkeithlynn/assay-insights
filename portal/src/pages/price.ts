/**
 * How a price shows, everywhere one does (owner, 2026-11-29). The API sends a model's price
 * as a decimal with six places ("1.100000"). A person reads two, or as many as the price
 * needs, and never trailing zeros beyond two: "$1.10", "$15.00", "$0.25", "$0.0015".
 */

const DECIMAL = /^(-?\d+)(?:\.(\d+))?$/;

/** A decimal as money: at least two places, more only where the digits are not zero. */
export function formatPrice(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "-";
  const parts = DECIMAL.exec(String(value).trim());
  // Not a plain decimal: shown as it came, never guessed at.
  if (!parts) return `$${String(value)}`;
  const whole = parts[1] ?? "0";
  const fraction = (parts[2] ?? "").replace(/0+$/, "").padEnd(2, "0");
  return `$${whole}.${fraction}`;
}

/** A model's two prices, as Settings and the Models panel show them. */
export function pricePerMillion(model: { price_in: string; price_out: string }): string {
  return `${formatPrice(model.price_in)} in / ${formatPrice(model.price_out)} out per million tokens`;
}

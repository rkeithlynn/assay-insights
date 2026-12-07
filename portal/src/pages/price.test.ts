import { describe, expect, it } from "vitest";

import { formatPrice, pricePerMillion } from "./price";
import { price } from "./Settings";

describe("a price (owner, 2026-11-29)", () => {
  it("shows two decimal places when that is all the price needs", () => {
    expect(formatPrice("1.100000")).toBe("$1.10");
    expect(formatPrice("1.000000")).toBe("$1.00");
    expect(formatPrice("15.000000")).toBe("$15.00");
    expect(formatPrice("0.250000")).toBe("$0.25");
    expect(formatPrice("75")).toBe("$75.00");
    expect(formatPrice("3.5")).toBe("$3.50");
  });

  it("shows as many places as the price needs, and no trailing zeros beyond two", () => {
    expect(formatPrice("0.001500")).toBe("$0.0015");
    expect(formatPrice("0.100000")).toBe("$0.10");
    expect(formatPrice("1.125000")).toBe("$1.125");
    expect(formatPrice("0.000001")).toBe("$0.000001");
  });

  it("never shows six places for a price that needs fewer", () => {
    for (const value of ["1.100000", "5.000000", "0.250000", "0.001500", "15.000000"]) {
      expect(formatPrice(value)).not.toMatch(/0{3,}$/);
      expect(formatPrice(value)).not.toMatch(/\.\d{2,}0$/);
    }
  });

  it("takes a number as well as the API's text, and does not guess at anything else", () => {
    expect(formatPrice(1.1)).toBe("$1.10");
    expect(formatPrice(null)).toBe("-");
    expect(formatPrice("")).toBe("-");
    expect(formatPrice("free")).toBe("$free");
  });

  it("is what Settings and the Models panel show for a model", () => {
    const model = { price_in: "1.100000", price_out: "5.500000" };
    expect(pricePerMillion(model)).toBe("$1.10 in / $5.50 out per million tokens");
    expect(price(model)).toBe(pricePerMillion(model));
  });
});

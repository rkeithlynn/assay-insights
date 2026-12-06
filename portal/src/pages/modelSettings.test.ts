import { describe, expect, it } from "vitest";

import { modelSettings } from "./modelSettings";

describe("a catalog model's request settings, as the Models panel says them", () => {
  it("says whether the tool is marked strict, on or off", () => {
    expect(modelSettings({ strict_tools: true, long_prompt_tokens: null })).toBe("Strict tools: on");
    expect(modelSettings({ strict_tools: false, long_prompt_tokens: null })).toBe("Strict tools: off");
    expect(modelSettings({ strict_tools: false })).toBe("Strict tools: off");
  });

  it("names the long-prompt threshold only where the model has one", () => {
    expect(modelSettings({ strict_tools: false, long_prompt_tokens: 100000 })).toBe(
      "Strict tools: off · Long-prompt threshold: 100,000 tokens",
    );
    expect(modelSettings({ strict_tools: true, long_prompt_tokens: 1000000 })).toBe(
      "Strict tools: on · Long-prompt threshold: 1,000,000 tokens",
    );
  });

  it("never says valid, default or a price", () => {
    for (const model of [
      { strict_tools: true, long_prompt_tokens: null },
      { strict_tools: false, long_prompt_tokens: 100000 },
    ]) {
      expect(modelSettings(model)).not.toMatch(/default|\$|price/i);
    }
  });
});

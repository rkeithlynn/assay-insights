/**
 * A catalog model's two request settings, as the admin portal's Models panel says them
 * (owner, 2026-12-04). Master roles only: the tenant's Settings shows neither.
 *
 * - Strict tools: whether a request to the model marks its tool `strict`.
 * - The long-prompt threshold: for a model AWS charges a higher price above that many prompt
 *   tokens. The pipeline keeps each request to such a model under it.
 */

export interface ModelSettings {
  strict_tools: boolean;
  long_prompt_tokens?: number | null;
}

export function modelSettings(model: ModelSettings): string {
  const parts = [`Strict tools: ${model.strict_tools ? "on" : "off"}`];
  if (model.long_prompt_tokens !== null && model.long_prompt_tokens !== undefined) {
    parts.push(`Long-prompt threshold: ${model.long_prompt_tokens.toLocaleString("en-US")} tokens`);
  }
  return parts.join(" · ");
}

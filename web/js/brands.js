import icons from "../vendor/brand-icons/icons.js";
import { esc } from "./util.js";

const RULES = [
  // agent harnesses and coding tools (before their model families)
  [/claude[\s-]?code/i, "claudecode"], [/\bcodex\b/i, "codex"], [/\bcursor\b/i, "cursor"], [/openhands|open[\s-]?devin/i, "openhands"],
  [/\bcline\b/i, "cline"], [/roo[\s-]?code/i, "roocode"], [/github[\s-]?copilot/i, "githubcopilot"], [/\bcopilot\b/i, "copilot"],
  [/windsurf|codeium/i, "windsurf"], [/\bopencode\b/i, "opencode"], [/\bgoose\b/i, "goose"], [/\bamp\b/i, "amp"], [/\bkiro\b/i, "kiro"],
  [/\btrae\b/i, "trae"], [/\bdevin\b/i, "devin"], [/\bmanus\b/i, "manus"], [/\breplit\b/i, "replit"], [/\bv0\b/i, "v0"], [/lovable/i, "lovable"],
  [/\bdify\b/i, "dify"], [/langchain|langgraph/i, "langchain"], [/crew[\s-]?ai/i, "crewai"], [/\bn8n\b/i, "n8n"], [/open[\s-]?webui/i, "openwebui"],
  // model families
  [/claude|opus|sonnet|haiku|fable/i, "claude"], [/anthropic/i, "anthropic"],
  [/\bgpt|\bo[134](-mini|-pro)?\b|openai|chatgpt/i, "openai"],
  [/gemini/i, "gemini"], [/gemma/i, "gemma"], [/\bgoogle\b|palm|bard/i, "google"],
  [/llama|\bmeta\b/i, "meta"], [/mistral|mixtral|codestral|magistral|devstral/i, "mistral"],
  [/deepseek/i, "deepseek"], [/qwen|qwq|tongyi/i, "qwen"], [/grok/i, "grok"], [/\bxai\b|x\.ai/i, "xai"],
  [/hunyuan/i, "hunyuan"], [/kimi/i, "kimi"], [/moonshot/i, "moonshot"], [/glm|zhipu|chatglm/i, "zhipu"],
  [/minimax|abab/i, "minimax"], [/doubao|seed-?\d/i, "doubao"], [/step-?\d|stepfun/i, "stepfun"], [/command[\s-]?r|cohere|aya/i, "cohere"],
  [/perplexity|sonar/i, "perplexity"], [/nemotron|nvidia/i, "nvidia"], [/\bphi-?\d|microsoft/i, "microsoft"],
  // platforms and gateways
  [/azure/i, "azure"], [/bedrock/i, "bedrock"], [/\baws\b|amazon|nova/i, "aws"], [/vertex/i, "vertexai"], [/\bgroq\b/i, "groq"],
  [/together/i, "together"], [/fireworks/i, "fireworks"], [/openrouter/i, "openrouter"], [/ollama/i, "ollama"], [/hugging\s?face/i, "huggingface"],
];

export function brand(name) {
  if (!name) return "";
  const key = RULES.find(([pattern]) => pattern.test(name))?.[1];
  const icon = icons[key];
  if (!icon) {
    const letters = name.match(/[\p{L}\p{N}]+/gu) || [];
    const text = letters.length > 1 ? letters[0][0] + letters[1][0] : letters[0]?.slice(0, 2);
    return text ? `<span class="brand-mark initials" aria-hidden="true">${esc(text.toUpperCase())}</span>` : "";
  }
  const mark = icon.color
    ? `<img alt="" width="16" height="16" src="data:image/svg+xml,${encodeURIComponent(icon.svg)}">`
    : icon.svg;
  return `<span class="brand-mark" aria-hidden="true">${mark}</span>`;
}

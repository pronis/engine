const CLOUD_PREFIXES = [
  'gpt-',
  'o1-',
  'o3-',
  'o4-',
  'claude-',
  'gemini-',
  'openrouter/',
  'MiniMax-',
  'chatgpt-',
];

function telemetryString(data: unknown, key: string): string | undefined {
  if (!data || typeof data !== 'object') return undefined;
  const telemetry = (data as { telemetry?: unknown }).telemetry;
  if (!telemetry || typeof telemetry !== 'object') return undefined;
  const value = (telemetry as Record<string, unknown>)[key];
  if (typeof value !== 'string' || !value.trim()) return undefined;
  return value.trim();
}

export const engineFromCompletionChunk = (data: unknown) => telemetryString(data, 'engine');

// The backend's display name for the model (the door's ``pronis_own.name``).
export const modelNameFromCompletionChunk = (data: unknown) =>
  telemetryString(data, 'model_name');

/**
 * Audio this completion produced, if any.
 *
 * Read it from the completion itself. Asking /api/digest instead answers a
 * different question -- whether a digest exists at all -- so once the morning
 * digest had ever written a .wav, every ordinary reply rendered a player for
 * that recording.
 */
export function audioFromCompletionChunk(
  data: unknown,
): { url: string } | undefined {
  if (!data || typeof data !== 'object') return undefined;
  const audio = (data as { audio?: unknown }).audio;
  if (!audio || typeof audio !== 'object') return undefined;
  const url = (audio as { url?: unknown }).url;
  if (typeof url !== 'string' || !url.trim()) return undefined;
  return { url: url.trim() };
}

export function resolveChatEngine({
  routedEngine,
  serverEngine,
  selectedModel,
  selectedOwner,
}: {
  routedEngine?: string;
  serverEngine?: string;
  selectedModel: string;
  selectedOwner?: string;
}): string {
  // The finish chunk describes the backend that handled this exact request.
  // /v1/info describes only the server's configured wrapper (often "multi").
  if (routedEngine?.trim()) return routedEngine.trim();
  if (serverEngine?.trim()) return serverEngine.trim();
  if (selectedOwner === 'litellm') return 'litellm';
  return CLOUD_PREFIXES.some((prefix) => selectedModel.startsWith(prefix))
    ? 'cloud'
    : 'ollama';
}

// What a model is called on screen: the backend's name for it, else the id.
export function modelDisplayName(
  models: ReadonlyArray<{ id: string; name?: string | null }>,
  id: string,
): string {
  return models.find((m) => m.id === id)?.name || id;
}

const VENDORS = new Set([
  'nvidia', 'meta', 'mistralai', 'google', 'microsoft', 'openai', 'anthropic',
  'deepseek-ai', 'ibm', 'amd', 'apple', 'unsloth',
]);
const SIZE = /^\d+(\.\d+)?[BbMm]$/;
const QUANT = /^(UD|GGUF|IQ\d.*|Q\d.*|F16|BF16|F32)$/i;

// Family plus size for the footer's one line: `NVIDIA-Nemotron-3-Nano-4B-UD-Q4_K_XL`
// becomes `Nemotron-4B`. Without a size token the name only loses its org
// prefix and quantisation suffix; never empty.
export function shortModelName(name: string): string {
  const base = name.split('/').pop() ?? name;
  const tokens = base.replace(/\.gguf$/i, '').split('-').filter(Boolean);
  const size = tokens.find((t) => SIZE.test(t));
  if (!size) return tokens.filter((t) => !QUANT.test(t)).join('-') || name;
  // A vendor is dropped only when a word follows ("GLM-4-9B" keeps GLM).
  const vendor = /^[A-Z]{2,}$/.test(tokens[0]) || VENDORS.has(tokens[0].toLowerCase());
  const rest = vendor && /^[A-Za-z]/.test(tokens[1] ?? '') ? tokens.slice(1) : tokens;
  const family = rest[0];
  return family === size ? size : `${family}-${size}`;
}

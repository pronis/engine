import { isTauri } from './api';
import { stripThinkTags } from './message-text';

export const ANSWER_READY_TITLE = 'Answer ready';
const BODY_MAX = 100;

/** Rough plain text of a markdown answer: enough for a one-line preview, not a parser. */
export function previewText(markdown: string): string {
  const plain = stripThinkTags(markdown)
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+\.)\s+/gm, '')
    .replace(/[*_`~]+/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  return plain.length > BODY_MAX ? `${plain.slice(0, BODY_MAX).trimEnd()}…` : plain;
}

/**
 * A finished chat answer while the window is in the background: one system notification.
 * No-op outside the desktop app and while focused. There is no existing on/off setting for
 * system notifications to honour. shortcut: clicking does not focus the window — the
 * plugin's onAction is mobile-only.
 */
export async function notifyAnswerReady(answer: string): Promise<void> {
  if (!isTauri() || document.hasFocus()) return;
  const body = previewText(answer);
  if (!body) return;
  try {
    const { isPermissionGranted, requestPermission, sendNotification } = await import(
      '@tauri-apps/plugin-notification'
    );
    if (!(await isPermissionGranted()) && (await requestPermission()) !== 'granted') return;
    sendNotification({ title: ANSWER_READY_TITLE, body });
  } catch {
    // a notification is a courtesy; never break the chat turn over it
  }
}

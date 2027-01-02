// The phone's assistant role, from the Android shell (MainActivity.kt, Assistant). The panel the
// role opens is src/assist/.
import { useAppStore } from './store';

export interface AssistantBridge {
  /** "unsupported" before Android 12, "on" when Pronis is the phone's assistant */
  status(): 'unsupported' | 'on' | 'off';
  mic(): boolean;
  askMic(): void;
  /** opens Android's page where the person picks the assistant */
  choose(): void;
}

export const assistantBridge = (): AssistantBridge | undefined =>
  typeof window === 'undefined' ? undefined : (window as unknown as { HaiAssistant?: AssistantBridge }).HaiAssistant;

/** The app stays open behind the panel, which writes chats and settings of its own: read them as they are written
 * ("storage" comes from another page only), and when the app is back in front. */
export function followPanel(go: (path: string) => void): () => void {
  if (!assistantBridge()) return () => {};
  const read = () => {
    const s = useAppStore.getState();
    // An answer being written here is newer than what is saved.
    if (!s.streamState.isStreaming) s.readStorage();
  };
  const seen = () => { if (document.visibilityState === 'visible') read(); };
  const open = (e: Event) => {
    const chat = /^\/chat\/(.+)$/.exec(String((e as CustomEvent).detail))?.[1];
    if (!chat) return;
    read();
    useAppStore.getState().selectConversation(chat);
    go('/');
  };
  document.addEventListener('visibilitychange', seen);
  window.addEventListener('storage', read);
  window.addEventListener('pronis-open', open);
  return () => {
    document.removeEventListener('visibilitychange', seen);
    window.removeEventListener('storage', read);
    window.removeEventListener('pronis-open', open);
  };
}

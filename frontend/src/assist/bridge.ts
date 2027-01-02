/** What the Android window tells the page on every opening (AssistSession.kt). */
export interface Shown {
  locked: boolean;
  /** the app may use the microphone */
  mic: boolean;
}

interface Bridge {
  ready(): void;
  close(): void;
  open(path: string): void;
  askMic(): void;
  /** asks for the PIN, face or finger, then opens the panel again */
  unlock(): void;
  asked(): void;
}

/** The Android window's side; absent in a browser. */
export const bridge = (): Bridge | undefined => (window as unknown as { PronisAssist?: Bridge }).PronisAssist;

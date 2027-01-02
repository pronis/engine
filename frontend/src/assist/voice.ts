// Whether a person is speaking, told by the Silero model on the phone itself: the level of the sound
// alone takes a car or a café for a voice that never stops. vite.assist.config.ts puts its files in vad/.
import { MicVAD } from '@ricky0123/vad-web';

const FILES = new URL('vad/', document.baseURI).href;
/** Silero's own two thresholds: a voice begins over the first and holds until it falls under the second. */
const BEGINS = 0.5;
const HOLDS = 0.35;

/** Listens to an open microphone it does not own. `heard` gets every change, or null once when no
 * detector runs here (a WebView too old for it): nothing then ends a question but a tap. */
export function watchVoice(stream: MediaStream, heard: (voice: boolean | null) => void): () => void {
  let over = false;
  let voice = false;
  let vad: MicVAD | undefined;
  const end = () => void vad?.destroy().catch(() => {});
  void (async () => {
    try {
      vad = await MicVAD.new({
        model: 'v6', baseAssetPath: FILES, onnxWASMBasePath: FILES, startOnLoad: false,
        getStream: async () => stream, pauseStream: async () => {},
        ortConfig: (ort) => { ort.env.logLevel = 'error'; ort.env.wasm.numThreads = 1; },
        onFrameProcessed: ({ isSpeech }) => {
          const now = isSpeech >= (voice ? HOLDS : BEGINS);
          if (!over && now !== voice) heard((voice = now));
        },
      });
      await vad.start(); // also when it is over by now: only a started one can free its model
      if (over) end();
    } catch (err) {
      console.error('The voice detector did not start', err);
      if (!over) heard(null);
    }
  })();
  return () => { over = true; if (vad?.listening) end(); };
}

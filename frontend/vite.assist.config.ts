import { readFileSync } from 'fs';
import path from 'path';
import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

/** What the voice detector (src/assist/voice.ts) fetches by name while it runs. */
const voiceFiles: Plugin = {
  name: 'voice-files',
  generateBundle() {
    for (const file of ['@ricky0123/vad-web/dist/silero_vad_v6.onnx', '@ricky0123/vad-web/dist/vad.worklet.bundle.min.js',
      'onnxruntime-web/dist/ort-wasm-simd-threaded.mjs', 'onnxruntime-web/dist/ort-wasm-simd-threaded.wasm']) {
      this.emitFile({ type: 'asset', fileName: `vad/${path.basename(file)}`, source: readFileSync(path.resolve(import.meta.dirname, 'node_modules', file)) });
    }
  },
};

// The phone assistant's panel: one small page beside the app, served by AssistSession.kt from the
// APK's assets. A build of its own, so the long press never loads the app's bundle or its wake-word model.
export default defineConfig({
  base: './',
  publicDir: false,
  resolve: { alias: { '@': path.resolve(import.meta.dirname, './src') } },
  plugins: [react(), tailwindcss(), voiceFiles],
  build: {
    outDir: 'dist-assist/assist',
    emptyOutDir: true,
    target: ['chrome87'],
    rolldownOptions: { input: 'assist.html' },
  },
});

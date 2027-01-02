import path from 'path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

// The phone assistant's panel: one small page beside the app, served by AssistSession.kt from the
// APK's assets. A build of its own, so the long press never loads the app's bundle or its wake-word model.
export default defineConfig({
  base: './',
  publicDir: false,
  resolve: { alias: { '@': path.resolve(import.meta.dirname, './src') } },
  plugins: [react(), tailwindcss()],
  build: {
    outDir: 'dist-assist/assist',
    emptyOutDir: true,
    target: ['chrome87'],
    rolldownOptions: { input: 'assist.html' },
  },
});

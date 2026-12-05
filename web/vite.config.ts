import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import path from 'node:path';
import { defineConfig } from 'vite';
import { viteSingleFile } from 'vite-plugin-singlefile';

const demo = process.env.VITE_DEMO === '1';

export default defineConfig({
  base: demo ? './' : '/',
  plugins: [react(), tailwindcss(), ...(demo ? [viteSingleFile()] : [])],
  resolve: { alias: { '@': path.resolve(import.meta.dirname, 'src') } },
  build: demo ? { outDir: 'dist-demo', assetsInlineLimit: 100_000_000 } : {},
  server: {
    host: '127.0.0.1',
    proxy: { '/api': 'http://127.0.0.1:8765' },
  },
});

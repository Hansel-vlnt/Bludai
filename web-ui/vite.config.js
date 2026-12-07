import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import path from 'path';

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    tailwindcss(),
    react(),
  ],
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
    },
  },
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: 'react-vendor',
              test: /[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/,
            },
            {
              name: 'aria-vendor',
              test: /[\\/]node_modules[\\/](react-aria-components|@react-aria|@react-stately|@react-types|@internationalized)[\\/]/,
            },
            {
              name: 'markdown-vendor',
              test: /[\\/]node_modules[\\/](react-markdown|remark-|rehype-|unified|mdast-|hast-|micromark|vfile|unist-)/,
            },
            {
              name: 'icons-vendor',
              test: /[\\/]node_modules[\\/](lucide-react|@remixicon)[\\/]/,
            },
          ],
        },
      },
    },
  },
});

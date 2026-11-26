import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// In development the SPA talks to Django through this proxy, so there is no
// CORS to configure. changeOrigin stays false on purpose: the browser's Host
// header (e.g. acme.localhost:5173) must reach Django for subdomain tenancy.
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.VITE_API_PROXY ?? 'http://localhost:8000',
        changeOrigin: false,
      },
    },
  },
  test: {
    environment: 'jsdom',
    include: ['tests/**/*.test.js'],
  },
})

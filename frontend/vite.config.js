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
      // With the slash: '/api' alone would also send the app's own /api-keys page
      // to Django (a 404 on reload). nginx matches ^/api/ in production the same way.
      '/api/': {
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

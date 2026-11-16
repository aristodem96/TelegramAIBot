import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import path from 'node:path'
import { VitePWA } from 'vite-plugin-pwa'
import type { Plugin } from 'vite'
import { defineConfig } from 'vitest/config'

// In development the API is proxied, so the panel and the API share one origin (cookies need no CORS tricks).
const API = process.env.VITE_API_PROXY ?? 'http://localhost:8000'

/** The built `index.html` is the shell of the panel and is served as `/app.html`: `/index.html` itself is not a page
 * (nginx sends it to `/`), and `/` is the prerendered landing page (scripts/prerender.mjs). */
function appShell(): Plugin {
  return {
    name: 'app-shell',
    enforce: 'post',
    generateBundle: {
      order: 'post',
      handler(_options, bundle) {
        const html = bundle['index.html']
        if (!html) return
        delete bundle['index.html']
        html.fileName = 'app.html'
        bundle['app.html'] = html
      },
    },
  }
}

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    appShell(),
    VitePWA({
      registerType: 'autoUpdate',
      includeAssets: ['favicon.svg'],
      manifest: {
        name: 'Telebot',
        short_name: 'Telebot',
        description: 'Independent ecosystem for managing Telegram accounts (not affiliated with Telegram)',
        theme_color: '#6d28d9',
        background_color: '#ffffff',
        display: 'standalone',
        start_url: '/',
        icons: [
          { src: 'pwa-192.png', sizes: '192x192', type: 'image/png' },
          { src: 'pwa-512.png', sizes: '512x512', type: 'image/png' },
          { src: 'pwa-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
        ],
      },
      workbox: {
        // Only the panel's pages fall back to the cached shell (`/app.html`). The public pages (landing, terms, privacy,
        // sign-in, sign-up in three languages) are prerendered files of their own that nginx serves: the service
        // worker never answers them with the shell, so each keeps its own title, canonical and language.
        // A new service worker takes over at once (an old one, which served `index.html`, is replaced and its cache
        // cleared): nobody keeps a stale shell.
        skipWaiting: true,
        clientsClaim: true,
        cleanupOutdatedCaches: true,
        navigateFallback: '/app.html',
        navigateFallbackAllowlist: [
          /^\/(accounts|chats|discovery|premium|joining|catalog|posts|ai|campaigns|auto-replies|history|interaction|profiles|analytics|billing|admin|faq|settings|verify-email|forgot-password|reset-password)(\/|$)/,
        ],
        // The API is never served from the cache: data must be live, and tokens must not be stored. Files that nginx
        // serves itself (sitemap.xml, robots.txt, images…) are opened as they are, not as a page of the app.
        navigateFallbackDenylist: [/^\/api\//, /^\/docs/, /^\/openapi\.json/, /^\/health$/, /\.[a-z0-9]+$/i],
      },
    }),
  ],
  resolve: { alias: { '@': path.resolve(__dirname, 'src') } },
  server: { port: 5173, proxy: { '/api': API } },
  test: { environment: 'jsdom', globals: true, setupFiles: ['./src/test-setup.ts'], css: false },
})

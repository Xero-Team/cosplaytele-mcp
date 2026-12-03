import { fileURLToPath } from 'node:url'

// The Nitro server proxies /api to the Python process. Override at runtime with
// NUXT_API_BASE (for example when the API lives on another host or port).
const apiBase = process.env.NUXT_API_BASE || 'http://127.0.0.1:8000'

export default defineNuxtConfig({
  compatibilityDate: '2026-12-01',
  devtools: { enabled: false },
  modules: ['@nuxt/image', '@vite-pwa/nuxt', '@nuxt/eslint', '@nuxt/icon'],

  icon: {
    // Lucide is the single icon language for the whole UI. The collection is
    // bundled on the server and the used glyphs are scanned into the client
    // bundle, so icons never hit the Iconify API at runtime. The local
    // endpoint avoids /api, which the Nitro proxy forwards to Python.
    mode: 'svg',
    localApiEndpoint: '/_icons',
    serverBundle: { collections: ['lucide'] },
    clientBundle: { scan: true, sizeLimitKb: 512 },
  },

  css: [
    'lightgallery/css/lightgallery.css',
    'lightgallery/css/lg-zoom.css',
    'lightgallery/css/lg-thumbnail.css',
    'lightgallery/css/lg-fullscreen.css',
    'lightgallery/css/lg-autoplay.css',
    '~/assets/css/main.css',
  ],

  app: {
    head: {
      htmlAttrs: { lang: 'zh-CN' },
      title: 'CosplayTele',
      meta: [
        { name: 'viewport', content: 'width=device-width, initial-scale=1, viewport-fit=cover' },
        { name: 'theme-color', content: '#0d0f12' },
        { name: 'referrer', content: 'no-referrer' },
        { name: 'robots', content: 'noindex, nofollow' },
        { name: 'description', content: 'Gallery browser for the cosplaytele-mcp sources.' },
      ],
      link: [
        { rel: 'manifest', href: '/manifest.webmanifest' },
        { rel: 'icon', type: 'image/svg+xml', href: '/icon.svg' },
        { rel: 'apple-touch-icon', href: '/icon-192.png' },
      ],
    },
  },

  runtimeConfig: {
    apiBase,
    public: {},
  },

  image: {
    provider: 'cosplaytele',
    providers: {
      cosplaytele: {
        provider: fileURLToPath(new URL('./image-provider.ts', import.meta.url)),
        options: { baseURL: '/api/img' },
      },
    },
  },

  pwa: {
    registerType: 'autoUpdate',
    strategies: 'generateSW',
    manifest: {
      name: 'CosplayTele',
      short_name: 'CosplayTele',
      description: 'Ad-free viewer for the gallery sources behind cosplaytele-mcp.',
      start_url: '/search',
      scope: '/',
      display: 'standalone',
      background_color: '#0d0f12',
      theme_color: '#0d0f12',
      orientation: 'any',
      icons: [
        { src: '/icon-192.png', sizes: '192x192', type: 'image/png' },
        { src: '/icon-512.png', sizes: '512x512', type: 'image/png' },
        { src: '/icon-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
      ],
    },
    generateSW: {
      // API responses are personalised and must never be served from cache.
      globPatterns: ['**/*.{js,css,svg,png,ico,woff2}'],
      navigateFallback: null,
      runtimeCaching: [
        {
          urlPattern: ({ url }) => url.pathname.startsWith('/api/'),
          handler: 'NetworkOnly',
        },
        {
          urlPattern: ({ request }) => request.mode === 'navigate',
          handler: 'NetworkFirst',
          options: {
            cacheName: 'pages',
            networkTimeoutSeconds: 5,
            expiration: { maxEntries: 20, maxAgeSeconds: 86_400 },
            cacheableResponse: { statuses: [200] },
          },
        },
      ],
    },
    client: { installPrompt: false },
    devOptions: { enabled: false },
  },

  typescript: { strict: true },
})

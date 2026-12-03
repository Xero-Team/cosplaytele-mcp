/**
 * Single entry point from the Nuxt server to the Python API.
 *
 * Python enforces auth with a cookie, so the proxy has to forward the incoming
 * request headers rather than build a fresh request.
 */
export default defineEventHandler((event) => {
  const config = useRuntimeConfig(event)
  return proxyRequest(event, `${config.apiBase}${event.path}`)
})

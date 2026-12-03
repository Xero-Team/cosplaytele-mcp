import type { ImageProvider, ProviderGetImage, ResolvedImageModifiers } from '@nuxt/image'

const PROXY_PATH = '/api/img'
const FORMAT_ALIASES: Record<string, string> = { jpg: 'jpeg', jpeg: 'jpeg', png: 'png', webp: 'webp' }

function variantParams(modifiers: Partial<ResolvedImageModifiers>): URLSearchParams {
  const params = new URLSearchParams()
  const width = Number(modifiers.width)
  if (Number.isFinite(width) && width > 0) params.set('w', String(Math.round(width)))
  const quality = Number(modifiers.quality)
  if (Number.isFinite(quality) && quality > 0 && quality <= 100) {
    params.set('q', String(Math.round(quality)))
  }
  const format = FORMAT_ALIASES[String(modifiers.format ?? '').toLowerCase()]
  if (format) params.set('f', format)
  return params
}

/**
 * Map an image request onto the Python image proxy.
 *
 * API payloads already carry ready-made proxy paths (with the `h` header
 * bundle), so those are extended in place; a raw URL is wrapped into a proxy
 * request. Both paths keep auth and the source allowlist in one place.
 */
export const getImage: ProviderGetImage = (src, { modifiers, baseURL = PROXY_PATH }) => {
  const variant = variantParams(modifiers)
  if (!src.startsWith(`${baseURL}?`)) {
    const params = new URLSearchParams({ u: src })
    for (const [key, value] of variant) params.set(key, value)
    return { url: `${baseURL}?${params.toString()}` }
  }
  const [path, query = ''] = src.split('?', 2)
  const params = new URLSearchParams(query)
  for (const [key, value] of variant) {
    if (!params.has(key)) params.set(key, value)
  }
  return { url: `${path}?${params.toString()}` }
}

/**
 * `@nuxt/image` calls the default export to obtain the provider, so this is a
 * setup function rather than the provider object itself.
 */
export default function setupProvider(): ImageProvider<Record<string, never>> {
  return { getImage }
}

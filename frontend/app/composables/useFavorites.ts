import type { ItemsResponse, ListingItem, StoredItem } from '~/types/api'

export interface FavoriteInput {
  source: string
  path: string
  title: string
  url: string
  thumbnail_url: string | null
  image_count: number | null
  has_video: boolean
}

export function useFavorites() {
  const api = useApi()
  const { data, refresh } = useAsyncData<ItemsResponse<StoredItem>>(
    'favorites',
    () => api.get<ItemsResponse<StoredItem>>('/api/favorites'),
    { default: () => ({ items: [] }) },
  )
  const items = computed(() => data.value?.items ?? [])
  const keys = computed(() => new Set(items.value.map((item) => `${item.source}|${item.path}`)))
  const isFavorite = (source: string, path: string) => keys.value.has(`${source}|${path}`)

  /** Toggle one gallery in the favourites list and refresh the shared cache. */
  async function toggle(item: FavoriteInput): Promise<boolean> {
    const saved = isFavorite(item.source, item.path)
    if (saved) {
      await api.delete('/api/favorites', { source: item.source, path: item.path })
    } else {
      await api.post('/api/favorites', item)
    }
    await refresh()
    return !saved
  }

  return { items, keys, isFavorite, toggle, refresh }
}

export function favoriteInputFromItem(item: ListingItem): FavoriteInput {
  return {
    source: item.source,
    path: item.path,
    title: item.title,
    url: item.url,
    thumbnail_url: item.thumbnail_url ?? null,
    image_count: item.image_count ?? null,
    has_video: item.has_video,
  }
}

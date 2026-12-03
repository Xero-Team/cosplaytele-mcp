import type { ListingItem, SourceFailure } from '~/types/api'

export interface ListingPayload {
  items: ListingItem[]
  has_next_page: boolean
  page: number
  errors?: SourceFailure[]
}

export interface ListingSource {
  /** Reactive cache key; changing it refetches page 1 and drops extra pages. */
  key: () => string
  page: (page: number) => Promise<ListingPayload>
}

/**
 * SSR-friendly listing loader with client-side "load more".
 *
 * Page 1 comes from `useAsyncData`, so the server renders the first screen and
 * hydrates without an extra request. Later pages are appended locally.
 */
export function useListing(source: ListingSource) {
  const extra = ref<ListingItem[]>([])
  const moreHasNext = ref(false)
  const nextPage = ref(2)
  const loadingMore = ref(false)

  const { data, pending, error, refresh } = useAsyncData<ListingPayload>(
    source.key,
    () => source.page(1),
    { watch: [source.key] },
  )

  watch(data, (payload) => {
    extra.value = []
    nextPage.value = 2
    moreHasNext.value = Boolean(payload?.has_next_page)
  })

  const items = computed<ListingItem[]>(() => [...(data.value?.items ?? []), ...extra.value])
  const errors = computed<SourceFailure[]>(() => data.value?.errors ?? [])
  const hasNext = computed(() =>
    extra.value.length > 0 ? moreHasNext.value : Boolean(data.value?.has_next_page),
  )

  async function loadMore(): Promise<void> {
    if (loadingMore.value || !hasNext.value) return
    loadingMore.value = true
    try {
      const page = await source.page(nextPage.value)
      const seen = new Set(items.value.map((item) => `${item.source}|${item.path}`))
      extra.value.push(
        ...page.items.filter((item) => !seen.has(`${item.source}|${item.path}`)),
      )
      moreHasNext.value = page.has_next_page
      nextPage.value += 1
    } finally {
      loadingMore.value = false
    }
  }

  return { items, errors, hasNext, pending, error, loadingMore, loadMore, refresh }
}

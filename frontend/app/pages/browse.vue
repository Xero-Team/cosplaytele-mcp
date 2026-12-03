<script setup lang="ts">
import type { ListingItem, ListingPage } from '~/types/api'

const route = useRoute()
const api = useApi()
const toast = useToast()
const excludeAi = useState('exclude-ai', () => true)
const { sources } = useSources()
const { keys: favoriteKeys, toggle: toggleFavorite } = useFavorites()

const source = computed(() => {
  const raw = typeof route.query.source === 'string' ? route.query.source : ''
  return raw || sources.value.find((item) => item.supports_popular)?.id || ''
})
const sort = computed(() => (route.query.sort === 'latest' ? 'latest' : 'popular'))
const category = computed(() =>
  typeof route.query.category === 'string' ? route.query.category : '',
)
const info = computed(() => sources.value.find((item) => item.id === source.value))
const unsupported = computed(() => {
  if (!info.value) return false
  return sort.value === 'latest' ? !info.value.supports_latest : !info.value.supports_popular
})

const { items, pending, error, hasNext, loadingMore, loadMore } = useListing({
  key: () => `browse:${source.value}|${sort.value}|${category.value}|${excludeAi.value}`,
  page: (page) =>
    source.value && !unsupported.value
      ? api.get<ListingPage>('/api/browse', {
          source: source.value,
          sort: sort.value,
          page,
          category: category.value || undefined,
          exclude_ai: excludeAi.value,
        })
      : Promise.resolve({ source: source.value, page, has_next_page: false, items: [] }),
})

function go(query: Record<string, string | undefined>): void {
  void navigateTo({
    path: '/browse',
    query: { source: source.value, sort: sort.value, category: category.value, ...query },
  })
}

function open(item: ListingItem): void {
  void navigateTo({ path: '/gallery', query: { source: item.source, path: item.path } })
}

async function favorite(item: ListingItem): Promise<void> {
  try {
    const saved = await toggleFavorite(favoriteInputFromItem(item))
    toast.push(saved ? '已收藏' : '已取消收藏')
  } catch (failure) {
    toast.push(failure instanceof Error ? failure.message : '操作失败')
  }
}
</script>

<template>
  <section>
    <div class="toolbar">
      <h1 class="toolbar-title">浏览</h1>
      <select
        :value="source"
        aria-label="来源"
        @change="go({ source: ($event.target as HTMLSelectElement).value, category: undefined })"
      >
        <option v-for="item in sources" :key="item.id" :value="item.id">{{ item.name }}</option>
      </select>
      <div class="segmented">
        <button type="button" :class="{ active: sort === 'popular' }" @click="go({ sort: 'popular' })">
          <Icon name="lucide:flame" />
          <span>热门</span>
        </button>
        <button type="button" :class="{ active: sort === 'latest' }" @click="go({ sort: 'latest' })">
          <Icon name="lucide:clock" />
          <span>最新</span>
        </button>
      </div>
      <select
        v-if="info?.categories.length"
        :value="category"
        aria-label="分类"
        @change="go({ category: ($event.target as HTMLSelectElement).value })"
      >
        <option value="">全部分类</option>
        <option v-for="slug in info.categories" :key="slug" :value="slug">{{ slug }}</option>
      </select>
      <label class="toggle">
        <input v-model="excludeAi" type="checkbox" >
        过滤 AI
      </label>
      <span v-if="pending" class="muted">加载中…</span>
      <span v-if="items.length" class="muted count">{{ items.length }} 项</span>
    </div>

    <p v-if="unsupported" class="empty muted">{{ info?.name }} 不支持这个列表方式。</p>
    <p v-if="error" class="error">{{ error.message }}</p>

    <ItemGrid
      :items="items"
      :favorite-keys="favoriteKeys"
      :loading="pending"
      @open="open"
      @favorite="favorite"
    />
    <p v-if="!pending && !items.length && !unsupported" class="empty muted">没有结果</p>
    <button v-if="hasNext" type="button" class="more" :disabled="loadingMore" @click="loadMore">
      <Icon name="lucide:chevron-down" />
      <span>{{ loadingMore ? '加载中…' : '加载更多' }}</span>
    </button>
  </section>
</template>

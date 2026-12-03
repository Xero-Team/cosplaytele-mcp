<script setup lang="ts">
import type { ListingItem, ListingPage } from '~/types/api'

const route = useRoute()
const api = useApi()
const toast = useToast()
const excludeAi = useState('exclude-ai', () => true)
const { keys: favoriteKeys, toggle: toggleFavorite } = useFavorites()

const source = computed(() => (typeof route.query.source === 'string' ? route.query.source : ''))
const tag = computed(() => (typeof route.query.tag === 'string' ? route.query.tag.trim() : ''))

const { items, pending, error, hasNext, loadingMore, loadMore } = useListing({
  key: () => `tag:${source.value}|${tag.value}|${excludeAi.value}`,
  page: (page) =>
    source.value && tag.value
      ? api.get<ListingPage>('/api/tag', {
          source: source.value,
          tag: tag.value,
          page,
          exclude_ai: excludeAi.value,
        })
      : Promise.resolve({ source: source.value, page, has_next_page: false, items: [] }),
})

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
      <h1 class="toolbar-title">#{{ tag || '标签' }}</h1>
      <span class="muted">{{ source }}</span>
      <label class="toggle">
        <input v-model="excludeAi" type="checkbox" >
        过滤 AI
      </label>
      <span v-if="pending" class="muted">加载中…</span>
      <span v-if="items.length" class="muted count">{{ items.length }} 项</span>
    </div>

    <p v-if="!tag || !source" class="empty muted">缺少标签或来源。</p>
    <p v-if="error" class="error">{{ error.message }}</p>

    <ItemGrid
      :items="items"
      :favorite-keys="favoriteKeys"
      :loading="pending"
      @open="open"
      @favorite="favorite"
    />
    <p v-if="!pending && !items.length && tag" class="empty muted">没有结果</p>
    <button v-if="hasNext" type="button" class="more" :disabled="loadingMore" @click="loadMore">
      {{ loadingMore ? '加载中…' : '加载更多' }}
    </button>
  </section>
</template>

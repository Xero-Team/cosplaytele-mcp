<script setup lang="ts">
import type { ListingItem, SearchPage } from '~/types/api'

const route = useRoute()
const api = useApi()
const toast = useToast()
const excludeAi = useState('exclude-ai', () => true)
const { items: favoriteItems, keys: favoriteKeys, toggle: toggleFavorite } = useFavorites()

const query = computed(() => (typeof route.query.q === 'string' ? route.query.q.trim() : ''))
const source = computed(() =>
  typeof route.query.source === 'string' ? route.query.source : 'all',
)

const { items, errors, pending, error, hasNext, loadingMore, loadMore } = useListing({
  key: () => `search:${query.value}|${source.value}|${excludeAi.value}`,
  page: (page) =>
    query.value
      ? api.get<SearchPage>('/api/search', {
          q: query.value,
          source: source.value,
          page,
          exclude_ai: excludeAi.value,
        })
      : Promise.resolve({
          query: '',
          page,
          has_next_page: false,
          items: [],
          successful_sources: [],
          errors: [],
        }),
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
      <h1 class="toolbar-title">{{ query ? `搜索「${query}」` : '搜索' }}</h1>
      <label class="toggle">
        <input v-model="excludeAi" type="checkbox" >
        过滤 AI
      </label>
      <span v-if="pending" class="muted">加载中…</span>
      <span
        v-if="errors.length"
        class="muted warn"
        :title="errors.map((item) => `${item.source}: ${item.message}`).join('\n')"
      >
        {{ errors.length }} 个源失败
      </span>
      <span v-if="items.length" class="muted count">{{ items.length }} 项</span>
    </div>

    <p v-if="!query" class="empty muted">在上方输入角色、作品、模特或标签开始搜索。</p>

    <template v-else>
      <p v-if="error" class="error">{{ error.message }}</p>
      <ItemGrid
        :items="items"
        :favorite-keys="favoriteKeys"
        :loading="pending"
        @open="open"
        @favorite="favorite"
      />
      <p v-if="!pending && !items.length" class="empty muted">没有结果</p>
      <button
        v-if="hasNext"
        type="button"
        class="more"
        :disabled="loadingMore"
        @click="loadMore"
      >
        <Icon name="lucide:chevron-down" />
        <span>{{ loadingMore ? '加载中…' : '加载更多' }}</span>
      </button>
    </template>

    <p class="muted small">已收藏 {{ favoriteItems.length }} 项</p>
  </section>
</template>

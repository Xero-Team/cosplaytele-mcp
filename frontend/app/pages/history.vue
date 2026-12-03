<script setup lang="ts">
import type { ItemsResponse, StoredItem } from '~/types/api'

const api = useApi()
const toast = useToast()

const { data, refresh } = await useAsyncData<ItemsResponse<StoredItem>>(
  'history',
  () => api.get<ItemsResponse<StoredItem>>('/api/history'),
  { default: () => ({ items: [] }) },
)

const items = computed(() => data.value?.items ?? [])

async function clear(): Promise<void> {
  try {
    await api.delete('/api/history')
    await refresh()
    toast.push('历史已清空')
  } catch (failure) {
    toast.push(failure instanceof Error ? failure.message : '操作失败')
  }
}
</script>

<template>
  <section>
    <div class="toolbar">
      <h1 class="toolbar-title">历史</h1>
      <span class="muted count">{{ items.length }} 项</span>
      <button type="button" class="ghost" :disabled="!items.length" @click="clear">
        <Icon name="lucide:trash-2" />
        <span>清空</span>
      </button>
    </div>

    <ul class="history">
      <li v-for="item in items" :key="itemKey(item.source, item.path)">
        <NuxtLink :to="{ path: '/gallery', query: { source: item.source, path: item.path } }">
          {{ item.title || item.path }}
        </NuxtLink>
        <span class="muted">{{ item.source }}</span>
        <span class="muted">{{ item.views ?? 1 }} 次</span>
        <span class="muted">{{ formatDate(item.viewed_at) }}</span>
      </li>
    </ul>

    <p v-if="!items.length" class="empty muted">还没有浏览记录。</p>
  </section>
</template>

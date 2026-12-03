<script setup lang="ts">
import type { StoredItem } from '~/types/api'

const toast = useToast()
const { items, refresh, toggle } = useFavorites()

async function open(item: StoredItem): Promise<void> {
  await navigateTo({ path: '/gallery', query: { source: item.source, path: item.path } })
}

async function remove(item: StoredItem): Promise<void> {
  try {
    await toggle({
      source: item.source,
      path: item.path,
      title: item.title,
      url: item.url,
      thumbnail_url: item.thumbnail_url,
      image_count: item.image_count,
      has_video: Boolean(item.has_video),
    })
    toast.push('已取消收藏')
  } catch (failure) {
    toast.push(failure instanceof Error ? failure.message : '操作失败')
  }
}
</script>

<template>
  <section>
    <div class="toolbar">
      <h1 class="toolbar-title">收藏</h1>
      <span class="muted count">{{ items.length }} 项</span>
      <button type="button" class="ghost" @click="refresh()">
        <Icon name="lucide:refresh-cw" />
        <span>刷新</span>
      </button>
    </div>

    <div class="grid">
      <article v-for="item in items" :key="itemKey(item.source, item.path)" class="card">
        <button type="button" class="card-media" @click="open(item)">
          <NuxtImg
            v-if="item.thumb"
            :src="item.thumb"
            :width="480"
            :height="640"
            format="webp"
            loading="lazy"
            :alt="item.title"
          />
          <span v-else class="card-fallback">无图</span>
          <span v-if="item.has_video" class="card-badges">
            <span class="badge video">视频</span>
          </span>
          <span class="card-overlay">
            <strong>{{ item.title || item.path }}</strong>
            <small v-if="item.image_count">{{ item.image_count }} 张</small>
          </span>
        </button>
        <button type="button" class="star saved" title="取消收藏" aria-label="取消收藏" @click="remove(item)">
          <Icon name="lucide:star" />
        </button>
        <footer class="card-meta">
          <span>{{ item.source }}</span>
        </footer>
      </article>
    </div>

    <p v-if="!items.length" class="empty muted">还没有收藏。</p>
  </section>
</template>

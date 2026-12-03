<script setup lang="ts">
import type { ListingItem } from '~/types/api'

defineProps<{
  item: ListingItem
  favorite: boolean
}>()

const emit = defineEmits<{ open: []; favorite: [] }>()
</script>

<template>
  <article class="card">
    <button type="button" class="card-media" @click="emit('open')">
      <NuxtImg
        v-if="item.thumb"
        :src="item.thumb"
        :width="560"
        :height="747"
        format="webp"
        loading="lazy"
        :alt="item.title"
      />
      <span v-else class="card-fallback">无图</span>
      <span class="card-badges">
        <span v-if="item.has_video" class="badge video">视频</span>
        <span v-if="item.is_ai" class="badge ai">AI</span>
      </span>
      <span class="card-overlay">
        <strong>{{ item.title }}</strong>
        <small v-if="item.image_count || item.published_at">
          <template v-if="item.image_count">{{ item.image_count }} 张</template>
          <template v-if="item.image_count && item.published_at"> · </template>
          <template v-if="item.published_at">{{ formatDate(item.published_at) }}</template>
        </small>
      </span>
    </button>
    <button
      type="button"
      class="star"
      :class="{ saved: favorite }"
      :title="favorite ? '取消收藏' : '收藏'"
      :aria-label="favorite ? '取消收藏' : '收藏'"
      @click="emit('favorite')"
    >
      <Icon name="lucide:star" />
    </button>
    <footer class="card-meta">
      <span>{{ item.source }}</span>
    </footer>
  </article>
</template>

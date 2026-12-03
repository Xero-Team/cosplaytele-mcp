<script setup lang="ts">
import type { ListingItem } from '~/types/api'

const props = withDefaults(
  defineProps<{
    items: ListingItem[]
    favoriteKeys: Set<string>
    loading?: boolean
    skeletons?: number
  }>(),
  { loading: false, skeletons: 12 },
)

const emit = defineEmits<{ open: [item: ListingItem]; favorite: [item: ListingItem] }>()

function isFavorite(item: ListingItem): boolean {
  return props.favoriteKeys.has(itemKey(item.source, item.path))
}
</script>

<template>
  <div v-if="loading && !items.length" class="grid" aria-busy="true">
    <div v-for="index in skeletons" :key="index" class="skeleton-card">
      <div class="skeleton-media" />
      <div class="skeleton-line" />
      <div class="skeleton-line short" />
    </div>
  </div>

  <div v-else class="grid">
    <ItemCard
      v-for="item in items"
      :key="itemKey(item.source, item.path)"
      :item="item"
      :favorite="isFavorite(item)"
      @open="emit('open', item)"
      @favorite="emit('favorite', item)"
    />
  </div>
</template>

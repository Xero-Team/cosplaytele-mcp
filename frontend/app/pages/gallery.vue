<script setup lang="ts">
import type { Gallery, ListingItem, ListingPage } from '~/types/api'

const route = useRoute()
const api = useApi()
const toast = useToast()
const excludeAi = useState('exclude-ai', () => true)
const { keys: favoriteKeys, toggle: toggleFavorite } = useFavorites()

const PAGE_SIZE = 24

const source = computed(() => String(route.query.source ?? ''))
const path = computed(() => String(route.query.path ?? ''))
const ready = computed(() => Boolean(source.value && path.value))

const { data: gallery, error, pending } = await useAsyncData<Gallery>(
  () => `gallery:${source.value}|${path.value}`,
  () =>
    api.get<Gallery>('/api/gallery', {
      source: source.value,
      path: path.value,
      limit: PAGE_SIZE,
    }),
  { watch: [source, path], immediate: true },
)

const lightbox = ref<{ open: (index?: number) => void } | null>(null)
const downloading = ref(false)

/**
 * 8se posts carry one MP4 per page and can reach hundreds of files, so the page
 * mounts a few players at a time instead of one per video.
 */
const VIDEO_PAGE_SIZE = 6
const visibleVideos = ref(VIDEO_PAGE_SIZE)
const shownVideos = computed(() => (gallery.value?.videos ?? []).slice(0, visibleVideos.value))
const hiddenVideoCount = computed(() =>
  Math.max((gallery.value?.videos.length ?? 0) - shownVideos.value.length, 0),
)

/**
 * The API returns one window of images per request. Later windows are pulled in
 * as the reader scrolls, so a 300-image set never renders at once but the
 * lightbox still walks the whole set.
 */
const extraImages = ref<Gallery['images']>([])
const imagesLoading = ref(false)
const moreImages = ref(false)
const nextOffset = ref(0)

watch(
  gallery,
  (value) => {
    extraImages.value = []
    nextOffset.value = value ? value.image_offset + value.images.length : 0
    moreImages.value = Boolean(value?.has_more_images)
    visibleVideos.value = VIDEO_PAGE_SIZE
  },
  { immediate: true },
)

const loadedImages = computed<Gallery['images']>(() => [
  ...(gallery.value?.images ?? []),
  ...extraImages.value,
])

const images = computed(() =>
  loadedImages.value.map((image, index) => ({
    src: `${image.proxy}&w=1600&f=webp`,
    thumb: `${image.proxy}&w=240&f=webp`,
    alt: `${gallery.value?.title ?? ''} #${index + 1}`,
  })),
)

async function loadMoreImages(): Promise<void> {
  if (imagesLoading.value || !moreImages.value) return
  imagesLoading.value = true
  try {
    const page = await api.get<Gallery>('/api/gallery', {
      source: source.value,
      path: path.value,
      offset: nextOffset.value,
      limit: PAGE_SIZE,
    })
    const seen = new Set(loadedImages.value.map((image) => image.url))
    const fresh = page.images.filter((image) => !seen.has(image.url))
    if (!fresh.length) {
      moreImages.value = false
      return
    }
    extraImages.value.push(...fresh)
    nextOffset.value = page.image_offset + page.images.length
    moreImages.value = page.has_more_images
  } catch (failure) {
    toast.push(failure instanceof Error ? failure.message : '加载图片失败')
  } finally {
    imagesLoading.value = false
  }
  // The sentinel does not re-intersect while it stays inside the trigger
  // margin, so fill any remaining gap once the new tiles have rendered.
  await nextTick()
  if (moreImages.value) {
    const rect = sentinel.value?.getBoundingClientRect()
    if (rect && rect.top < window.innerHeight + 800) void loadMoreImages()
  }
}

const sentinel = ref<HTMLElement | null>(null)
let observer: IntersectionObserver | null = null

function onLightboxSlide(index: number): void {
  // Keep the lightbox walking the whole set: pull the next window before the
  // reader reaches the last loaded slide.
  if (moreImages.value && index >= loadedImages.value.length - 6) void loadMoreImages()
}

function watchSentinel(): void {
  observer?.disconnect()
  observer = null
  if (!sentinel.value) return
  observer = new IntersectionObserver(
    (entries) => {
      if (entries.some((entry) => entry.isIntersecting)) void loadMoreImages()
    },
    { rootMargin: '800px 0px' },
  )
  observer.observe(sentinel.value)
}

watch(sentinel, watchSentinel, { flush: 'post' })
onBeforeUnmount(() => observer?.disconnect())

const favorited = computed(
  () =>
    Boolean(gallery.value) &&
    favoriteKeys.value.has(itemKey(gallery.value!.source, gallery.value!.path)),
)

const {
  items: relatedItems,
  hasNext: relatedHasNext,
  loadingMore: relatedLoading,
  loadMore: loadMoreRelated,
} = useListing({
  key: () => `related:${source.value}|${path.value}|${excludeAi.value}`,
  page: (page) =>
    ready.value
      ? api.get<ListingPage>('/api/related', {
          source: source.value,
          path: path.value,
          page,
          exclude_ai: excludeAi.value,
        })
      : Promise.resolve({ source: source.value, page, has_next_page: false, items: [] }),
})

watch(
  gallery,
  (value) => {
    if (!value) return
    void api
      .post('/api/history', {
        source: value.source,
        path: value.path,
        title: value.title,
        url: value.url,
        thumbnail_url: value.thumbnail_url,
        image_count: value.image_count,
      })
      .catch(() => undefined)
  },
  { immediate: true },
)

async function favorite(): Promise<void> {
  const value = gallery.value
  if (!value) return
  try {
    const saved = await toggleFavorite({
      source: value.source,
      path: value.path,
      title: value.title,
      url: value.url,
      thumbnail_url: value.thumbnail_url,
      image_count: value.image_count,
      has_video: value.has_video,
    })
    toast.push(saved ? '已收藏' : '已取消收藏')
  } catch (failure) {
    toast.push(failure instanceof Error ? failure.message : '操作失败')
  }
}

async function download(kind: 'gallery' | 'video', index = 0): Promise<void> {
  const value = gallery.value
  if (!value || downloading.value) return
  downloading.value = true
  try {
    await api.post('/api/downloads', {
      kind,
      source: value.source,
      path: value.path,
      title: value.title,
      index,
    })
    toast.push('已加入下载队列')
  } catch (failure) {
    toast.push(failure instanceof Error ? failure.message : '下载失败')
  } finally {
    downloading.value = false
  }
}

function open(item: ListingItem): void {
  void navigateTo({ path: '/gallery', query: { source: item.source, path: item.path } })
}

const exportUrl = computed(
  () =>
    `/api/export?${new URLSearchParams({ source: source.value, path: path.value }).toString()}`,
)
</script>

<template>
  <section>
    <p v-if="!ready" class="empty muted">缺少来源或图集路径。</p>
    <p v-else-if="pending" class="empty muted">加载中…</p>
    <p v-else-if="error" class="error">{{ error.message }}</p>

    <template v-else-if="gallery">
      <div class="toolbar page-head">
        <div class="page-head-main">
          <h1 class="toolbar-title">{{ gallery.title }}</h1>
          <span class="muted">{{ gallery.source }}</span>
          <span v-if="gallery.image_count" class="muted">{{ gallery.image_count }} 张</span>
          <span v-if="gallery.published_at" class="muted">{{ formatDate(gallery.published_at) }}</span>
        </div>
        <div class="actions">
          <button type="button" class="save" :class="{ saved: favorited }" @click="favorite">
            <Icon name="lucide:star" />
            <span>{{ favorited ? '已收藏' : '收藏' }}</span>
          </button>
          <button type="button" class="ghost" :disabled="downloading" @click="download('gallery')">
            <Icon name="lucide:images" />
            <span>下载图集</span>
          </button>
          <button
            v-if="gallery.videos.length"
            type="button"
            class="ghost"
            :disabled="downloading"
            @click="download('video')"
          >
            <Icon name="lucide:film" />
            <span>下载视频</span>
          </button>
          <a class="ghost" :href="exportUrl">
            <Icon name="lucide:file-text" />
            <span>导出 Markdown</span>
          </a>
          <a class="ghost" :href="gallery.url" target="_blank" rel="noreferrer noopener">
            <Icon name="lucide:external-link" />
            <span>原站</span>
          </a>
        </div>
      </div>

      <p v-if="gallery.tags.length" class="tags">
        <NuxtLink
          v-for="tag in gallery.tags"
          :key="tag"
          :to="{ path: '/tag', query: { source: gallery.source, tag } }"
        >
          #{{ tag }}
        </NuxtLink>
      </p>

      <div v-if="gallery.videos.length" class="videos">
        <VideoPlayer
          v-for="video in shownVideos"
          :key="video.url"
          :video="video"
          :title="gallery.title"
        />
        <button
          v-if="hiddenVideoCount"
          type="button"
          class="more"
          @click="visibleVideos += VIDEO_PAGE_SIZE"
        >
          <Icon name="lucide:chevron-down" />
          <span>再显示 {{ Math.min(hiddenVideoCount, VIDEO_PAGE_SIZE) }} 个视频（还有 {{ hiddenVideoCount }} 个）</span>
        </button>
      </div>

      <div class="grid images">
        <button
          v-for="(image, index) in loadedImages"
          :key="image.url"
          type="button"
          class="image-tile"
          :aria-label="`第 ${index + 1} 张`"
          @click="lightbox?.open(index)"
        >
          <NuxtImg
            :src="image.proxy"
            :width="560"
            :height="747"
            format="webp"
            loading="lazy"
            :alt="`${gallery.title} #${index + 1}`"
          />
          <span class="tile-index">{{ index + 1 }}</span>
        </button>
      </div>

      <p v-if="!loadedImages.length" class="empty muted">这个图集没有图片。</p>

      <div v-if="moreImages" ref="sentinel" class="load-more">
        <button type="button" class="more" :disabled="imagesLoading" @click="loadMoreImages">
          <Icon name="lucide:chevron-down" />
          <span>{{ imagesLoading ? '加载中…' : `加载更多（已显示 ${loadedImages.length} 张）` }}</span>
        </button>
      </div>
      <p v-else-if="loadedImages.length" class="muted small center-note">
        共 {{ gallery.image_count ?? loadedImages.length }} 张，已全部显示。
      </p>

      <GalleryLightbox ref="lightbox" :images="images" @change="onLightboxSlide" />

      <template v-if="relatedItems.length">
        <h2 class="section-title">相关图集</h2>
        <ItemGrid
          :items="relatedItems"
          :favorite-keys="favoriteKeys"
          @open="open"
          @favorite="favorite"
        />
        <button
          v-if="relatedHasNext"
          type="button"
          class="more"
          :disabled="relatedLoading"
          @click="loadMoreRelated"
        >
          <Icon name="lucide:chevron-down" />
          <span>{{ relatedLoading ? '加载中…' : '加载更多' }}</span>
        </button>
      </template>
    </template>
  </section>
</template>

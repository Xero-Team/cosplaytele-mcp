<script setup lang="ts">
import type { AfterSlideDetail, LightGallery } from 'lightgallery'
import lightGallery from 'lightgallery'
import lgAutoplay from 'lightgallery/plugins/autoplay'
import lgFullscreen from 'lightgallery/plugins/fullscreen'
import lgThumbnail from 'lightgallery/plugins/thumbnail'
import lgZoom from 'lightgallery/plugins/zoom'

export interface LightboxImage {
  src: string
  thumb: string
  alt: string
}

const props = defineProps<{ images: LightboxImage[] }>()
const emit = defineEmits<{ change: [index: number] }>()

const host = ref<HTMLElement | null>(null)
let gallery: LightGallery | null = null
let rendered = 0

function onSlide(event: Event): void {
  emit('change', (event as CustomEvent<AfterSlideDetail>).detail.index)
}

function destroy(): void {
  if (!gallery) return
  host.value?.removeEventListener('lgAfterSlide', onSlide)
  gallery.destroy()
  gallery = null
  rendered = 0
}

function toSlide(image: LightboxImage) {
  return {
    src: image.src,
    thumb: image.thumb,
    subHtml: image.alt,
    downloadUrl: image.src,
  }
}

function create(): LightGallery | null {
  if (!host.value) return null
  if (gallery) return gallery
  rendered = props.images.length
  gallery = lightGallery(host.value, {
    dynamic: true,
    dynamicEl: props.images.map(toSlide),
    plugins: [lgZoom, lgThumbnail, lgFullscreen, lgAutoplay],
    speed: 300,
    counter: true,
    download: true,
    zoom: true,
    thumbnail: true,
    fullScreen: true,
    autoplay: true,
    slideShowInterval: 4500,
  })
  host.value.addEventListener('lgAfterSlide', onSlide)
  return gallery
}

function open(index = 0): void {
  create()?.openGallery(index)
}

// The set only ever grows while it is open (later image windows are appended
// as the reader scrolls), so update the live gallery in place instead of
// rebuilding it.
watch(
  () => props.images,
  (images) => {
    if (!gallery) return
    if (images.length < rendered) {
      destroy()
      return
    }
    gallery.updateSlides(images.map(toSlide), Math.min(gallery.index, images.length - 1))
    rendered = images.length
  },
)

onBeforeUnmount(destroy)

defineExpose({ open })
</script>

<template>
  <div ref="host" class="lightbox-host" />
</template>

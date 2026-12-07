<script setup lang="ts">
import Hls from 'hls.js'
import type { GalleryVideo } from '~/types/api'

const props = defineProps<{ video: GalleryVideo; title: string }>()

const MIME_HLS = 'application/vnd.apple.mpegurl'

const element = ref<HTMLVideoElement | null>(null)
const failure = ref('')
let hls: Hls | null = null

function detach(): void {
  hls?.destroy()
  hls = null
  failure.value = ''
  const video = element.value
  if (!video) return
  video.removeAttribute('src')
  video.load()
}

/**
 * Progressive files play straight from the proxy; HLS goes through hls.js
 * unless the browser has a native implementation (Safari), and the playlist
 * endpoint already rewrites every segment to the same origin.
 */
function attach(): void {
  const video = element.value
  if (!video) return
  detach()
  if (props.video.kind === 'mp4' || video.canPlayType(MIME_HLS)) {
    video.src = props.video.proxy
    return
  }
  if (!Hls.isSupported()) {
    failure.value = '当前浏览器不支持播放这个视频流'
    return
  }
  hls = new Hls({ enableWorker: true })
  hls.on(Hls.Events.ERROR, (_event, data) => {
    if (data.fatal) failure.value = '视频加载失败，请稍后重试'
  })
  hls.loadSource(props.video.proxy)
  hls.attachMedia(video)
}

onMounted(attach)
onBeforeUnmount(detach)
watch(() => props.video.proxy, attach)
</script>

<template>
  <figure class="player">
    <video
      ref="element"
      class="player-video"
      controls
      playsinline
      preload="metadata"
      :poster="video.poster ?? undefined"
      :aria-label="title"
    />
    <figcaption v-if="failure" class="player-note">
      <Icon name="lucide:triangle-alert" />
      <span>{{ failure }}</span>
    </figcaption>
  </figure>
</template>

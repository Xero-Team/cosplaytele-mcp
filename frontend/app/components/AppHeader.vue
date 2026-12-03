<script setup lang="ts">
const route = useRoute()
const api = useApi()
const auth = useAuth()
const { sources } = useSources()
const toast = useToast()

const search = ref('')
const source = ref('all')
const header = ref<HTMLElement | null>(null)

// The header wraps to different heights (mobile stacks, narrow desktop wraps
// the nav), so sticky toolbars read its real height from a CSS variable.
let observer: ResizeObserver | undefined

onMounted(() => {
  const node = header.value
  if (!node) return
  const sync = (): void => {
    document.documentElement.style.setProperty('--header-h', `${node.offsetHeight}px`)
  }
  sync()
  observer = new ResizeObserver(sync)
  observer.observe(node)
})

onBeforeUnmount(() => {
  observer?.disconnect()
})

watch(
  () => route.query,
  (query) => {
    search.value = typeof query.q === 'string' ? query.q : ''
    source.value = typeof query.source === 'string' ? query.source : 'all'
  },
  { immediate: true },
)

function submit(): void {
  const query = search.value.trim()
  if (!query) return
  void navigateTo({ path: '/search', query: { q: query, source: source.value } })
}

async function random(): Promise<void> {
  try {
    const data = await api.get<{ source: string; item: { path: string } }>('/api/random')
    await navigateTo({ path: '/gallery', query: { source: data.source, path: data.item.path } })
  } catch (error) {
    toast.push(error instanceof Error ? error.message : '随机失败')
  }
}

async function logout(): Promise<void> {
  await auth.logout()
  await navigateTo('/login')
}
</script>

<template>
  <header ref="header" class="topbar">
    <NuxtLink to="/search" class="brand">COSPLAY<span>TELE</span></NuxtLink>

    <form class="searchbar" @submit.prevent="submit">
      <input
        v-model="search"
        type="search"
        placeholder="角色 / 作品 / 模特 / 标签"
        autocomplete="off"
        aria-label="搜索"
      >
      <select v-model="source" aria-label="来源">
        <option value="all">全部源</option>
        <option v-for="item in sources" :key="item.id" :value="item.id">{{ item.name }}</option>
      </select>
      <button type="submit">
        <Icon name="lucide:search" />
        <span>搜索</span>
      </button>
    </form>

    <nav class="navlinks">
      <NuxtLink to="/browse"><Icon name="lucide:compass" /><span>浏览</span></NuxtLink>
      <NuxtLink to="/favorites"><Icon name="lucide:heart" /><span>收藏</span></NuxtLink>
      <NuxtLink to="/history"><Icon name="lucide:history" /><span>历史</span></NuxtLink>
      <NuxtLink to="/downloads"><Icon name="lucide:download" /><span>下载</span></NuxtLink>
      <button type="button" class="ghost" @click="random">
        <Icon name="lucide:shuffle" />
        <span>随机</span>
      </button>
      <button type="button" class="ghost" @click="logout">
        <Icon name="lucide:log-out" />
        <span>退出</span>
      </button>
    </nav>
  </header>
</template>

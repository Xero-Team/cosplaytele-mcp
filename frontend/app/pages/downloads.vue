<script setup lang="ts">
const toast = useToast()
const { items, active, refresh, remove, startPolling } = useJobs()

onMounted(() => {
  if (active.value) startPolling()
})

async function drop(id: number): Promise<void> {
  const job = items.value.find((item) => item.id === id)
  if (!job) return
  try {
    await remove(job)
    toast.push('已删除')
  } catch (failure) {
    toast.push(failure instanceof Error ? failure.message : '删除失败')
  }
}

watch(active, (value) => {
  if (value) startPolling()
})
</script>

<template>
  <section>
    <div class="toolbar">
      <h1 class="toolbar-title">下载</h1>
      <span class="muted count">{{ items.length }} 个任务</span>
      <button type="button" class="ghost" @click="refresh()">
        <Icon name="lucide:refresh-cw" />
        <span>刷新</span>
      </button>
    </div>

    <JobTable :jobs="items" @remove="drop($event.id)" />
  </section>
</template>

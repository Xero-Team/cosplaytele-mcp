import type { ItemsResponse, Job, JobPayload } from '~/types/api'

const POLL_MS = 3000

export function useJobs() {
  const api = useApi()
  const { data, refresh } = useAsyncData<ItemsResponse<Job>>(
    'jobs',
    () => api.get<ItemsResponse<Job>>('/api/jobs'),
    { default: () => ({ items: [] }) },
  )
  const items = computed(() => data.value?.items ?? [])
  const active = computed(
    () => items.value.filter((job) => job.status === 'queued' || job.status === 'running').length,
  )

  let timer: ReturnType<typeof setInterval> | null = null

  function stopPolling(): void {
    if (timer !== null) {
      clearInterval(timer)
      timer = null
    }
  }

  function startPolling(): void {
    stopPolling()
    timer = setInterval(() => {
      void refresh()
    }, POLL_MS)
  }

  async function remove(job: Job): Promise<void> {
    await api.delete(`/api/jobs/${job.id}`)
    await refresh()
  }

  async function start(payload: JobPayload): Promise<Job> {
    const job = await api.post<Job>('/api/downloads', payload)
    await refresh()
    startPolling()
    return job
  }

  onBeforeUnmount(stopPolling)

  return { items, active, refresh, remove, start, startPolling, stopPolling }
}

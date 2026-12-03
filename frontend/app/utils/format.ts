import type { Job } from '~/types/api'

export const STATUS_TEXT: Record<Job['status'], string> = {
  queued: '排队',
  running: '进行中',
  done: '完成',
  error: '失败',
  cancelled: '已取消',
}

export function statusText(status: Job['status']): string {
  return STATUS_TEXT[status] ?? status
}

export function jobPercent(job: Job): number {
  if (!job.total) return job.status === 'done' ? 100 : 8
  return Math.min(100, Math.round((job.done / job.total) * 100))
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value.slice(0, 10)
  return date.toISOString().slice(0, 10)
}

export function itemKey(source: string, path: string): string {
  return `${source}|${path}`
}

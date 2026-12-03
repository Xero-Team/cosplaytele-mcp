<script setup lang="ts">
import type { Job } from '~/types/api'

defineProps<{ jobs: Job[] }>()
const emit = defineEmits<{ remove: [job: Job] }>()
</script>

<template>
  <table class="jobs">
    <thead>
      <tr>
        <th>#</th>
        <th>类型</th>
        <th>标题</th>
        <th>进度</th>
        <th>状态</th>
        <th />
      </tr>
    </thead>
    <tbody>
      <tr v-for="job in jobs" :key="job.id">
        <td>{{ job.id }}</td>
        <td>{{ job.kind === 'video' ? '视频' : '图集' }}</td>
        <td class="ellipsis">{{ job.title || job.path }}</td>
        <td class="progress">
          <div class="bar"><i :style="{ width: `${jobPercent(job)}%` }" /></div>
          <small>{{ job.done }}/{{ job.total || '?' }}</small>
        </td>
        <td>
          <span class="state" :class="job.status">{{ statusText(job.status) }}</span>
          <small v-if="job.error" class="error">{{ job.error }}</small>
          <small v-else-if="job.file_path" class="ellipsis">{{ job.file_path }}</small>
        </td>
        <td><button type="button" class="ghost" @click="emit('remove', job)">删除</button></td>
      </tr>
      <tr v-if="!jobs.length">
        <td colspan="6" class="muted">还没有下载任务</td>
      </tr>
    </tbody>
  </table>
</template>

<script setup lang="ts">
import type { NuxtError } from '#app'

defineProps<{ error: NuxtError }>()
</script>

<template>
  <div class="app-shell">
    <main class="page center">
      <h1>{{ error.statusCode || '出错了' }}</h1>
      <p class="muted">{{ error.message }}</p>
      <button type="button" @click="clearError({ redirect: '/search' })">返回首页</button>
    </main>
  </div>
</template>

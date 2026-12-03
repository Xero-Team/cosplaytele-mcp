<script setup lang="ts">
const route = useRoute()
const bare = computed(() => route.path === '/login')
</script>

<template>
  <div class="app-shell" :class="{ bare }">
    <AppHeader v-if="!bare" />
    <main class="page">
      <NuxtPage />
    </main>
    <ToastHost />
  </div>
</template>

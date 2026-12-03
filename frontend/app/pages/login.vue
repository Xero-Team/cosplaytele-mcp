<script setup lang="ts">
const route = useRoute()
const auth = useAuth()

const token = ref('')
const pending = ref(false)
const error = ref('')

async function submit(): Promise<void> {
  const value = token.value.trim()
  if (!value || pending.value) return
  pending.value = true
  error.value = ''
  try {
    await auth.login(value)
    const redirect = String(route.query.redirect ?? '/search')
    await navigateTo(redirect.startsWith('/') ? redirect : '/search')
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : '登录失败'
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <section class="login">
    <h1>需要 API Key</h1>
    <p class="muted">这个界面不开放匿名访问。</p>
    <form @submit.prevent="submit">
      <input
        v-model="token"
        type="password"
        placeholder="API key"
        autocomplete="current-password"
        autofocus
      >
      <button type="submit" :disabled="pending">{{ pending ? '验证中…' : '进入' }}</button>
    </form>
    <p v-if="error" class="error">{{ error }}</p>
    <p class="muted small">
      Key 来自 <code>COSPLAYTELE_API_KEY</code>，可以写在服务端的 <code>.env</code> 里。
    </p>
  </section>
</template>

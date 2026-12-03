export default defineNuxtRouteMiddleware(async (to) => {
  if (to.path === '/login') return

  const auth = useAuth()
  if (!(await auth.refresh())) {
    return navigateTo({ path: '/login', query: { redirect: to.fullPath } })
  }

  try {
    await useSources().load()
  } catch {
    // A transient API failure should not bounce the user; pages surface errors.
  }
})

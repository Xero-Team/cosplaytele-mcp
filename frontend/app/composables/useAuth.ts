interface AuthState {
  authenticated: boolean
  checked: boolean
}

export function useAuth() {
  const api = useApi()
  const state = useState<AuthState>('auth', () => ({ authenticated: false, checked: false }))

  async function refresh(): Promise<boolean> {
    try {
      await api.get('/api/session')
      state.value = { authenticated: true, checked: true }
      return true
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        state.value = { authenticated: false, checked: true }
        return false
      }
      throw error
    }
  }

  async function login(token: string): Promise<void> {
    await api.post('/api/session', { token })
    state.value = { authenticated: true, checked: true }
  }

  async function logout(): Promise<void> {
    try {
      await api.delete('/api/session')
    } finally {
      state.value = { authenticated: false, checked: true }
    }
  }

  return { state, refresh, login, logout }
}

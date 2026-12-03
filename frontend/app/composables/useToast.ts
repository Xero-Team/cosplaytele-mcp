export interface Toast {
  id: number
  message: string
}

const TTL_MS = 2400

export function useToast() {
  const toasts = useState<Toast[]>('toasts', () => [])

  function push(message: string): void {
    const id = Date.now() + Math.random()
    toasts.value = [...toasts.value, { id, message }]
    setTimeout(() => {
      toasts.value = toasts.value.filter((toast) => toast.id !== id)
    }, TTL_MS)
  }

  return { toasts, push }
}

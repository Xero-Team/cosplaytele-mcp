export class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'DELETE'
  body?: unknown
  query?: Record<string, string | number | boolean | null | undefined>
}

function errorMessage(error: unknown, status: number): string {
  const data = (error as { data?: { error?: unknown } } | null)?.data
  if (data && typeof data.error === 'string' && data.error) return data.error
  if (status === 401) return '会话已失效，请重新登录'
  return `请求失败（${status || '网络错误'}）`
}

/**
 * Thin wrapper over `$fetch` for the Python API.
 *
 * On the server it uses `useRequestFetch`, which forwards the incoming cookie
 * so SSR renders the same authenticated data the browser would load.
 */
export function useApi() {
  const request = useRequestFetch()

  async function call<T>(path: string, options: RequestOptions = {}): Promise<T> {
    try {
      return await request<T>(path, {
        method: options.method ?? 'GET',
        query: options.query,
        body: options.body,
        credentials: 'same-origin',
      } as never)
    } catch (error) {
      const status =
        (error as { response?: { status?: number } })?.response?.status ??
        (error as { statusCode?: number })?.statusCode ??
        0
      throw new ApiError(errorMessage(error, status), status)
    }
  }

  return {
    get: <T>(path: string, query?: RequestOptions['query']) => call<T>(path, { query }),
    post: <T>(path: string, body?: unknown) => call<T>(path, { method: 'POST', body }),
    delete: <T>(path: string, body?: unknown) => call<T>(path, { method: 'DELETE', body }),
  }
}

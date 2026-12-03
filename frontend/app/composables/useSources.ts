import type { ItemsResponse, SourceInfo } from '~/types/api'

export function useSources() {
  const api = useApi()
  const sources = useState<SourceInfo[]>('source-catalog', () => [])
  const loaded = useState('source-catalog-loaded', () => false)

  async function load(force = false): Promise<SourceInfo[]> {
    if (loaded.value && !force) return sources.value
    sources.value = (await api.get<ItemsResponse<SourceInfo>>('/api/sources')).items
    loaded.value = true
    return sources.value
  }

  const byId = computed(() => new Map(sources.value.map((source) => [source.id, source])))

  return { sources, byId, load }
}

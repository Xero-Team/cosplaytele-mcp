export interface SourceInfo {
  id: string
  name: string
  base_url: string
  supports_popular: boolean
  supports_latest: boolean
  supports_search: boolean
  popular_kind: 'ranking' | 'archive' | 'featured'
  ranking_kinds: string[]
  categories: string[]
}

export interface ListingItem {
  kind: 'gallery' | 'directory'
  source: string
  title: string
  path: string
  url: string
  thumbnail_url: string | null
  thumb: string | null
  is_ai: boolean
  tags: string[]
  published_at: string | null
  image_count: number | null
  has_video: boolean
}

export interface SourceFailure {
  source: string
  code: string
  retryable: boolean
  message: string
}

export interface ListingPage {
  source: string
  page: number
  has_next_page: boolean
  items: ListingItem[]
  successful_sources?: string[]
  errors?: SourceFailure[]
}

export interface SearchPage {
  query: string
  page: number
  has_next_page: boolean
  items: ListingItem[]
  successful_sources: string[]
  errors: SourceFailure[]
}

export interface GalleryImage {
  url: string
  proxy: string
  headers: Record<string, string>
}

export interface GalleryVideo {
  url: string
  kind: 'embed' | 'hls' | 'mp4'
  poster: string | null
  proxy: string
  headers: Record<string, string>
}

export interface Gallery {
  source: string
  title: string
  path: string
  url: string
  thumbnail_url: string | null
  tags: string[]
  published_at: string | null
  is_ai: boolean
  has_video: boolean
  download_urls: string[]
  image_count: number | null
  image_offset: number
  has_more_images: boolean
  image_urls: string[]
  images: GalleryImage[]
  videos: GalleryVideo[]
}

export interface StoredItem {
  source: string
  path: string
  title: string
  url: string
  thumbnail_url: string | null
  thumb?: string | null
  image_count: number | null
  has_video: number | boolean
  image_index?: number
  views?: number
  created_at?: string
  viewed_at?: string
}

export interface Job {
  id: number
  kind: 'gallery' | 'video'
  source: string
  path: string
  title: string
  status: 'queued' | 'running' | 'done' | 'error' | 'cancelled'
  total: number
  done: number
  file_path: string | null
  error: string | null
  created_at: string
  updated_at: string
}

export interface ItemsResponse<T> {
  items: T[]
}

export interface JobPayload {
  kind: 'gallery' | 'video'
  source: string
  path: string
  title: string
  index?: number
}

/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** URL-restricted public Mapbox token (HANDOFF §3.1). Never a secret token. */
  readonly VITE_MAPBOX_TOKEN?: string
  readonly VITE_API_BASE_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

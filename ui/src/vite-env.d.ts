/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_AIOS_BASE_URL?: string;
  readonly VITE_AIOS_TOKEN?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

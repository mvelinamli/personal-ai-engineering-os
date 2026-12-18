// Klasör seçimi (ADR-003 Ek 2026-12-18): Tauri içinde macOS'un yerel penceresi (`tauri-plugin-dialog`),
// tarayıcıda uygulamanın kendi FolderPicker modali yedek olarak açılır. Çağıranlar için sonuç aynıdır:
// `onSelect(PickedFolder)` (mutlak yol); iptal → hiçbir şey olmaz.
import { open } from "@tauri-apps/plugin-dialog";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { isTauri } from "../desktop/bridge";
import { useApi } from "../hooks";
import { FolderPicker, type PickedFolder } from "./FolderPicker";
import { baseName, isAbsolutePath } from "./pathUtils";

export function useFolderPicker(onSelect: (folder: PickedFolder) => void): {
  browse: (initialPath?: string) => void;
  modal: ReactNode;
} {
  const api = useApi();
  const [fallback, setFallback] = useState<{
    initialPath: string | undefined;
  } | null>(null);
  const pending = useRef(false); // yerel pencere açıkken yeni browse yok sayılır
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const browse = useCallback(
    (initialPath?: string) => {
      if (!isTauri()) {
        setFallback({ initialPath });
        return;
      }
      if (pending.current) return;
      pending.current = true;
      void (async () => {
        try {
          let chosen: string | string[] | null;
          try {
            chosen = await open({
              directory: true,
              multiple: false,
              ...(initialPath && isAbsolutePath(initialPath)
                ? { defaultPath: initialPath }
                : {}),
            });
          } catch {
            if (mounted.current) setFallback({ initialPath }); // yerel pencere açılamadıysa modal yedeği
            return;
          }
          const path = Array.isArray(chosen) ? chosen[0] : chosen;
          if (!path) return; // iptal
          // Git/kayıt bilgisi: mevcut daemon ucu (`GET /api/fs/dirs`); ev dizini dışı vb. hatada bilinmiyor → null.
          let isGitRepo: boolean | null = null;
          let isRegistered: boolean | null = null;
          try {
            const l = await api.listDirs({ path });
            isGitRepo = l.is_git_repo;
            isRegistered = l.is_registered;
          } catch {
            /* bilgi eksik; proje ekleme API'si asıl doğrulamayı yapar */
          }
          if (!mounted.current) return;
          onSelect({ path, name: baseName(path), isGitRepo, isRegistered });
        } finally {
          pending.current = false;
        }
      })();
    },
    [api, onSelect],
  );

  const modal = fallback ? (
    <FolderPicker
      initialPath={fallback.initialPath}
      onCancel={() => setFallback(null)}
      onSelect={(f) => {
        setFallback(null);
        onSelect(f);
      }}
    />
  ) : null;

  return { browse, modal };
}

// Klasör seçimi (ADR-003 Ek 2026-12-18): Tauri içinde macOS'un yerel penceresi (`tauri-plugin-dialog`),
// tarayıcıda uygulamanın kendi FolderPicker modali yedek olarak açılır. Çağıranlar için sonuç aynıdır:
// `onSelect(PickedFolder)` (mutlak yol); iptal → hiçbir şey olmaz.
import { open } from "@tauri-apps/plugin-dialog";
import { useCallback, useState, type ReactNode } from "react";
import { isTauri } from "../desktop/bridge";
import { useApi } from "../hooks";
import { FolderPicker, type PickedFolder } from "./FolderPicker";

const baseName = (p: string) => p.replace(/\/+$/, "").split("/").pop() ?? p;

export function useFolderPicker(onSelect: (folder: PickedFolder) => void): {
  browse: (initialPath?: string) => void;
  modal: ReactNode;
} {
  const api = useApi();
  const [fallback, setFallback] = useState<{ initialPath: string | undefined } | null>(null);

  const browse = useCallback(
    (initialPath?: string) => {
      if (!isTauri()) {
        setFallback({ initialPath });
        return;
      }
      void (async () => {
        let chosen: string | string[] | null;
        try {
          chosen = await open({
            directory: true,
            multiple: false,
            ...(initialPath?.startsWith("/") ? { defaultPath: initialPath } : {}),
          });
        } catch {
          setFallback({ initialPath }); // yerel pencere açılamadıysa modal yedeği
          return;
        }
        const path = Array.isArray(chosen) ? chosen[0] : chosen;
        if (!path) return; // iptal
        // Git/kayıt bilgisi: mevcut daemon ucu (`GET /api/fs/dirs`); ev dizini dışı vb. hatada bilinmiyor → false.
        let isGitRepo = false;
        let isRegistered = false;
        try {
          const l = await api.listDirs({ path });
          isGitRepo = l.is_git_repo;
          isRegistered = l.is_registered;
        } catch {
          /* bilgi eksik; proje ekleme API'si asıl doğrulamayı yapar */
        }
        onSelect({ path, name: baseName(path), isGitRepo, isRegistered });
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

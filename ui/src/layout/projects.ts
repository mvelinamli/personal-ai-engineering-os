// Kabuğun yüklediği proje listesi (kenar çubuğu ile ekranlar aynı veriyi paylaşır; çift istek yok).
import { createContext, useContext } from "react";
import type { ProjectInfo } from "../api/types";

export interface ProjectsCtx {
  projects: readonly ProjectInfo[];
  /** İlk yanıt geldi mi (boş liste ile "henüz yüklenmedi" ayrımı). */
  loaded: boolean;
  error: string | null;
}

export const ProjectsContext = createContext<ProjectsCtx>({ projects: [], loaded: false, error: null });

export function useProjects(): ProjectsCtx {
  return useContext(ProjectsContext);
}

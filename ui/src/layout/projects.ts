// Kabuğun yüklediği proje listesi (kenar çubuğu ile ekranlar aynı veriyi paylaşır; çift istek yok).
import { createContext, useContext } from "react";
import type { ProjectInfo } from "../api/types";
import type { ShellAction } from "./shellState";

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

/** Silme onayını açar (mevcut `requestDeleteProject` akışı): proje etkin yapılır, Build görünümü onay kutusunu gösterir. */
export function requestRemoveProject(dispatch: (a: ShellAction) => void, projectId: string): void {
  dispatch({ type: "setProject", projectId });
  dispatch({ type: "setView", view: "workspace" });
  dispatch({ type: "setMode", mode: "build" });
  dispatch({ type: "requestDeleteProject", projectId });
}

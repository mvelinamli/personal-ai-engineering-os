// Etkinlik çubuğundaki "AI Lab" girdisi: bekleyen Danışman önerisi varsa yalnız minik kehribar nokta (Faz 8 C3).
import type { ReactNode } from "react";
import { useT } from "../i18n";
import { useShell } from "./shellState";

export function LabNavButton({ className, icon }: { className: string; icon?: ReactNode }) {
  const t = useT();
  const { state, dispatch } = useShell();
  // Nokta yalnız Lab'da yapılan son danışman analizinden türer; burada ağ çağrısı yoktur.
  const pending = (state.advisorPending?.count ?? 0) > 0;
  return (
    <button
      type="button"
      aria-label={pending ? t("shell.nav.labPending") : undefined}
      title={t("shell.nav.lab")}
      aria-current={state.view === "lab" ? "page" : undefined}
      onClick={() => {
        dispatch({ type: "setView", view: "lab" });
        dispatch({ type: "setSidebar", open: true });
      }}
      className={className}
    >
      {icon ? (
        <>
          {icon}
          <span className="sr-only">{t("shell.nav.lab")}</span>
        </>
      ) : (
        t("shell.nav.lab")
      )}
      {pending && (
        <span
          aria-hidden="true"
          data-testid="lab-pending-dot"
          className={
            icon
              ? "absolute right-2 top-2 inline-block size-1.5 rounded-full bg-signal-amber"
              : "ml-2 inline-block size-1.5 rounded-full bg-signal-amber align-middle"
          }
        />
      )}
    </button>
  );
}

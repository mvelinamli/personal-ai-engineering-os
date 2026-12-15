// Sol şeritteki "AI Lab" girdisi: bekleyen Danışman önerisi varsa yalnız minik kehribar nokta (Faz 8 C3).
import { useShell } from "./shellState";

export const LAB_NAV_LABEL = "AI Lab";
export const LAB_NAV_PENDING_LABEL = "AI Lab — yeni öneri var";

export function LabNavButton({ className }: { className: string }) {
  const { state, dispatch } = useShell();
  // Nokta yalnız Lab'da yapılan son danışman analizinden türer; burada ağ çağrısı yoktur.
  const pending = (state.advisorPending?.count ?? 0) > 0;
  return (
    <button
      type="button"
      aria-label={pending ? LAB_NAV_PENDING_LABEL : undefined}
      aria-current={state.view === "lab" ? "page" : undefined}
      onClick={() => dispatch({ type: "setView", view: "lab" })}
      className={className}
    >
      {LAB_NAV_LABEL}
      {pending && <span aria-hidden="true" data-testid="lab-pending-dot" className="ml-2 inline-block size-1.5 rounded-full bg-signal-amber align-middle" />}
    </button>
  );
}

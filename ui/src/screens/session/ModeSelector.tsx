// Ask · Design · Build 3'lü küçük seçici (ajan panelinin yazma alanında, K-03). Mod kabuk durumundadır.
// Adlar i18n'dendir (en: Ask/Design/Build, tr: Sor/Tasarla/İnşa).
import { useT } from "../../i18n";
import { useShell, type ShellMode } from "../../layout/shellState";

const MODES = [
  { id: "ask", key: "session.mode.ask" },
  { id: "design", key: "session.mode.design" },
  { id: "build", key: "session.mode.build" },
] as const satisfies readonly { id: ShellMode; key: string }[];

export function ModeSelector() {
  const t = useT();
  const { state, dispatch } = useShell();
  return (
    <div role="group" aria-label={t("build.mode.group")} className="inline-flex shrink-0 rounded border border-line p-0.5">
      {MODES.map((m) => (
        <button
          key={m.id}
          type="button"
          aria-pressed={state.mode === m.id}
          onClick={() => dispatch({ type: "setMode", mode: m.id })}
          className={`rounded px-2 py-0.5 text-xs ${
            state.mode === m.id ? "bg-white/10 text-ink" : "text-ink-3 hover:text-ink"
          }`}
        >
          {t(m.key)}
        </button>
      ))}
    </div>
  );
}

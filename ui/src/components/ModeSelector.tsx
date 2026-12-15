// Ask · Design · Build 3'lü küçük seçici (giriş kutusunun yanında). Mod kabuk durumundadır.
import { useT } from "../i18n";
import { useShell, type ShellMode } from "../layout/shellState";

const MODES: { id: ShellMode; label: string }[] = [
  { id: "ask", label: "Ask" },
  { id: "design", label: "Design" },
  { id: "build", label: "Build" },
];

export function ModeSelector() {
  const t = useT();
  const { state, dispatch } = useShell();
  return (
    <div role="group" aria-label={t("build.mode.group")} className="inline-flex rounded border border-line p-0.5">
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
          {m.label}
        </button>
      ))}
    </div>
  );
}

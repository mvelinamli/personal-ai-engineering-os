// Proje çipi (ADR-012 D3/R6): "Proje: ad · okuma açık/kapalı"; tıklayınca salt okunur proje okuma
// (`ask_tools`) açılır/kapanır. Güvenlik: gizli dosya deny kuralları yalnız claude sürücüsünde
// uygulanır; Claude ailesi dışı model + okuma açıkken uyarı gösterilir.
import { useT } from "../../i18n";

export function ProjectChip({
  projectName,
  readOn,
  onToggle,
  disabled = false,
  nonClaude,
}: {
  /** Bağlı proje adı; null: projesiz sohbet. */
  projectName: string | null;
  readOn: boolean;
  onToggle: () => void;
  disabled?: boolean;
  /** Seçili model Claude ailesi dışında mı (biliniyorsa). */
  nonClaude: boolean;
}) {
  const t = useT();
  if (!projectName)
    return (
      <span className="truncate text-xs text-ink-3" data-testid="project-chip-none" title={t("session.project.noneHint")}>
        {t("session.project.none")}
      </span>
    );
  const warn = readOn && nonClaude;
  return (
    <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
      <button
        type="button"
        data-testid="project-chip"
        aria-pressed={readOn}
        disabled={disabled}
        onClick={onToggle}
        title={t(readOn ? "session.project.turnOff" : "session.project.turnOn")}
        className="max-w-full truncate rounded border border-line px-1.5 py-0.5 text-xs text-ink-2 hover:bg-white/5 hover:text-ink disabled:cursor-not-allowed disabled:opacity-40"
      >
        {t("session.project.chip", {
          name: projectName,
          state: t(readOn ? "session.project.readOn" : "session.project.readOff"),
        })}
      </button>
      {warn && (
        <span role="note" data-testid="secret-warning" className="text-xs text-signal-amber" title={t("session.project.secretWarnHint")}>
          ⚠ {t("session.project.secretWarn")}
        </span>
      )}
    </span>
  );
}

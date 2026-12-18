// Gizli dosya uyarısı (ADR-012 D3/R6; ADR-013 D4): sohbet projeye her zaman salt okunur erişir; gizli dosya
// deny kuralları yalnız claude sürücüsünde uygulanır, Claude ailesi dışı modelde kısa bir not gösterilir.
import { useT } from "../../i18n";

export function SecretWarning({ show }: { show: boolean }) {
  const t = useT();
  if (!show) return null;
  return (
    <span role="note" data-testid="secret-warning" className="text-xs text-signal-amber" title={t("session.project.secretWarnHint")}>
      ⚠ {t("session.project.secretWarn")}
    </span>
  );
}

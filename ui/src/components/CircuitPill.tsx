// Tek kırmızı sinyal hapı (Faz 8, plan 1.3): yalnız bir devre kesici OPEN iken görünür.
import type { ProviderHealthView } from "../api/types";
import { useT } from "../i18n";

export function CircuitPill({ providers, onClick }: { providers: readonly ProviderHealthView[]; onClick?: () => void }) {
  const t = useT();
  const open = providers.filter((p) => p.state === "open");
  if (open.length === 0) return null;
  const first = open[0];
  const label = open.length === 1 && first
      ? t("build.providerHealth.pill.single", { provider: first.provider })
      : t("build.providerHealth.pill.multi", { n: open.length });
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      className="inline-flex items-center gap-1.5 rounded-full border border-signal-red/40 bg-signal-red/10 px-2.5 py-0.5 text-xs text-signal-red hover:bg-signal-red/20"
    >
      <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-signal-red" />
      {label}
    </button>
  );
}

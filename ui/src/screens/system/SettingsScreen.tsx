// Ayarlar / Sistem Sağlığı görünümü (ADR-009 D9, D11): açılışta doctor; sağlayıcı devre durumu;
// idempotent bootstrap.
import { useState } from "react";
import type { OSEvent } from "../../api/types";
import { ProviderHealthBar } from "../../components/ProviderHealthBar";
import { Button, ErrorNote } from "../../components/ui";
import { LOCALES, LOCALE_NAME, useLocale, useT } from "../../i18n";
import { useShellState } from "../../layout/shellState";
import { ConnectionsPanel } from "./ConnectionsPanel";
import { DoctorPanel } from "./DoctorPanel";
import { restartText } from "./systemText";
import { BootstrapSummary, useBootstrap } from "./useBootstrap";

export function SettingsScreen({ events, runId }: { events: OSEvent[]; runId: string | null }) {
  const t = useT();
  const { locale, setLocale } = useLocale();
  const { doctorSeq, settingsSection: sec } = useShellState();
  const { busy, result, error, run } = useBootstrap();
  // Bootstrap'ten sonra teşhis yeniden çalışsın.
  const [afterBootstrap, setAfterBootstrap] = useState(0);
  return (
    <section aria-label={t("system.settings.aria")} className="space-y-8">
      <h2 className="text-base font-semibold text-ink">{t("system.settings.title")}</h2>

      {sec === "language" && (
      <section aria-label={t("shell.lang.label")} className="space-y-3">
        <h3 className="text-sm font-medium text-ink">{t("shell.lang.label")}</h3>
        <p className="text-xs text-ink-3">{t("shell.lang.hint")}</p>
        <div role="radiogroup" aria-label={t("shell.lang.label")} className="flex gap-2">
          {LOCALES.map((l) => (
            <Button
              key={l}
              role="radio"
              aria-checked={locale === l}
              lang={l}
              tone={locale === l ? "primary" : "neutral"}
              onClick={() => setLocale(l)}
            >
              {LOCALE_NAME[l]}
            </Button>
          ))}
        </div>
      </section>
      )}

      {sec === "health" && (
      <section aria-label={t("system.settings.doctorAria")} className="space-y-3">
        <h3 className="text-sm font-medium text-ink">{t("system.settings.doctor")}</h3>
        <DoctorPanel runSeq={doctorSeq * 1000 + afterBootstrap} />
      </section>
      )}

      {sec === "setup" && (
      <section aria-label={t("system.settings.setupAria")} className="space-y-3">
        <h3 className="text-sm font-medium text-ink">{t("system.settings.setup")}</h3>
        <p className="text-xs text-ink-3">
          {t("system.settings.setupHelp")}
        </p>
        <Button
          disabled={busy}
          onClick={() =>
            void run().then((r) => {
              if (r) setAfterBootstrap((n) => n + 1);
            })
          }
        >
          {busy ? t("system.settings.running") : t("system.settings.bootstrap")}
        </Button>
        <ErrorNote text={error} />
        {result?.restart_required && (
          <p role="status" className="text-sm text-signal-amber">
            {restartText()}
          </p>
        )}
        {result && <BootstrapSummary result={result} />}
      </section>
      )}

      {sec === "providers" && (
      <section aria-label={t("system.settings.providersAria")} className="space-y-3">
        <h3 className="text-sm font-medium text-ink">{t("system.settings.providers")}</h3>
        <ProviderHealthBar events={events} runId={runId} />
        <h3 className="pt-2 text-sm font-medium text-ink">{t("connections.title")}</h3>
        <ConnectionsPanel />
      </section>
      )}
    </section>
  );
}

// Bootstrap eylemi + sonuç özeti (kurulum ekranı ve Ayarlar paylaşır). Bootstrap idempotenttir.
import { useCallback, useRef, useState } from "react";
import type { BootstrapResult } from "../../api/types";
import { useApi } from "../../hooks";
import { useT } from "../../i18n";
import { bootstrapErrorText } from "./systemText";

export function useBootstrap() {
  const api = useApi();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<BootstrapResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const lock = useRef(false);
  const run = useCallback(async (): Promise<BootstrapResult | null> => {
    if (lock.current) return null; // çift tık / döngü yok: tek uçuş
    lock.current = true;
    setBusy(true);
    setError(null);
    try {
      const r = await api.systemBootstrap();
      setResult(r);
      return r;
    } catch (e) {
      setResult(null);
      setError(bootstrapErrorText(e));
      return null;
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }, [api]);
  return { busy, result, error, run };
}

function PathList({ title, items }: { title: string; items: readonly string[] | undefined }) {
  if (!items || items.length === 0) return null;
  return (
    <div>
      <p className="text-xs text-ink-3">{title}</p>
      <ul className="mt-1 space-y-0.5">
        {items.map((f) => (
          <li key={f} className="break-all font-mono text-xs text-ink-2">
            {f}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function BootstrapSummary({ result }: { result: BootstrapResult }) {
  const t = useT();
  return (
    <div data-testid="bootstrap-summary" className="space-y-2 rounded border border-line bg-canvas p-3">
      <PathList title={t("system.bootstrap.created")} items={result.created_files} />
      <PathList title={t("system.bootstrap.skipped")} items={result.skipped_files} />
      <PathList title={t("system.bootstrap.hints")} items={result.hints} />
    </div>
  );
}

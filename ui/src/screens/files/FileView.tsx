// Dosya sekmesi (orta alan): salt okunur görüntüleyici (ADR-010 K-10). Düz metin + satır numarası; sözdizimi
// renklendirme yok. `ref.line` varsa o satır vurgulanır ve görünüme kaydırılır.
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiRequestError } from "../../api/client";
import type { ProjectFile } from "../../api/types";
import { Empty, ErrorNote } from "../../components/ui";
import { errText, useApi } from "../../hooks";
import { useT } from "../../i18n";
import type { EditorTab } from "../../layout/shellState";
import { useOptionalShell } from "../../layout/shellState";
import { fileBaseName } from "../../layout/tabs";

const INITIAL_LINES = 2000;
const CHUNK = 2000;

export function FileView({ tab }: { tab: EditorTab }) {
  const api = useApi();
  const t = useT();
  const shell = useOptionalShell();
  const projectId = tab.ref.projectId ?? "";
  const path = tab.ref.path ?? "";
  const target = Number(tab.ref.line);
  const [data, setData] = useState<ProjectFile | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Çok büyük dosyalarda ilk çizim sınırlıdır; "daha fazla" ile genişler. Hedef satır sınırın dışındaysa sınır ona yükselir.
  const [limit, setLimit] = useState(INITIAL_LINES);
  const tRef = useRef(t);
  tRef.current = t;
  useEffect(() => {
    let alive = true;
    setData(null);
    setError(null);
    setLimit(INITIAL_LINES);
    api
      .projectFile(projectId, path)
      .then((f) => alive && setData(f))
      .catch((e: unknown) => {
        if (!alive) return;
        setError(e instanceof ApiRequestError && e.code === "not_found" ? tRef.current("shell.file.notFound") : errText(e));
      });
    return () => {
      alive = false;
    };
  }, [api, projectId, path]);
  const lineRef = useRef<HTMLDivElement>(null);
  // Yeniden açılmış (kalıcı) sekmeler başlığı yoldan alır.
  useEffect(() => {
    if (shell && path && tab.title !== fileBaseName(path)) shell.dispatch({ type: "setTabTitle", id: tab.id, title: fileBaseName(path) });
  }, [shell, tab.id, tab.title, path]);
  const lines = useMemo(() => {
    if (!data || data.binary || typeof data.content !== "string" || data.content === "") return [];
    const l = data.content.split("\n");
    if (l.length > 1 && l[l.length - 1] === "") l.pop();
    return l;
  }, [data]);
  useEffect(() => {
    if (lines.length > 0 && Number.isFinite(target)) lineRef.current?.scrollIntoView?.({ block: "center" });
  }, [lines, target]);
  const shown = Math.min(lines.length, Math.max(limit, Number.isFinite(target) ? target + CHUNK : 0));
  const digits = String(lines.length).length;

  return (
    <div data-testid="file-view" className="space-y-3">
      <header className="flex flex-wrap items-baseline gap-3">
        <h2 className="min-w-0 break-all font-mono text-sm text-ink" title={path}>
          {path}
        </h2>
        <span className="rounded border border-line px-1.5 text-xs text-ink-3">{t("shell.file.readOnly")}</span>
        {lines.length > 0 && <span className="text-xs text-ink-3">{t("shell.file.lines", { n: lines.length })}</span>}
      </header>
      {error && (
        <ErrorNote text={t("shell.file.error", { detail: error })} />
      )}
      {!data && !error && <Empty>{t("shell.file.loading")}</Empty>}
      {data?.binary && <Empty>{t("shell.file.binary", { size: data.size })}</Empty>}
      {data && !data.binary && data.truncated && (
        <p role="status" className="text-xs text-signal-amber">
          {t("shell.file.truncated", { size: data.size })}
        </p>
      )}
      {data && !data.binary && lines.length === 0 && <Empty>{t("shell.file.empty")}</Empty>}
      {lines.length > 0 && (
        <div
          role="region"
          aria-label={t("shell.file.content", { path })}
          tabIndex={0}
          className="overflow-x-auto rounded border border-line bg-surface py-2 font-mono text-xs leading-5"
        >
          {lines.slice(0, shown).map((text, i) => {
            const n = i + 1;
            const hit = n === target;
            return (
              <div
                key={n}
                ref={hit ? lineRef : undefined}
                data-line={n}
                aria-current={hit ? "location" : undefined}
                className={`flex ${hit ? "bg-white/10" : ""}`}
              >
                <span aria-hidden="true" className="sticky left-0 shrink-0 select-none bg-surface px-3 text-right text-ink-3" data-digits={digits}>
                  {n}
                </span>
                <span className="whitespace-pre pr-4 text-ink-2">{text === "" ? " " : text}</span>
              </div>
            );
          })}
          {shown < lines.length && (
            <button
              type="button"
              onClick={() => setLimit(shown + CHUNK)}
              className="sticky left-0 m-2 rounded border border-line px-2 py-1 text-ink-2 hover:bg-white/10"
            >
              {t("shell.file.showMore", { n: lines.length - shown })}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

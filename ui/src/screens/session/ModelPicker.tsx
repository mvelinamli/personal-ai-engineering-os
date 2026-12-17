// Model seçici (ADR-012 D1/D5, R1): yazma alanının alt satırında tek düğme + açılır liste. Katalog
// `GET /api/models`'tan gelir (her açılışta tazelenir; daemon 60 sn önbellekler). Liste: arama kutusu,
// abonelik / yerel başlıkları altında sağlayıcı grupları, sağlık noktası, yetenek rozetleri; çevrimdışı
// grup hatasıyla görünür ve seçilemez. Klavye: ↑/↓ gezinir, Enter seçer, Esc kapatır (odak düğmeye döner);
// dış tık kapatır.
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import type { ModelCatalog, ProviderModelHealth, ProviderModels } from "../../api/types";
import { ErrorNote } from "../../components/ui";
import { useApi, useLoader } from "../../hooks";
import { useT } from "../../i18n";
import { ESC_PRIORITY, useEscapeLayer } from "../../lib/escapeStack";
import {
  buildSections,
  enabledOptions,
  findOption,
  findProvider,
  type ModelChoice,
} from "./chatPrefs";

const DOT_CLASS: Record<ProviderModelHealth, string> = {
  ok: "bg-signal-green",
  degraded: "bg-signal-amber",
  open: "bg-signal-red",
  offline: "bg-ink-3",
  unknown: "bg-ink-3",
};

const HEALTH_KEY = {
  ok: "session.model.health.ok",
  degraded: "session.model.health.degraded",
  open: "session.model.health.open",
  offline: "session.model.health.offline",
  unknown: "session.model.health.unknown",
} as const satisfies Record<ProviderModelHealth, string>;

export function HealthDot({ health }: { health: ProviderModelHealth }) {
  const t = useT();
  return (
    <>
      <span aria-hidden="true" className={`inline-block size-1.5 shrink-0 rounded-full ${DOT_CLASS[health]}`} />
      <span className="sr-only">{t(HEALTH_KEY[health])}</span>
    </>
  );
}

/** Katalog yükleyicisi: seçici ve proje çipi (aile uyarısı) aynı veriyi paylaşır. */
export function useModelCatalog() {
  const api = useApi();
  const [seq, setSeq] = useState(0);
  const res = useLoader<ModelCatalog>(() => api.models(), [api], seq);
  return { ...res, refresh: () => setSeq((n) => n + 1) };
}

export function ModelPicker({
  catalog,
  loading,
  error,
  onRefresh,
  value,
  fallbackLabel,
  onSelect,
  disabled = false,
  open: openProp,
  onOpenChange,
}: {
  catalog: ModelCatalog | null;
  loading: boolean;
  error: string | null;
  /** Açılışta katalog tazelenir (yerel sunucu yeni açılmış olabilir). */
  onRefresh?: () => void;
  /** Etkin seçim (oturumun modeli ya da yeni sohbet için son seçim); null: daemon varsayılanı. */
  value: ModelChoice | null;
  /** Katalogda bulunmayan değer için gösterilecek ad (ör. oturumun ham takma adı). */
  fallbackLabel?: string;
  onSelect: (c: ModelChoice) => void;
  disabled?: boolean;
  /** Denetimli kullanım (ör. "Modeli değiştir" komutu / ipucu düğmesi). */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const t = useT();
  const [openState, setOpenState] = useState(false);
  // Devre dışıyken (ör. yanıt akarken) denetimli açılış da yok sayılır (P2-F m4).
  const open = (openProp ?? openState) && !disabled;
  const setOpen = (v: boolean) => {
    if (openProp === undefined) setOpenState(v);
    onOpenChange?.(v);
  };
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listId = useId();
  const sections = useMemo(() => buildSections(catalog, query), [catalog, query]);
  const flat = useMemo(() => enabledOptions(sections), [sections]);
  // DOM kimlikleri sıra numarasıyla: `a.b` ile `a_b` gibi anahtarlar çakışmaz (kararlı, benzersiz).
  const optIndex = useMemo(() => {
    const m = new Map<string, number>();
    for (const sec of sections) for (const g of sec.groups) for (const o of g.options) if (!m.has(o.key)) m.set(o.key, m.size);
    return m;
  }, [sections]);
  const selectedKey = value ? `${value.provider}::${findOption(catalog, value)?.alias ?? value.model}` : null;

  const close = (refocus: boolean) => {
    setOpen(false);
    if (refocus) buttonRef.current?.focus();
  };
  useEscapeLayer(open, () => close(true), ESC_PRIORITY.drawer);

  // Açılış: arama sıfırlanır, katalog tazelenir, etkin öğe seçili olana kurulur, odak arama kutusunda.
  const refreshRef = useRef(onRefresh);
  refreshRef.current = onRefresh;
  useEffect(() => {
    if (!open) return;
    setQuery("");
    refreshRef.current?.();
    inputRef.current?.focus();
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const i = flat.findIndex((o) => o.key === selectedKey);
    setActive(i >= 0 ? i : 0);
    // yalnız açılışta ve sorgu değişince yeniden kurulur
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, query, catalog]);

  // Dış tık kapatır.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: Event) => {
      if (e.target instanceof Node && rootRef.current?.contains(e.target)) return;
      setOpen(false);
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
    // setOpen kararlı değil ama yalnız `open` değişince yeniden bağlanması yeterli
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const choose = (provider: string, alias: string) => {
    close(true);
    onSelect({ provider, model: alias });
  };

  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!flat.length) return;
      const d = e.key === "ArrowDown" ? 1 : -1;
      setActive((i) => (i + d + flat.length) % flat.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      const o = flat[active];
      if (o) choose(o.provider, o.option.alias);
    } else if (e.key === "Tab") {
      close(false);
    }
  };

  const activeKey = flat[active]?.key ?? null;
  const optId = (key: string) => `${listId}-o${optIndex.get(key) ?? -1}`;
  useEffect(() => {
    if (!open || !activeKey) return;
    document.getElementById(optId(activeKey))?.scrollIntoView?.({ block: "nearest" });
    // optId yalnız optIndex'e bağlı
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, activeKey, optIndex]);

  const current = findOption(catalog, value);
  const currentProvider = value ? findProvider(catalog, value.provider) : null;
  const label = current?.label ?? (value ? (fallbackLabel ?? value.model) : t("session.model.default"));

  return (
    <div ref={rootRef} className="relative min-w-0">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={t("session.model.button", { label })}
        title={value ? `${value.provider} · ${current?.model_id ?? value.model}` : t("session.model.defaultHint")}
        disabled={disabled}
        onClick={() => setOpen(!open)}
        className="flex max-w-full items-center gap-1.5 truncate rounded px-1.5 py-0.5 text-xs text-ink-2 hover:bg-white/5 hover:text-ink disabled:cursor-not-allowed disabled:opacity-40"
      >
        {currentProvider && <HealthDot health={currentProvider.health} />}
        <span className="truncate">{label}</span>
        <span aria-hidden="true" className="text-ink-3">
          ▾
        </span>
      </button>
      {open && (
        <div
          data-testid="model-picker"
          className="absolute bottom-full left-0 z-30 mb-1 w-80 max-w-[min(20rem,calc(100vw-2rem))] space-y-2 rounded-lg border border-line bg-surface p-2 shadow-lg"
        >
          <input
            ref={inputRef}
            role="combobox"
            aria-expanded="true"
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={activeKey ? optId(activeKey) : undefined}
            aria-label={t("session.model.search")}
            placeholder={t("session.model.searchPlaceholder")}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onKey}
            className="w-full rounded border border-line bg-canvas px-2 py-1 text-sm text-ink placeholder:text-ink-3 focus:border-ink-2 focus:outline-none"
          />
          <ErrorNote text={error} />
          <div role="listbox" id={listId} aria-label={t("session.model.list")} className="max-h-72 overflow-y-auto">
            {!catalog && loading && <p className="px-2 py-1 text-xs text-ink-3">{t("session.model.loading")}</p>}
            {catalog && sections.length === 0 && (
              <p className="px-2 py-1 text-xs text-ink-3" data-testid="model-picker-empty">
                {t("session.model.noMatch")}
              </p>
            )}
            {sections.map((sec, si) => (
              <div role="presentation" key={sec.kind} data-testid={`model-section-${sec.kind}`}>
                <div role="presentation" className="px-2 pb-1 pt-2 text-[11px] font-medium uppercase tracking-wide text-ink-3">
                  {t(sec.kind === "local" ? "session.model.local" : "session.model.subscription")}
                </div>
                {sec.groups.map((g, gi) => (
                  <ProviderGroup
                    key={g.provider.provider}
                    provider={g.provider}
                    idBase={`${listId}-g${si}-${gi}`}
                  >
                    {g.options.map((o) => {
                      const selected = o.key === selectedKey;
                      const isActive = o.key === activeKey;
                      return (
                        <div
                          key={o.key}
                          id={optId(o.key)}
                          role="option"
                          aria-selected={selected}
                          aria-disabled={o.disabled || undefined}
                          data-active={isActive || undefined}
                          onMouseDown={(e) => e.preventDefault()}
                          onMouseEnter={() => {
                            const i = flat.findIndex((x) => x.key === o.key);
                            if (i >= 0) setActive(i);
                          }}
                          onClick={() => !o.disabled && choose(o.provider, o.option.alias)}
                          className={`flex cursor-pointer items-baseline justify-between gap-2 rounded px-2 py-1 text-sm ${
                            o.disabled
                              ? "cursor-not-allowed text-ink-3"
                              : isActive
                                ? "bg-white/10 text-ink"
                                : "text-ink-2 hover:bg-white/5"
                          }`}
                        >
                          <span className="min-w-0 truncate">
                            {selected && <span aria-hidden="true">✓ </span>}
                            {o.option.label}
                            {o.option.source === "discovered" && (
                              <span className="ml-1 text-[11px] text-ink-3">{t("session.model.discovered")}</span>
                            )}
                          </span>
                          <span className="shrink-0 truncate text-[11px] text-ink-3">{o.option.model_id}</span>
                        </div>
                      );
                    })}
                  </ProviderGroup>
                ))}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function ProviderGroup({
  provider: p,
  idBase,
  children,
}: {
  provider: ProviderModels;
  idBase: string;
  children: ReactNode;
}) {
  const t = useT();
  const headId = `${idBase}-h`;
  const offline = p.health === "offline";
  return (
    <div role="group" aria-labelledby={headId} data-testid={`model-group-${p.provider}`}>
      <div id={headId} className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 px-2 py-1 text-xs text-ink-2">
        <HealthDot health={p.health} />
        <span className="font-medium">{p.provider}</span>
        {offline && <span className="text-ink-3">· {t("session.model.health.offline")}</span>}
        {p.capabilities.read_project && <Badge>{t("session.model.badge.readsProject")}</Badge>}
        {p.capabilities.stream && <Badge>{t("session.model.badge.stream")}</Badge>}
      </div>
      {p.error && (
        <p className="px-2 pb-1 text-xs text-signal-amber" data-testid={`model-group-error-${p.provider}`}>
          {p.error}
        </p>
      )}
      {(p.models ?? []).length === 0 && !p.error && (
        <p className="px-2 pb-1 text-xs text-ink-3">{t("session.model.noModels")}</p>
      )}
      {children}
    </div>
  );
}

function Badge({ children }: { children: ReactNode }) {
  return <span className="rounded border border-line px-1 text-[10px] leading-4 text-ink-3">{children}</span>;
}

// Müfettiş çekmecesi (Faz 8 C1, katman 2): sağdan kayan, isteğe bağlı panel. Kapalıyken DOM'da
// yoktur (yer kaplamaz). Sekmeler: Diff · DAG · Karar Defteri · AST Dilimi. İçeriği ekranlar
// `useInspectorContent(tab, node)` ile kaydeder (örn. Build: diff + dag; oturum ekranı: ledger).
// Esc, `lib/escapeStack` üzerinden en üstteki katman olarak kapatır (modal > çekmece).
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { ESC_PRIORITY, useEscapeLayer } from "../lib/escapeStack";
import { INSPECTOR_TABS, useShell, type InspectorTab } from "../layout/shellState";

// --- içerik kaydı ---------------------------------------------------------------------------

type ContentMap = Partial<Record<InspectorTab, { owner: string; node: ReactNode }>>;

interface ContentActions {
  set: (tab: InspectorTab, owner: string, node: ReactNode) => void;
  clear: (tab: InspectorTab, owner: string) => void;
}

const ContentStateContext = createContext<ContentMap>({});
// Eylemler kararlı kimlikli ayrı bağlamdadır: içerik sağlayan ekran her düğüm değişiminde yeniden çizilmez.
const ContentActionsContext = createContext<ContentActions | null>(null);

export function InspectorContentProvider({ children }: { children: ReactNode }) {
  const [map, setMap] = useState<ContentMap>({});
  const actions = useMemo<ContentActions>(
    () => ({
      set: (tab, owner, node) => setMap((m) => ({ ...m, [tab]: { owner, node } })),
      clear: (tab, owner) =>
        setMap((m) => {
          if (m[tab]?.owner !== owner) return m;
          const { [tab]: _removed, ...rest } = m;
          return rest;
        }),
    }),
    [],
  );
  return (
    <ContentActionsContext.Provider value={actions}>
      <ContentStateContext.Provider value={map}>{children}</ContentStateContext.Provider>
    </ContentActionsContext.Provider>
  );
}

/** Bu bileşen yaşadığı sürece `tab` sekmesinin içeriğini sağlar (`null` → boş durum).
 *  Sağlayıcı yoksa (yalıtılmış test) sessizce hiçbir şey yapmaz. */
export function useInspectorContent(tab: InspectorTab, node: ReactNode | null): void {
  const actions = useContext(ContentActionsContext);
  const owner = useId();
  useEffect(() => {
    if (!actions) return;
    if (node === null || node === undefined || node === false) actions.clear(tab, owner);
    else actions.set(tab, owner, node);
  }, [actions, tab, owner, node]);
  useEffect(() => {
    if (!actions) return;
    return () => actions.clear(tab, owner);
  }, [actions, tab, owner]);
}

// --- çekmece --------------------------------------------------------------------------------

const EMPTY_TEXT: Record<InspectorTab, string> = {
  diff: "Gösterilecek diff yok. Bir koşu seçin.",
  dag: "Gösterilecek görev grafiği yok. Bir koşu seçin.",
  ledger: "Karar Defteri yalnızca Design/Ask oturumunda dolar.",
  // Daemon'da koşu başına AST bağlam dilimi veren bir API yok (ADR-004 yalnız dahili kullanım).
  ast: "Bu koşu için bağlam dilimi yok.",
};

export function InspectorDrawer({ inert = false }: { inert?: boolean }) {
  const { state, dispatch } = useShell();
  if (!state.inspectorOpen) return null;
  return (
    <DrawerBody
      tab={state.inspectorTab}
      inert={inert}
      onTab={(tab) => dispatch({ type: "setInspectorTab", tab })}
      onClose={() => dispatch({ type: "setInspector", open: false })}
    />
  );
}

function DrawerBody({
  tab,
  inert,
  onTab,
  onClose,
}: {
  tab: InspectorTab;
  inert: boolean;
  onTab: (t: InspectorTab) => void;
  onClose: () => void;
}) {
  const content = useContext(ContentStateContext);
  const baseId = useId();
  const tabRefs = useRef<Partial<Record<InspectorTab, HTMLButtonElement | null>>>({});
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEscapeLayer(true, () => closeRef.current(), ESC_PRIORITY.drawer);

  // Odak: açılışta etkin sekmeye; kapanınca tetikleyen öğeye döner.
  useEffect(() => {
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    tabRefs.current[tab]?.focus();
    return () => {
      if (trigger?.isConnected) trigger.focus();
    };
    // yalnız açılış/kapanış
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const onTabKey = useCallback(
    (e: KeyboardEvent<HTMLButtonElement>) => {
      const idx = INSPECTOR_TABS.findIndex((t) => t.id === tab);
      let next = idx;
      if (e.key === "ArrowRight") next = (idx + 1) % INSPECTOR_TABS.length;
      else if (e.key === "ArrowLeft") next = (idx - 1 + INSPECTOR_TABS.length) % INSPECTOR_TABS.length;
      else if (e.key === "Home") next = 0;
      else if (e.key === "End") next = INSPECTOR_TABS.length - 1;
      else return;
      e.preventDefault();
      const t = INSPECTOR_TABS[next]!.id;
      onTab(t);
      tabRefs.current[t]?.focus();
    },
    [tab, onTab],
  );

  const entry = content[tab];
  return (
    <aside
      aria-label="Müfettiş çekmecesi"
      inert={inert}
      className="inspector-drawer fixed inset-y-0 right-0 z-40 flex w-[min(600px,100vw)] flex-col border-l border-line bg-elevated"
    >
      <div className="flex items-center gap-2 border-b border-line px-3">
        <div role="tablist" aria-label="Müfettiş sekmeleri" className="flex min-w-0 flex-1 gap-1">
          {INSPECTOR_TABS.map((t) => (
            <button
              key={t.id}
              ref={(el) => {
                tabRefs.current[t.id] = el;
              }}
              type="button"
              role="tab"
              id={`${baseId}-tab-${t.id}`}
              aria-selected={tab === t.id}
              aria-controls={`${baseId}-panel`}
              tabIndex={tab === t.id ? 0 : -1}
              onClick={() => onTab(t.id)}
              onKeyDown={onTabKey}
              className={`whitespace-nowrap border-b-2 px-2 py-2.5 text-sm ${
                tab === t.id ? "border-ink text-ink" : "border-transparent text-ink-2 hover:text-ink"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          aria-label="Çekmeceyi kapat"
          onClick={onClose}
          className="rounded px-2 py-1 text-sm text-ink-2 hover:text-ink"
        >
          ✕
        </button>
      </div>
      <div
        role="tabpanel"
        id={`${baseId}-panel`}
        aria-labelledby={`${baseId}-tab-${tab}`}
        className="min-h-0 flex-1 overflow-y-auto p-4"
      >
        {entry ? entry.node : <p className="text-sm text-ink-3">{EMPTY_TEXT[tab]}</p>}
      </div>
    </aside>
  );
}

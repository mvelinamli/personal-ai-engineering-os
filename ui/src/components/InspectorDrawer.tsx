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
  useRef,
  useState,
  useSyncExternalStore,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { ESC_PRIORITY, useEscapeLayer } from "../lib/escapeStack";
import { INSPECTOR_TABS, useShell, type InspectorTab, type InspectorTarget, type ShellState } from "../layout/shellState";

// --- içerik kaydı ---------------------------------------------------------------------------

type ContentMap = Partial<Record<InspectorTab, { owner: string; node: ReactNode }>>;

/** Dış depo: içerik düğümleri React durumunda değil burada tutulur. Çekmece kapalıyken (abone yok)
 *  düğüm güncellemeleri hiçbir yeniden çizim tetiklemez; aynı düğüm tekrar yazılırsa bildirim yoktur. */
class ContentStore {
  private map: ContentMap = {};
  private listeners = new Set<() => void>();
  subscribe = (l: () => void) => {
    this.listeners.add(l);
    return () => {
      this.listeners.delete(l);
    };
  };
  get = (): ContentMap => this.map;
  set(tab: InspectorTab, owner: string, node: ReactNode) {
    const cur = this.map[tab];
    if (cur && cur.owner === owner && cur.node === node) return;
    this.map = { ...this.map, [tab]: { owner, node } };
    this.emit();
  }
  clear(tab: InspectorTab, owner: string) {
    if (this.map[tab]?.owner !== owner) return;
    const { [tab]: _removed, ...rest } = this.map;
    this.map = rest;
    this.emit();
  }
  private emit() {
    for (const l of [...this.listeners]) l();
  }
}

const EMPTY_STORE = new ContentStore();
const ContentStoreContext = createContext<ContentStore | null>(null);

export function InspectorContentProvider({ children }: { children: ReactNode }) {
  const [store] = useState(() => new ContentStore());
  return <ContentStoreContext.Provider value={store}>{children}</ContentStoreContext.Provider>;
}

/** Bu bileşen yaşadığı sürece `tab` sekmesinin içeriğini sağlar (`null` → boş durum).
 *  Sağlayıcı yoksa (yalıtılmış test) sessizce hiçbir şey yapmaz. */
export function useInspectorContent(tab: InspectorTab, node: ReactNode | null): void {
  const store = useContext(ContentStoreContext);
  const owner = useId();
  useEffect(() => {
    if (!store) return;
    if (node === null || node === undefined || node === false) store.clear(tab, owner);
    else store.set(tab, owner, node);
  }, [store, tab, owner, node]);
  useEffect(() => {
    if (!store) return;
    return () => store.clear(tab, owner);
  }, [store, tab, owner]);
}

// --- çekmece --------------------------------------------------------------------------------

const EMPTY_TEXT: Record<InspectorTab, string> = {
  diff: "Gösterilecek diff yok. Bir koşu seçin.",
  dag: "Gösterilecek görev grafiği yok. Bir koşu seçin.",
  ledger: "Karar Defteri yalnızca Design/Ask oturumunda dolar.",
  // Daemon'da koşu başına AST bağlam dilimi veren bir API yok (ADR-004 yalnız dahili kullanım).
  ast: "Bu koşu için bağlam dilimi yok.",
};

/** Hedef, etkin sekmenin içeriğiyle uyuşuyor mu? (içerikler aktif koşu/oturuma bağlı kaydedilir.)
 *  Hedef yoksa (`null`) aktif bağlam varsayılır. Diff/DAG/AST koşu, Karar Defteri oturum hedefi ister. */
export function targetMatches(tab: InspectorTab, target: InspectorTarget | null, s: ShellState): boolean {
  if (!target) return true;
  if (tab === "ledger") {
    return target.kind === "session" && (target.sessionId === s.selectedSession.ask || target.sessionId === s.selectedSession.design);
  }
  return target.kind === "run" && target.runId === s.activeRunId;
}

function targetLabel(t: InspectorTarget | null): string | null {
  if (!t) return null;
  return t.kind === "run" ? `Koşu ${t.runId}` : `Oturum ${t.sessionId}`;
}

export function InspectorDrawer({ inert = false }: { inert?: boolean }) {
  const { state, dispatch } = useShell();
  if (!state.inspectorOpen) return null;
  return (
    <DrawerBody
      tab={state.inspectorTab}
      target={state.inspectorTarget}
      matches={targetMatches(state.inspectorTab, state.inspectorTarget, state)}
      inert={inert}
      onTab={(tab) => dispatch({ type: "setInspectorTab", tab })}
      onClose={() => dispatch({ type: "setInspector", open: false })}
    />
  );
}

function DrawerBody({
  tab,
  target,
  matches,
  inert,
  onTab,
  onClose,
}: {
  tab: InspectorTab;
  target: InspectorTarget | null;
  matches: boolean;
  inert: boolean;
  onTab: (t: InspectorTab) => void;
  onClose: () => void;
}) {
  const store = useContext(ContentStoreContext) ?? EMPTY_STORE;
  const content = useSyncExternalStore(store.subscribe, store.get);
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
        {targetLabel(target) && (
          <span data-testid="inspector-target" className="max-w-[10rem] truncate text-xs text-ink-3" title={targetLabel(target)!}>
            {targetLabel(target)}
          </span>
        )}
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
        {!matches ? (
          <p className="text-sm text-ink-3">Çekmece başka bir koşuya/oturuma işaret ediyor; bu sekmede gösterilecek içerik yok.</p>
        ) : entry ? (
          entry.node
        ) : (
          <p className="text-sm text-ink-3">{EMPTY_TEXT[tab]}</p>
        )}
      </div>
    </aside>
  );
}

// Başlık çubuğu (36px): logo · görünüm başlığı · ⌘K arama kutusu · bölge düğmeleri · bağlamsal eylem yuvası.
import type { ReactNode } from "react";
import { useT } from "../i18n";
import { useShell } from "./shellState";

export function TitleBar({
  title,
  isMac,
  slotRef,
  action,
  sidebarVisible,
  onToggleSidebar,
}: {
  title: string;
  isMac: boolean;
  /** `TopBarAction` portalının hedefi. */
  slotRef: (el: HTMLElement | null) => void;
  action?: ReactNode;
  /** Sol panel gerçekten görünüyor mu (dar pencerede kaplama dahil). */
  sidebarVisible: boolean;
  onToggleSidebar: () => void;
}) {
  const t = useT();
  const { state, dispatch } = useShell();
  const tog = (on: boolean) =>
    `rounded px-2 py-1 text-xs ${on ? "bg-white/10 text-ink" : "text-ink-3 hover:bg-white/5 hover:text-ink"}`;
  return (
    <header
      aria-label={t("shell.title.bar")}
      className="flex h-9 shrink-0 items-center gap-3 border-b border-line bg-surface px-3"
    >
      <span aria-hidden="true" className="text-xs font-semibold tracking-wide text-ink">
        AIOS
      </span>
      <h1 className="min-w-0 truncate text-sm text-ink-2">{title}</h1>
      <button
        type="button"
        onClick={() => dispatch({ type: "setPalette", open: true })}
        className="mx-auto flex h-6 w-72 max-w-[40%] items-center justify-between truncate rounded border border-line bg-canvas px-2 text-xs text-ink-3 hover:text-ink"
      >
        <span className="truncate">{t("shell.title.search")}</span>
        <kbd className="ml-2 shrink-0">{isMac ? "⌘K" : "Ctrl K"}</kbd>
      </button>
      <div className="flex items-center gap-1">
        <button
          type="button"
          aria-label={t("shell.title.sidebar")}
          title={`${t("shell.title.sidebar")} (${isMac ? "⌘B" : "Ctrl+B"})`}
          data-sidebar-toggle=""
          aria-pressed={sidebarVisible}
          onClick={onToggleSidebar}
          className={tog(sidebarVisible)}
        >
          {isMac ? "⌘B" : "^B"}
        </button>
        <button
          type="button"
          aria-label={t("shell.title.panel")}
          title={`${t("shell.title.panel")} (${isMac ? "⌘J" : "Ctrl+J"})`}
          aria-pressed={state.panelOpen}
          onClick={() => dispatch({ type: "togglePanel" })}
          className={tog(state.panelOpen)}
        >
          {isMac ? "⌘J" : "^J"}
        </button>
        <button
          type="button"
          aria-label={t("shell.title.agent")}
          title={`${t("shell.title.agent")} (${isMac ? "⌘L" : "Ctrl+L"})`}
          aria-pressed={state.agentOpen}
          onClick={() => dispatch({ type: "toggleAgent" })}
          className={tog(state.agentOpen)}
        >
          {isMac ? "⌘L" : "^L"}
        </button>
      </div>
      <div data-testid="topbar-action" ref={slotRef} className="flex items-center">
        {action}
      </div>
    </header>
  );
}

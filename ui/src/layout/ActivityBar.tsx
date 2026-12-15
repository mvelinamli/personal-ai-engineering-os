// Etkinlik çubuğu (48px): Gezgin · Ara · Değişiklikler · Koşular · AI Lab · Ayarlar (altta).
import type { ReactNode } from "react";
import { useT, type MessageKey } from "../i18n";
import { LabNavButton } from "./LabNavButton";
import { useShell, type ActivityView } from "./shellState";

const svg = (d: ReactNode) => (
  <svg
    aria-hidden="true"
    viewBox="0 0 24 24"
    className="size-5"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.6"
    strokeLinecap="round"
    strokeLinejoin="round"
  >
    {d}
  </svg>
);

const ICONS: Record<ActivityView, ReactNode> = {
  explorer: svg(<path d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2.5h8.5A1.5 1.5 0 0 1 21 9v8.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z" />),
  search: svg(
    <>
      <circle cx="11" cy="11" r="6" />
      <path d="m20 20-4.5-4.5" />
    </>,
  ),
  changes: svg(
    <>
      <circle cx="6" cy="6" r="2" />
      <circle cx="6" cy="18" r="2" />
      <circle cx="18" cy="9" r="2" />
      <path d="M6 8v8M18 11c0 4-6 3-12 5" />
    </>,
  ),
  runs: svg(<path d="M7 5v14l12-7z" />),
  lab: svg(<path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.8 3h10.4A2 2 0 0 0 19 18l-5-9V3" />),
  settings: svg(<path d="M4 7h10M18 7h2M4 17h2M10 17h10M14 5v4M8 15v4" />),
};

const LABEL: Record<ActivityView, MessageKey> = {
  explorer: "shell.activity.explorer",
  search: "shell.activity.search",
  changes: "shell.activity.changes",
  runs: "shell.activity.runs",
  lab: "shell.activity.lab",
  settings: "shell.activity.settings",
};

const TOP: readonly Exclude<ActivityView, "lab" | "settings">[] = ["explorer", "search", "changes", "runs"];

export function ActivityBar() {
  const t = useT();
  const { state, dispatch } = useShell();
  const cls = (active: boolean) =>
    `relative flex size-12 items-center justify-center ${
      active ? "bg-white/10 text-ink" : "text-ink-3 hover:bg-white/5 hover:text-ink"
    }`;
  return (
    <nav
      aria-label={t("shell.activity.main")}
      className="flex w-12 shrink-0 flex-col border-r border-line bg-surface"
    >
      {TOP.map((a) => (
        <button
          key={a}
          type="button"
          aria-label={t(LABEL[a])}
          title={t(LABEL[a])}
          aria-current={state.activity === a ? "page" : undefined}
          onClick={() => {
            dispatch({ type: "setActivity", activity: a });
            dispatch({ type: "setSidebar", open: true });
          }}
          className={cls(state.activity === a)}
        >
          {ICONS[a]}
        </button>
      ))}
      <div className="mt-auto flex flex-col">
        <LabNavButton className={cls(state.view === "lab")} icon={ICONS.lab} />
        <button
          type="button"
          aria-label={t("shell.nav.settings")}
          title={t("shell.nav.settings")}
          aria-current={state.view === "settings" ? "page" : undefined}
          onClick={() => {
            dispatch({ type: "setView", view: "settings" });
            dispatch({ type: "setSidebar", open: true });
          }}
          className={cls(state.view === "settings")}
        >
          {ICONS.settings}
        </button>
      </div>
    </nav>
  );
}

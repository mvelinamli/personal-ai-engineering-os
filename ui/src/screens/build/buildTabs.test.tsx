// Orta alan sekmeleri: MergeView, ChangesPanel, ProjectOverview ve BuildView'in sekme türüne göre yönlendirmesi.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import { CommandRegistry, CommandRegistryContext } from "../../commands/registry";
import type { ProjectInfo, RunSnapshot } from "../../api/types";
import { ApiContext, type RunView } from "../../hooks";
import { Sidebar } from "../../layout/Sidebar";
import { ProjectsContext } from "../../layout/projects";
import { ShellProvider, useShell, type ShellState } from "../../layout/shellState";
import { mergeTab, projectTab, runTab } from "../../layout/tabs";
import { useEnglish, expectEnglishUi } from "../../test/en";
import { BuildView } from "./BuildView";
import { MergeView } from "./MergeView";
import { ProjectOverview } from "./ProjectOverview";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}
const PROJECT: ProjectInfo = { id: "P", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" };
const DIFF = [
  "diff --git a/src/a.ts b/src/a.ts",
  "--- a/src/a.ts",
  "+++ b/src/a.ts",
  "@@ -1,2 +1,2 @@",
  " keep",
  "-old line",
  "+new line",
].join("\n");
const diffBody = { diff: DIFF, files: [{ path: "src/a.ts", added: 1, deleted: 1 }], truncated: false };

const snapOf = (over: Partial<RunSnapshot> = {}): RunSnapshot => ({
  run_id: "A",
  state: "AWAITING_MERGE_APPROVAL",
  request: "istek",
  base_commit: "abc",
  tasks: [{ task_id: "T1", state: "APPROVED", attempt: 1, fingerprints: [], telemetry_event_ids: [] }],
  last_seq_id: 1,
  created_at: "2026-12-13T10:00:00Z",
  updated_at: "2026-12-13T10:00:00Z",
  ...over,
});
const mkView = (snapshot: RunSnapshot | null): RunView => ({ snapshot, events: [], status: "open", error: null, refresh: vi.fn() });

const calls: { method: string; url: string }[] = [];
function client(extra: (u: string, init?: RequestInit) => Response | null = () => null) {
  calls.length = 0;
  const f = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url);
    calls.push({ method: init?.method ?? "GET", url: u });
    const o = extra(u, init);
    if (o) return o;
    if (u.includes("/diff")) return json(200, diffBody);
    if (u.endsWith("/snapshot")) return json(200, snapOf());
    if (u.includes("/api/runs?"))
      return json(200, [
        { run_id: "A", project_id: "P", state: "COMPLETED", request: "ilk istek", task_count: 2, created_at: "2026-12-13T10:00:00Z", updated_at: "2026-12-13T10:00:00Z" },
      ]);
    if (u.endsWith("/merge") || u.endsWith("/abort")) return json(202, { run_id: "A", action: "x", accepted: true });
    return json(404, { code: "x", message: "x" });
  });
  return new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
}

let st: ShellState;
let send: ReturnType<typeof useShell>["dispatch"];
function Probe() {
  const s = useShell();
  st = s.state;
  send = s.dispatch;
  return null;
}
function wrap(c: ApiClient, initial: Partial<ShellState>, children: React.ReactNode) {
  return render(
    <ApiContext.Provider value={c}>
      <CommandRegistryContext.Provider value={new CommandRegistry()}>
        <ProjectsContext.Provider value={{ projects: [PROJECT], loaded: true, error: null }}>
          <ShellProvider initial={initial}>
            <Probe />
            {children}
          </ShellProvider>
        </ProjectsContext.Provider>
      </CommandRegistryContext.Provider>
    </ApiContext.Provider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("MergeView", () => {
  it("yan yana farkı gösterir, tek sütuna geçer", async () => {
    wrap(client(), { activeProjectId: "P", activeRunId: "A" }, <MergeView runId="A" view={mkView(snapOf())} />);
    expect(await screen.findByTestId("merge-split")).toHaveTextContent("old line");
    expect(screen.getByTestId("merge-split")).toHaveTextContent("new line");
    fireEvent.click(screen.getByRole("button", { name: "Tek sütun" }));
    expect(screen.queryByTestId("merge-split")).toBeNull();
    expect(screen.getByTestId("merge-file")).toHaveTextContent("+new line");
  });

  it("dosya gezintisi düğmedir; konumu (hash) değiştirmez ve dosyaya kaydırır", async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    wrap(client(), { activeProjectId: "P", activeRunId: "A" }, <MergeView runId="A" view={mkView(snapOf())} />);
    await screen.findByTestId("merge-split");
    const nav = screen.getByRole("navigation");
    expect(nav.querySelector("a")).toBeNull();
    fireEvent.click(within(nav).getAllByRole("button")[0]!);
    expect(scroll).toHaveBeenCalledTimes(1);
    expect(window.location.hash).toBe("");
  });

  it("birleştir onayı POST /merge atar", async () => {
    wrap(client(), { activeProjectId: "P", activeRunId: "A" }, <MergeView runId="A" view={mkView(snapOf())} />);
    await screen.findByTestId("merge-split");
    fireEvent.click(screen.getByRole("button", { name: "Birleştir" }));
    const d = screen.getByRole("dialog", { name: "Birleştirme onayı" });
    fireEvent.click(within(d).getByRole("button", { name: "Evet, birleştir" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/api/runs/A/merge"))).toBe(true));
  });

  it("reddet = koşuyu iptal (POST /abort)", async () => {
    wrap(client(), { activeProjectId: "P", activeRunId: "A" }, <MergeView runId="A" view={mkView(snapOf())} />);
    await screen.findByTestId("merge-split");
    fireEvent.click(screen.getByRole("button", { name: "Reddet (koşuyu iptal et)" }));
    const d = screen.getByRole("dialog", { name: "Koşuyu iptal et" });
    fireEvent.click(within(d).getByRole("button", { name: "Koşuyu iptal et" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/api/runs/A/abort"))).toBe(true));
    expect(calls.some((c) => c.url.endsWith("/reject"))).toBe(false);
  });

  it("onay beklemeyen koşuda düğmeler kapalı", async () => {
    wrap(client(), { activeProjectId: "P", activeRunId: "A" }, <MergeView runId="A" view={mkView(snapOf({ state: "COMPLETED" }))} />);
    expect(screen.getByRole("button", { name: "Birleştir" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Reddet (koşuyu iptal et)" })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("birleştirme onayı beklemiyor");
  });
});

describe("MergeView (en)", () => {
  useEnglish();
  it("ham anahtar ve Türkçe harf yok", async () => {
    const { container } = wrap(client(), { activeProjectId: "P", activeRunId: "A" }, <MergeView runId="A" view={mkView(snapOf())} />);
    await screen.findByTestId("merge-split");
    expect(screen.getByRole("button", { name: "Reject (abort run)" })).toBeEnabled();
    expectEnglishUi(container);
  });
});

describe("ChangesPanel (Sidebar, ⇧⌘G etkinliği)", () => {
  it("koşusuz boş durum; koşuyla dosyaları listeler ve tıklayınca Değişiklikler alt sekmesini açar", async () => {
    const c = client();
    wrap(c, { activeProjectId: "P", activeRunId: null, activity: "changes", view: "workspace" }, <Sidebar projects={[PROJECT]} drafts={[]} />);
    expect(screen.getByText("Değişen dosyalarını görmek için bir koşu açın.")).toBeInTheDocument();
    act(() => send({ type: "setRun", runId: "A" }));
    const btn = await screen.findByRole("button", { name: /src\/a\.ts/ });
    expect(btn).toHaveTextContent("+1");
    fireEvent.click(btn);
    expect(st.runSubTab).toBe("changes");
    expect(st.activeTabId).toBe("run:A");
    expect(st.tabs.find((x) => x.id === "run:A")?.ref.projectId).toBe("P");
  });
});

describe("ProjectOverview", () => {
  it("ad, yol, son koşular; koşuya tıklayınca koşu sekmesi; kaydı sil isteği", async () => {
    wrap(client(), { activeProjectId: "P" }, <ProjectOverview project={PROJECT} />);
    expect(screen.getByRole("heading", { name: "demo" })).toBeInTheDocument();
    expect(screen.getByText("/tmp/demo")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "İstek panelini aç" }));
    expect(st.agentOpen).toBe(true);
    expect(st.mode).toBe("build");
    fireEvent.click(await screen.findByRole("button", { name: "A" }));
    expect(st.activeTabId).toBe("run:A");
    fireEvent.click(screen.getByRole("button", { name: "Kaydı sil" }));
    expect(st.deleteProjectRequest).toBe("P");
  });

  it("meta verilirse dal ve kalite kapıları görünür; verilmezse görünmez", async () => {
    const { unmount } = wrap(client(), { activeProjectId: "P" }, <ProjectOverview project={PROJECT} meta={{ branch: "main", clean: true, gates: [{ name: "test", command: "vitest", required: true, timeout_sec: 300 }] }} />);
    const metaEl = screen.getByTestId("project-meta");
    expect(metaEl).toHaveTextContent("Dal: main");
    expect(metaEl).toHaveTextContent("temiz");
    expect(screen.getByText("vitest")).toBeInTheDocument();
    unmount();
    wrap(client(), { activeProjectId: "P" }, <ProjectOverview project={PROJECT} />);
    expect(screen.queryByText("Algılanan kalite kapıları")).toBeNull();
  });
});

describe("BuildView sekme yönlendirmesi", () => {
  it("project sekmesi ProjectOverview, merge sekmesi MergeView gösterir", async () => {
    const view = mkView(snapOf());
    const c = client();
    wrap(c, { activeProjectId: "P", activeRunId: "A", tabs: [projectTab(PROJECT)], activeTabId: "project:P" }, <BuildView view={view} />);
    expect(screen.getByTestId("project-overview")).toBeInTheDocument();
    act(() => send({ type: "openTab", tab: mergeTab("P", "A", "Birleştirme A") }));
    expect(await screen.findByTestId("merge-view")).toBeInTheDocument();
    expect(screen.queryByTestId("project-overview")).toBeNull();
  });

  it("koşu sekmesi koşu ekranı; merge onayında 'Birleştirme görünümünü aç' merge sekmesi açar", async () => {
    wrap(client(), { activeProjectId: "P", activeRunId: "A", tabs: [runTab("P", "A")], activeTabId: "run:A" }, <BuildView view={mkView(snapOf())} />);
    expect(screen.getByTestId("run-flow")).toBeInTheDocument();
    expect(screen.getByTestId("run-subtabs")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Birleştirme görünümünü aç" }));
    expect(st.activeTabId).toBe("merge:A");
    expect(st.tabs.find((x) => x.id === "merge:A")?.ref.projectId).toBe("P");
  });
});

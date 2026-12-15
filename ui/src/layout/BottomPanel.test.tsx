// Alt panel (ADR-010 D8): Olaylar (canlı akış, düzey süzgeci, dibe sabitleme) ve Sorunlar (kapı/bulgu/yükseltme).
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { OSEvent, RunSnapshot } from "../api/types";
import type { RunView } from "../hooks";
import { expectEnglishUi, useEnglish } from "../test/en";
import { BottomPanel } from "./BottomPanel";
import { RunViewContext } from "./runViewContext";
import { ShellProvider, useShell, type ShellState } from "./shellState";

let st: ShellState;
function Probe() {
  st = useShell().state;
  return null;
}

let seq = 0;
const ev = (event_type: OSEvent["event_type"], payload: Record<string, unknown>, task_id: string | null = null): OSEvent => ({
  event_type,
  payload,
  run_id: "r1",
  seq_id: ++seq,
  task_id,
  timestamp: "2026-12-15T10:00:00Z",
});
const snap = (over: Partial<RunSnapshot> = {}): RunSnapshot => ({
  run_id: "r1",
  state: "EXECUTING_TASKS",
  request: "x",
  base_commit: "abc",
  tasks: [],
  last_seq_id: 1,
  created_at: "2026-12-15T10:00:00Z",
  updated_at: "2026-12-15T10:00:00Z",
  ...over,
});
const view = (events: OSEvent[], snapshot: RunSnapshot | null = snap()): RunView => ({
  snapshot,
  events,
  status: "open",
  error: null,
  refresh: vi.fn(),
});

function setup(v: RunView | null, initial: Partial<ShellState> = {}) {
  const ui = (rv: RunView | null) => (
    <ShellProvider initial={{ panelOpen: true, activeProjectId: "p1", activeRunId: "r1", ...initial }}>
      <RunViewContext.Provider value={rv}>
        <BottomPanel />
        <Probe />
      </RunViewContext.Provider>
    </ShellProvider>
  );
  const r = render(ui(v));
  return { ...r, rerenderView: (rv: RunView | null) => r.rerender(ui(rv)) };
}

const GATE_FAIL = () => ev("gate.completed", { passed: false, failed_gate: "lint", scope: "staging", summary: "2 lint errors" }, "t1");
const FINDING = () =>
  ev("verifier.completed", {
    approved: false,
    findings: [
      { severity: "major", file_path: "src/a.ts", line_hint: 12, issue: "null olabilir", suggested_fix: "" },
      { severity: "nit", file_path: "", issue: "isimlendirme", suggested_fix: "" },
    ],
  }, "t1");

describe("alt panel: Olaylar", () => {
  it("etkin koşu yokken boş durum gösterir", () => {
    setup(null, { activeRunId: null });
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Etkin koşu yok. Canlı olayları görmek için bir koşu seçin.");
    expect(screen.queryByTestId("panel-count-events")).toBeNull();
  });

  it("olayları listeler ve sekmede sayıyı gösterir; olay yoksa bekleme metni", () => {
    const { unmount } = setup(view([ev("run.state_changed", { from: "INTAKE", to: "PLANNING" }), ev("run.completed", {})]));
    expect(within(screen.getByRole("list", { name: "Koşu olayları" })).getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByTestId("panel-count-events")).toHaveTextContent("2");
    unmount();
    setup(view([]));
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Olaylar bekleniyor…");
  });

  it("düzey süzgeci yalnız uyarı/hata olaylarını bırakır", () => {
    setup(view([ev("run.state_changed", { from: "A", to: "B" }), GATE_FAIL(), FINDING()]));
    const list = () => within(screen.getByRole("list", { name: "Koşu olayları" })).getAllByRole("listitem");
    expect(list()).toHaveLength(3);
    fireEvent.change(screen.getByLabelText("Olayları düzeye göre süz"), { target: { value: "error" } });
    expect(list()).toHaveLength(1);
    expect(list()[0]).toHaveAttribute("data-level", "error");
    fireEvent.change(screen.getByLabelText("Olayları düzeye göre süz"), { target: { value: "warn" } });
    expect(list()).toHaveLength(2);
  });

  it("dibe sabitken yeni olayla sona kayar; yukarı çıkınca sabitleme çözülür ve 'En sona git' görünür", () => {
    const events = [ev("run.state_changed", { from: "A", to: "B" })];
    const { rerenderView } = setup(view(events));
    const box = screen.getByRole("list", { name: "Koşu olayları" }).parentElement as HTMLElement;
    Object.defineProperty(box, "scrollHeight", { configurable: true, value: 1000 });
    Object.defineProperty(box, "clientHeight", { configurable: true, value: 100 });
    // Dipte: yeni olay gelince scrollTop sona gider.
    rerenderView(view([...events, ev("run.completed", {})]));
    expect(box.scrollTop).toBe(1000);
    // Yukarı çık: sabitleme çözülür, yeni olay kaydırmaz.
    box.scrollTop = 0;
    fireEvent.scroll(box);
    expect(screen.getByRole("button", { name: "En sona git" })).toBeInTheDocument();
    rerenderView(view([...events, ev("run.completed", {}), ev("run.interrupted", {})]));
    expect(box.scrollTop).toBe(0);
    fireEvent.click(screen.getByRole("button", { name: "En sona git" }));
    expect(box.scrollTop).toBe(1000);
    expect(screen.queryByRole("button", { name: "En sona git" })).toBeNull();
  });
});

describe("alt panel: Sorunlar", () => {
  it("etkin koşu yokken ve sorun yokken boş durumlar", () => {
    const { unmount } = setup(null, { activeRunId: null, panelTab: "problems" });
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Etkin koşu yok. Sorunlar bir koşu seçilince görünür.");
    unmount();
    setup(view([]), { panelTab: "problems" });
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Bu koşuda sorun yok.");
  });

  it("kapı hatası, bulgular ve yükseltme nedenini türetir; sekme sayısı doğru", () => {
    setup(
      view([GATE_FAIL(), FINDING()], snap({ state: "ESCALATED", escalation_reason: "max_attempts" })),
      { panelTab: "problems" },
    );
    const items = within(screen.getByRole("list", { name: "Sorunlar" })).getAllByRole("listitem");
    expect(items).toHaveLength(4);
    expect(screen.getByTestId("panel-count-problems")).toHaveTextContent("4");
    expect(items[0]).toHaveTextContent("2 lint errors");
    expect(items[1]).toHaveTextContent("src/a.ts:12");
    expect(items[1]).toHaveTextContent("büyük");
    expect(items[3]).toHaveTextContent("Koşu yükseltildi");
  });

  it("sonraki başarılı kapı önceki hatayı siler", () => {
    setup(view([GATE_FAIL(), ev("gate.completed", { passed: true, scope: "staging" }, "t1")]), { panelTab: "problems" });
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Bu koşuda sorun yok.");
    expect(screen.queryByTestId("panel-count-problems")).toBeNull();
  });

  it("dosya:satır olan bulguya tıklamak dosya ön izleme sekmesini satırla açar", () => {
    setup(view([FINDING()]), { panelTab: "problems" });
    fireEvent.click(screen.getByRole("button", { name: /null olabilir/ }));
    expect(st.activeTabId).toBe("file:p1:src/a.ts");
    const tab = st.tabs.find((x) => x.id === "file:p1:src/a.ts");
    expect(tab?.preview).toBe(true);
    expect(tab?.ref).toMatchObject({ projectId: "p1", path: "src/a.ts", line: "12" });
  });

  it("dosyasız bulgu Değişiklikler alt sekmesinde, kapı hatası grafikte koşu sekmesini açar", () => {
    setup(view([GATE_FAIL(), FINDING()]), { panelTab: "problems", runSubTab: "ast" });
    fireEvent.click(screen.getByRole("button", { name: /isimlendirme/ }));
    expect(st.activeTabId).toBe("run:r1");
    expect(st.runSubTab).toBe("changes");
    fireEvent.click(screen.getByRole("button", { name: /Kapı başarısız/ }));
    expect(st.runSubTab).toBe("graph");
  });

  it("görev yükseltmesi ayrı sorun olur", () => {
    setup(
      view([], snap({ tasks: [{ task_id: "t9", state: "ESCALATED", attempt: 2, escalation_reason: "no_progress", fingerprints: [], telemetry_event_ids: [] }] })),
      { panelTab: "problems" },
    );
    expect(screen.getByRole("list", { name: "Sorunlar" })).toHaveTextContent("t9");
  });
});

describe("alt panel: sekmeler ve dil", () => {
  it("sekme düğmeleri durumu değiştirir; terminal sekmesi yoktur", () => {
    setup(view([]));
    expect(screen.getAllByRole("tab")).toHaveLength(2);
    fireEvent.click(screen.getByRole("tab", { name: "Sorunlar" }));
    expect(st.panelTab).toBe("problems");
  });
});

describe("alt panel (en)", () => {
  useEnglish();
  it("İngilizce arayüzde ham anahtar ve Türkçe harf yok", () => {
    const { container } = setup(view([GATE_FAIL(), FINDING()], snap({ state: "ESCALATED", escalation_reason: "blocked" })));
    expectEnglishUi(container);
    act(() => fireEvent.click(screen.getByRole("tab", { name: /Problems/ })));
    expectEnglishUi(container);
    expect(screen.getByRole("tab", { name: /Events/ })).toBeInTheDocument();
  });
});

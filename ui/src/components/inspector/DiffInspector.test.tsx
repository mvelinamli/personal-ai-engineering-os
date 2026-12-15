import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import { ApiContext, type RunView } from "../../hooks";
import { clearDiffFocus, setDiffFocus, useDiffFocus } from "../../screens/build/diffFocus";
import { DIFF_COLLAPSE_LINES, DiffInspector } from "./DiffInspector";

const view: RunView = {
  snapshot: {
    run_id: "r1",
    state: "AWAITING_MERGE_APPROVAL",
    request: "x",
    base_commit: "abc",
    tasks: [{ task_id: "T1", state: "APPROVED", attempt: 1, fingerprints: [], telemetry_event_ids: [] }],
    last_seq_id: 3,
    created_at: "2026-12-13T10:00:00Z",
    updated_at: "2026-12-13T10:00:00Z",
  },
  events: [],
  status: "open",
  error: null,
  refresh: () => {},
};

describe("DiffInspector diff", () => {
  it("truncated uyarısı gösterir ve dosya istatistiklerini kullanır", async () => {
    const body = {
      diff: "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x\n+y\n",
      files: [
        { path: "a.py", added: 7, deleted: 2 },
        { path: "big.bin", added: 100, deleted: 0 },
      ],
      truncated: true,
    };
    const fetchFn = vi.fn(async () => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } }));
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <DiffInspector runId="r1" view={view} />
      </ApiContext.Provider>,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("kırpıldı");
    expect(screen.getByTestId("diff-summary")).toHaveTextContent("2 dosya");
    expect(screen.getByText("+7")).toBeInTheDocument();
    expect(screen.getByText("big.bin")).toBeInTheDocument();
  });

  it("odaklanan yol diff'te yoksa odak deposu yine de temizlenir", async () => {
    const body = { diff: "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x\n+y\n", files: [{ path: "a.py", added: 1, deleted: 1 }], truncated: false };
    const fetchFn = vi.fn(async () => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } }));
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    setDiffFocus({ runId: "r1", taskId: "T1", path: "yok.py" });
    function Probe() {
      const f = useDiffFocus("r1");
      return (
        <>
          <span data-testid="probe">{f ? "set" : "empty"}</span>
          <DiffInspector runId="r1" view={view} focus={f} />
        </>
      );
    }
    render(
      <ApiContext.Provider value={client}>
        <Probe />
      </ApiContext.Provider>,
    );
    expect(screen.getByTestId("probe")).toHaveTextContent("set");
    await waitFor(() => expect(screen.getByTestId("probe")).toHaveTextContent("empty"));
    clearDiffFocus();
  });

  function renderWith(body: unknown) {
    const fetchFn = vi.fn(async () => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } }));
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <DiffInspector runId="r1" view={view} />
      </ApiContext.Provider>,
    );
  }

  it("boşluklu/ASCII dışı yolu daemon istatistiğiyle eşleştirir (çift gösterim yok)", async () => {
    renderWith({
      diff: 'diff --git "a/\\304\\237 x.txt" "b/\\304\\237 x.txt"\n--- "a/\\304\\237 x.txt"\t\n+++ "b/\\304\\237 x.txt"\t\n@@ -1 +1 @@\n-a\n+b\n',
      files: [{ path: "ğ x.txt", added: 1, deleted: 1 }],
      truncated: false,
    });
    expect(await screen.findAllByText("ğ x.txt")).toHaveLength(1);
  });

  it("eşiği aşan dosya daraltılmış gelir, tıklanınca render edilir", async () => {
    const n = DIFF_COLLAPSE_LINES + 5;
    const adds = Array.from({ length: n }, (_, i) => `+satir-${i}`).join("\n");
    renderWith({
      diff: `diff --git a/big.txt b/big.txt\n--- /dev/null\n+++ b/big.txt\n@@ -0,0 +1,${n} @@\n${adds}\n`,
      files: [{ path: "big.txt", added: n, deleted: 0 }],
      truncated: false,
    });
    const btn = await screen.findByRole("button", { name: /göster/ });
    expect(screen.queryByText("+satir-0")).toBeNull();
    fireEvent.click(btn);
    expect(screen.getByText("+satir-0")).toBeInTheDocument();
  });

  it("worktree_not_found nötr bilgi olarak görünür, hata kutusu çıkmaz", async () => {
    const fetchFn = vi.fn(
      async () =>
        new Response(JSON.stringify({ code: "worktree_not_found", message: "görev worktree'si yok: T1" }), {
          status: 404,
          headers: { "content-type": "application/json" },
        }),
    );
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <DiffInspector runId="r1" view={view} />
      </ApiContext.Provider>,
    );
    expect(await screen.findByTestId("diff-cleaned")).toHaveTextContent("çalışma alanı temizlendi");
    expect(screen.queryByText(/worktree_not_found/)).toBeNull();
    expect(screen.queryByText("Değişiklik yok.")).toBeNull();
  });

  it("bilinmeyen olay türünü genel görünümle gösterir", async () => {
    const withUnknown: RunView = {
      ...view,
      events: [
        {
          seq_id: 9,
          timestamp: "2026-12-13T10:00:00Z",
          run_id: "r1",
          task_id: "T1",
          event_type: "future.thing" as never,
          payload: { k: "v" },
        },
      ],
    };
    const fetchFn = vi.fn(async () => new Response(JSON.stringify({ diff: "", files: [], truncated: false }), { status: 200, headers: { "content-type": "application/json" } }));
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <DiffInspector runId="r1" view={withUnknown} />
      </ApiContext.Provider>,
    );
    expect(await screen.findByTestId("other-events")).toHaveTextContent("future.thing");
  });
});

describe("DiffInspector çekmece içeriği", () => {
  function renderEvents(events: RunView["events"], v: RunView = view) {
    const fetchFn = vi.fn(async () => new Response(JSON.stringify({ diff: "", files: [], truncated: false }), { status: 200, headers: { "content-type": "application/json" } }));
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <DiffInspector runId="r1" view={{ ...v, events }} />
      </ApiContext.Provider>,
    );
  }

  it("koşu yoksa boş durum gösterir", () => {
    render(<DiffInspector runId={null} view={view} />);
    expect(screen.getByText("Önce bir koşu seçin.")).toBeInTheDocument();
  });

  it("merge'e hazır olayındaki engellemeyen bulguların ayrıntısı gösterilir", async () => {
    renderEvents([
      {
        seq_id: 4,
        timestamp: "2026-12-13T10:00:00Z",
        run_id: "r1",
        task_id: null,
        event_type: "run.ready_to_merge",
        payload: {
          minor_findings: [{ severity: "minor", file_path: "a.py", issue: "ad kötü", suggested_fix: "x", task_id: "T1" }],
        },
      },
    ]);
    const list = await screen.findByTestId("minor-findings");
    expect(list).toHaveTextContent("a.py: ad kötü");
    expect(list).toHaveTextContent("T1");
  });

  it("görev seçici görev durumunu gösterir ve denetçi bulgularını listeler", async () => {
    renderEvents([
      {
        seq_id: 5,
        timestamp: "2026-12-13T10:00:00Z",
        run_id: "r1",
        task_id: "T1",
        event_type: "verifier.completed",
        payload: {
          approved: false,
          blocking: 1,
          attempt: 1,
          tier: "light",
          findings: [{ severity: "major", file_path: "b.py", issue: "hata var", suggested_fix: "düzelt" }],
        },
      },
    ]);
    expect(await screen.findByRole("combobox", { name: "Görev" })).toHaveTextContent("T1 · Onaylandı");
    expect(screen.getByText("hata var")).toBeInTheDocument();
    expect(screen.getByText(/değişiklik istendi \(1 engelleyici\)/)).toBeInTheDocument();
  });
});

describe("DiffInspector son kapı (ADR-005 D4/D6, M4)", () => {
  const gate = (seq: number, task_id: string | null, scope: string | undefined, passed: boolean): RunView["events"][number] => ({
    seq_id: seq,
    timestamp: "2026-12-13T10:00:00Z",
    run_id: "r1",
    task_id,
    event_type: "gate.completed",
    payload: { scope, passed, failed_gate: passed ? null : `kapi-${seq}` },
  });

  function renderEvents(events: RunView["events"]) {
    const fetchFn = vi.fn(async () => new Response(JSON.stringify({ diff: "", files: [], truncated: false }), { status: 200, headers: { "content-type": "application/json" } }));
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <DiffInspector runId="r1" view={{ ...view, events }} />
      </ApiContext.Provider>,
    );
  }

  it("task_id'siz staging kapısı ve eski integration kapısı son kapıdır; görevli staging kapısı değil", async () => {
    renderEvents([
      gate(1, "T1", undefined, true), // görev worktree'si kapısı
      gate(2, "T1", "staging", false), // uygulama sonrası staging kapısı
      gate(3, null, "staging", false), // son kapı
      gate(4, null, "integration", false), // eski koşu son kapısı
    ]);
    const final = await screen.findByTestId("final-gates");
    expect(final).toHaveTextContent("Son kapı");
    expect(final).toHaveTextContent("kapi-3");
    expect(final).toHaveTextContent("kapi-4");
    expect(final).not.toHaveTextContent("kapi-2");
    // Görevin staging kapısı görev kapı özetinde, "staging" işaretiyle görünür.
    const taskPanel = screen.getByText("Kapı özeti — T1").closest("section") ?? document.body;
    expect(taskPanel).toHaveTextContent("staging · kırmızı: kapi-2");
  });

  it("son kapı yoksa bölüm gösterilmez", async () => {
    renderEvents([gate(1, "T1", "staging", true)]);
    await screen.findByText("Kapı özeti — T1");
    expect(screen.queryByTestId("final-gates")).toBeNull();
  });
});

describe("DiffInspector koşu değişimi", () => {
  const snapWith = (runId: string, ids: string[]): RunView => ({
    ...view,
    snapshot: {
      ...view.snapshot!,
      run_id: runId,
      tasks: ids.map((id) => ({ task_id: id, state: "APPROVED", attempt: 1, fingerprints: [], telemetry_event_ids: [] })),
    },
  });

  it("A koşusunda T3 seçiliyken T3'ü olmayan B koşusuna geçince var olmayan göreve istek atılmaz", async () => {
    const fetchFn = vi.fn(async (_u: string | URL | Request) => new Response(JSON.stringify({ diff: "", files: [], truncated: false }), { status: 200, headers: { "content-type": "application/json" } }));
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    const ui = (runId: string, v: RunView) => (
      <ApiContext.Provider value={client}>
        <DiffInspector key={runId} runId={runId} view={v} />
      </ApiContext.Provider>
    );
    const { rerender } = render(ui("A", snapWith("A", ["T1", "T3"])));
    fireEvent.change(screen.getByLabelText("Görev"), { target: { value: "T3" } });
    await waitFor(() => expect(fetchFn.mock.calls.some((c) => String(c[0]).includes("/tasks/T3/"))).toBe(true));
    fetchFn.mockClear();
    rerender(ui("B", snapWith("B", ["T1"])));
    await waitFor(() => expect(fetchFn.mock.calls.some((c) => String(c[0]).includes("/runs/B/tasks/T1/"))).toBe(true));
    expect(fetchFn.mock.calls.some((c) => String(c[0]).includes("/T3"))).toBe(false);
  });

  it("anahtarsız bile olsa (aynı koşuda görev kümesi değişti) seçim mevcut görevlere düşer", async () => {
    const fetchFn = vi.fn(async (_u: string | URL | Request) => new Response(JSON.stringify({ diff: "", files: [], truncated: false }), { status: 200, headers: { "content-type": "application/json" } }));
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    const ui = (v: RunView) => (
      <ApiContext.Provider value={client}>
        <DiffInspector runId="A" view={v} />
      </ApiContext.Provider>
    );
    const { rerender } = render(ui(snapWith("A", ["T1", "T3"])));
    fireEvent.change(screen.getByLabelText("Görev"), { target: { value: "T3" } });
    await waitFor(() => expect(fetchFn.mock.calls.some((c) => String(c[0]).includes("/T3/"))).toBe(true));
    fetchFn.mockClear();
    rerender(ui(snapWith("A", ["T1"])));
    expect(screen.getByLabelText("Görev")).toHaveValue("T1");
    await waitFor(() => expect(fetchFn.mock.calls.some((c) => String(c[0]).includes("/T1/"))).toBe(true));
    expect(fetchFn.mock.calls.some((c) => String(c[0]).includes("/T3"))).toBe(false);
  });
});

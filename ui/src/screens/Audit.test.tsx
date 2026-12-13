import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext, type RunView } from "../hooks";
import { Audit, DIFF_COLLAPSE_LINES } from "./Audit";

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

describe("Audit diff", () => {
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
        <Audit runId="r1" view={view} />
      </ApiContext.Provider>,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("kırpıldı");
    expect(screen.getByTestId("diff-summary")).toHaveTextContent("2 dosya");
    expect(screen.getByText("+7")).toBeInTheDocument();
    expect(screen.getByText("big.bin")).toBeInTheDocument();
  });

  function renderWith(body: unknown) {
    const fetchFn = vi.fn(async () => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } }));
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <Audit runId="r1" view={view} />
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
        <Audit runId="r1" view={view} />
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
        <Audit runId="r1" view={withUnknown} />
      </ApiContext.Provider>,
    );
    expect(await screen.findByTestId("other-events")).toHaveTextContent("future.thing");
  });
});

describe("Audit son kapı (ADR-005 D4/D6, M4)", () => {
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
        <Audit runId="r1" view={{ ...view, events }} />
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

// Orta alan Karar Defteri / spec sekmesi ve sekme üreticileri.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { act } from "react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import type { DecisionLedger } from "../../api/types";
import { ApiContext } from "../../hooks";
import type { EditorTab } from "../../layout/shellState";
import { useEnglish } from "../../test/en";
import { ledgerTab, specTab } from "./docTabs";
import { emitLedgerChanged } from "./ledgerBus";
import { SessionDocTab } from "./SessionDocTab";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const ledger = (over: Partial<DecisionLedger> = {}): DecisionLedger => ({
  revision: 2,
  updated_at: "2026-12-15T10:00:00Z",
  based_on_turn_idx: 3,
  decided_items: ["SQLite kullan"],
  rejected_ideas: [],
  open_questions: [],
  revised_decisions: [],
  active_spec_markdown: "# Spec\nİçerik",
  ...over,
});

function setup(tab: EditorTab, state: { l: DecisionLedger | null } = { l: ledger() }) {
  const calls: { method: string; url: string; body: unknown }[] = [];
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url);
    calls.push({ method: init?.method ?? "GET", url: u, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (u.endsWith("/ledger/revisions"))
      return json(200, [
        { revision: 1, reason: "llm", created_at: "2026-12-15T09:00:00Z" },
        { revision: 2, reason: "llm", created_at: "2026-12-15T10:00:00Z" },
      ]);
    if (u.endsWith("/ledger/revert")) return json(200, ledger({ revision: 3 }));
    if (u.endsWith("/ledger")) return json(200, state.l);
    return json(404, { code: "x", message: "x" });
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  render(
    <ApiContext.Provider value={client}>
      <SessionDocTab tab={tab} />
    </ApiContext.Provider>,
  );
  return { calls, state };
}

const sess = { session_id: "s1", title: "Tasarım A", project_id: "pp" };

describe("docTabs", () => {
  it("defter/spec sekmesi: kind spec, ön izleme, ref.projectId yalnız projeye bağlıyken; uzun başlık kısalır", () => {
    expect(ledgerTab(sess)).toEqual({
      id: "ledger:s1",
      kind: "spec",
      title: "Karar Defteri · Tasarım A",
      ref: { sessionId: "s1", view: "ledger", projectId: "pp" },
      preview: true,
    });
    expect(specTab({ ...sess, project_id: null, promoted_project_id: "q" }).ref).toEqual({ sessionId: "s1", view: "spec", projectId: "q" });
    expect(specTab({ ...sess, project_id: null }).ref).toEqual({ sessionId: "s1", view: "spec" });
    const long = ledgerTab({ ...sess, title: "x".repeat(60) });
    expect(long.title.endsWith("…")).toBe(true);
    expect(long.title.length).toBeLessThan(45);
  });
});

describe("SessionDocTab", () => {
  it("defter sekmesi HTTP ile defteri okur ve kararları gösterir; spec sekmesi spec ön izlemesini açar", async () => {
    const { calls } = setup(ledgerTab(sess));
    expect(await screen.findByText("SQLite kullan")).toBeInTheDocument();
    expect(calls.map((c) => c.url)).toEqual(expect.arrayContaining(["http://x/api/sessions/s1/ledger", "http://x/api/sessions/s1/ledger/revisions"]));
  });

  it("spec görünümü spec ön izlemesini gösterir", async () => {
    setup(specTab(sess));
    expect(await screen.findByTestId("spec-preview")).toHaveTextContent("İçerik");
  });

  it("panel defteri değiştirince (ledgerBus) sekme yeniden okur", async () => {
    const { calls, state } = setup(ledgerTab(sess));
    await screen.findByText("SQLite kullan");
    state.l = ledger({ revision: 3, decided_items: ["Postgres kullan"] });
    act(() => emitLedgerChanged("s1"));
    expect(await screen.findByText("Postgres kullan")).toBeInTheDocument();
    emitLedgerChanged("baska");
    await new Promise((r) => setTimeout(r, 10));
    expect(calls.filter((c) => c.url.endsWith("/api/sessions/s1/ledger"))).toHaveLength(2);
  });

  it("revizyon geri alma POST revert yapar", async () => {
    const { calls } = setup(ledgerTab(sess));
    await screen.findByText("SQLite kullan");
    fireEvent.click(screen.getByRole("button", { name: /Revizyonlar/ }));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "r1 revizyonuna dön" }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith("/ledger/revert"))?.body).toEqual({ revision: 1 }));
  });

  it("defter yokken boş durum", async () => {
    setup(ledgerTab(sess), { l: null });
    expect(await screen.findByText(/Henüz Karar Defteri yok/)).toBeInTheDocument();
  });
});

describe("SessionDocTab (en)", () => {
  useEnglish();
  it("İngilizce başlık ve boş durum", async () => {
    setup(ledgerTab(sess), { l: null });
    expect(await screen.findByText(/No Decision Ledger yet/)).toBeInTheDocument();
    expect(ledgerTab(sess).title).toBe("Ledger · Tasarım A");
  });
});

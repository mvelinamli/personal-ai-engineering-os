// BUILD modunda ajan paneli: istek kutusu burada; gönderim koşu başlatır ve koşu sekmesini açar.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import type { ProjectInfo } from "../../api/types";
import { ApiContext } from "../../hooks";
import { ProjectsContext } from "../../layout/projects";
import { ShellProvider, useShell, type ShellState } from "../../layout/shellState";
import { useEnglish, expectEnglishUi } from "../../test/en";
import { BuildRequestPanel } from "./BuildRequestPanel";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const PROJECT: ProjectInfo = { id: "P", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" };

let st: ShellState;
function Probe() {
  st = useShell().state;
  return null;
}

function setup(fetchImpl: (u: string, init?: RequestInit) => Response, projectId: string | null = "P", extra: Partial<ShellState> = {}) {
  const calls: { method: string; url: string; body: unknown }[] = [];
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url);
    calls.push({ method: init?.method ?? "GET", url: u, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    return fetchImpl(u, init);
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  const ui = (
    <ApiContext.Provider value={client}>
      <ProjectsContext.Provider value={{ projects: [PROJECT], loaded: true, error: null }}>
        <ShellProvider initial={{ activeProjectId: projectId, view: "lab", ...extra }}>
          <Probe />
          <BuildRequestPanel />
        </ShellProvider>
      </ProjectsContext.Provider>
    </ApiContext.Provider>
  );
  return { calls, ...render(ui) };
}

const ok = (u: string, init?: RequestInit) =>
  init?.method === "POST" && u.endsWith("/api/runs") ? json(202, { run_id: "N1" }) : json(404, { code: "x", message: "x" });

describe("BuildRequestPanel", () => {
  it("POST startRun; koşu seçilir, koşu sekmesi (ref.projectId) açılır, çalışma alanına geçilir, kutu temizlenir", async () => {
    const { calls } = setup(ok);
    const box = screen.getByLabelText("Yeni istek");
    const send = screen.getByRole("button", { name: "İsteği gönder" });
    expect(send).toBeDisabled();
    fireEvent.change(box, { target: { value: " bir şey yap " } });
    fireEvent.click(send);
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({ project_id: "P", request: "bir şey yap" }));
    await waitFor(() => expect(st.activeRunId).toBe("N1"));
    expect(st.view).toBe("workspace");
    expect(st.tabs.find((x) => x.id === "run:N1")).toMatchObject({ kind: "run", ref: { projectId: "P", runId: "N1" } });
    expect(st.activeTabId).toBe("run:N1");
    expect(st.refreshSeq).toBe(1);
    expect(box).toHaveValue("");
  });

  it("tek mod seçici; Ask'a basmak kabuk modunu değiştirir; proje adı başlıkta", () => {
    setup(ok);
    expect(screen.getAllByRole("group", { name: "Çalışma modu" })).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Build · demo" })).toBeInTheDocument();
    const group = screen.getByRole("group", { name: "Çalışma modu" });
    expect(within(group).getByRole("button", { name: "İnşa" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(within(group).getByRole("button", { name: "Sor" }));
    expect(st.mode).toBe("ask");
  });

  it("Cmd+Enter gönderir; IME bileşimi sırasında göndermez; başlatma hatası gösterilir", async () => {
    const { calls } = setup((u) => (u.endsWith("/api/runs") ? json(400, { code: "empty_request", message: "boş" }) : json(404, { code: "x", message: "x" })));
    const box = screen.getByLabelText("Yeni istek");
    fireEvent.change(box, { target: { value: "x" } });
    fireEvent.keyDown(box, { key: "Enter", metaKey: true, isComposing: true });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    fireEvent.keyDown(box, { key: "Enter", metaKey: true });
    expect(await screen.findByRole("alert")).toHaveTextContent("boş");
    expect(st.activeRunId).toBeNull();
  });

  it("proje yokken kutu devre dışıdır ve yönlendirme gösterilir", () => {
    setup(ok, null);
    expect(screen.getByLabelText("Yeni istek")).toBeDisabled();
    expect(screen.getByText(/kenar çubuğundan bir proje seçin/)).toBeInTheDocument();
  });

  it("bağlam önerisi: açık koşu sekmesi önerilir, tıklayınca isteğe @run eklenir; otomatik eklenmez", () => {
    const tab = { id: "run:r1", kind: "run" as const, title: "Eski koşu", ref: { projectId: "P", runId: "r1" } };
    setup(ok, "P", { view: "workspace", tabs: [tab], activeTabId: "run:r1" });
    const box = screen.getByLabelText("Yeni istek");
    expect(box).toHaveValue("");
    fireEvent.click(screen.getByTestId("context-chip"));
    expect(box).toHaveValue("@run:r1 ");
    expect(screen.queryByTestId("context-chip")).toBeNull();
  });
});

describe("BuildRequestPanel (en)", () => {
  useEnglish();
  it("İngilizce metinler; ham anahtar ve Türkçe harf yok", () => {
    setup(ok);
    expect(screen.getByRole("button", { name: "Build" })).toHaveAttribute("aria-pressed", "true");
    expectEnglishUi();
  });
});

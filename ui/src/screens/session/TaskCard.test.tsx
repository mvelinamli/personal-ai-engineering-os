import { useState, type ReactNode } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient, ApiRequestError } from "../../api/client";
import { INITIAL_SESSION_STATE, sessionReducer, type SessionViewState } from "../../api/sessionWs";
import type { ChatTurn, ProjectInfo, Session, SessionEvent, SessionTask } from "../../api/types";
import type { WsLike } from "../../api/ws";
import { CommandRegistry, CommandRegistryContext } from "../../commands/registry";
import { ApiContext } from "../../hooks";
import { ProjectsContext } from "../../layout/projects";
import { ShellProvider } from "../../layout/shellState";
import { expectEnglishUi, useEnglish } from "../../test/en";
import { ChatPanel, type ChatPanelProps } from "./ChatPanel";
import { resetDismissedCache } from "./chatPrefs";
import { SessionScreen } from "./SessionScreen";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const session = (over: Partial<Session> = {}): Session => ({
  session_id: "s1",
  mode: "chat",
  title: "Sohbet",
  project_id: "p1",
  active_provider: "claude",
  active_model: "opus",
  model_source: "config",
  active_family: "anthropic",
  ask_tools: true,
  status: "active",
  ledger_rev: 0,
  promoted_run_id: null,
  promoted_project_id: null,
  task_run_ids: [],
  created_at: "2026-12-17T10:00:00Z",
  updated_at: "2026-12-17T10:00:00Z",
  ...over,
});

const REPLY = "Şunu yapalım:\n\n````aios-task\n# Giriş testini düzelt\nlogin.test.ts dosyasındaki beklenen değeri güncelle.\n````";
const turns: ChatTurn[] = [
  { turn_id: "u1", session_id: "s1", idx: 0, role: "user", content: "Testi düzeltir misin?", status: "complete", created_at: "2026-12-17T10:00:00Z" } as ChatTurn,
  { turn_id: "a1", session_id: "s1", idx: 1, role: "assistant", content: REPLY, status: "complete", model_name: "opus", created_at: "2026-12-17T10:00:01Z" } as ChatTurn,
];
const proposal = (over: Partial<SessionTask> = {}): SessionTask => ({
  proposal_id: "p-1",
  session_id: "s1",
  turn_id: "a1",
  source: "model",
  title: "Giriş testini düzelt",
  request: "login.test.ts dosyasındaki beklenen değeri güncelle.",
  run_id: null,
  created_at: "2026-12-17T10:00:02Z",
  started_at: null,
  ...over,
});

const evt = (type: SessionEvent["type"], payload: Record<string, unknown>, seq: number): SessionEvent => ({
  session_id: "s1",
  type,
  seq,
  payload,
  ts: "2026-12-17T10:00:03Z",
});

function baseState(s: Session = session(), tasks: SessionTask[] = []): SessionViewState {
  return sessionReducer(INITIAL_SESSION_STATE, {
    kind: "snapshot",
    snapshot: { session: s, turns, ledger: null, last_seq: 3, in_flight: null, critiques: [], tasks },
  });
}

type Props = Omit<ChatPanelProps, "modelFormOpen" | "onModelFormOpen">;
function Harness(props: Props) {
  const [open, setOpen] = useState(false);
  return (
    <ShellProvider>
      <ChatPanel {...props} modelFormOpen={open} onModelFormOpen={setOpen} />
    </ShellProvider>
  );
}
function props(over: Partial<Props> = {}): Props {
  const st = over.state ?? baseState();
  return {
    session: st.session!,
    state: st,
    status: "open",
    busy: false,
    actionError: null,
    onSend: vi.fn(async () => true),
    onCancel: vi.fn(),
    onChangeModel: vi.fn(async () => true),
    onDismissWarning: vi.fn(),
    onStartTask: vi.fn(async () => ({ run_id: "r1", proposal_id: "p-1", title: "x" })),
    onOpenRun: vi.fn(),
    projectName: "demo",
    ...over,
  };
}

afterEach(() => {
  localStorage.clear();
  resetDismissedCache();
  vi.unstubAllGlobals();
});

describe("sessionReducer: görev olayları", () => {
  it("snapshot tasks + task_proposed ekler; task_started koşuya bağlar ve task_run_ids'e yazar", () => {
    let st = baseState(session(), [proposal({ proposal_id: "old", turn_id: null, source: "manual", run_id: "r0" })]);
    expect(st.tasks.map((x) => x.proposal_id)).toEqual(["old"]);
    st = sessionReducer(st, { kind: "event", event: evt("session.task_proposed", { proposal_id: "p-1", turn_id: "a1", title: "T", request: "R" }, 4) });
    expect(st.tasks[1]).toMatchObject({ proposal_id: "p-1", turn_id: "a1", source: "model", run_id: null, title: "T", request: "R" });
    st = sessionReducer(st, {
      kind: "event",
      event: evt("session.task_started", { proposal_id: "p-1", turn_id: "a1", source: "model", run_id: "r1", project_id: "p1", title: "T" }, 5),
    });
    expect(st.tasks[1]).toMatchObject({ run_id: "r1", request: "R", started_at: "2026-12-17T10:00:03Z" });
    expect(st.session!.task_run_ids).toEqual(["r1"]);
    // Tekrar (aynı seq) yok sayılır; elle görev (bilinmeyen öneri) eklenir.
    expect(sessionReducer(st, { kind: "event", event: evt("session.task_started", { proposal_id: "z", run_id: "r9" }, 5) })).toBe(st);
    st = sessionReducer(st, {
      kind: "event",
      event: evt("session.task_started", { proposal_id: "m-1", turn_id: "u1", source: "manual", run_id: "r2", project_id: "p1", title: "Elle" }, 6),
    });
    expect(st.tasks.find((x) => x.proposal_id === "m-1")).toMatchObject({ source: "manual", turn_id: "u1", run_id: "r2" });
  });

  it("POST yanıtı (taskStarted) olay gelmeden kartı koşuya bağlar; sonraki snapshot run_id'yi ezmez", () => {
    let st = baseState(session(), [proposal()]);
    st = sessionReducer(st, { kind: "taskStarted", task: { proposal_id: "p-1", run_id: "r1", title: "x" }, now: "2026-12-17T11:00:00Z" });
    expect(st.tasks[0]).toMatchObject({ run_id: "r1", source: "model", turn_id: "a1" });
    st = sessionReducer(st, {
      kind: "snapshot",
      snapshot: { session: session(), turns, ledger: null, last_seq: 3, in_flight: null, critiques: [], tasks: [proposal()] },
    });
    expect(st.tasks[0]!.run_id).toBe("r1");
  });
});

describe("TaskCard (sohbet içinde)", () => {
  it("aios-task bloğu ham kod değil kart olarak çizilir; veri öneriden gelir; 'Görevi başlat' proposal_id ile POST ister", async () => {
    const p = props({ state: baseState(session(), [proposal()]) });
    render(<Harness {...p} />);
    const card = screen.getByTestId("task-card-p-1");
    expect(card).toHaveTextContent("Görev önerisi");
    expect(card).toHaveTextContent("Giriş testini düzelt");
    expect(screen.getByTestId("turn-1")).not.toHaveTextContent("aios-task");
    expect(within(screen.getByTestId("turn-1")).queryByTestId("code-block")).toBeNull();
    // Kart yalnız bir kez (metindeki blok yerinde) çizilir.
    expect(screen.getAllByTestId("task-card-p-1")).toHaveLength(1);
    fireEvent.click(within(card).getByRole("button", { name: "Görevi başlat" }));
    await waitFor(() => expect(p.onStartTask).toHaveBeenCalledWith({ proposal_id: "p-1" }));
  });

  it("başlatma hatası koda göre anlaşılır iletiyle kartta görünür", async () => {
    const onStartTask = vi.fn(async () => {
      throw new ApiRequestError(409, "task_already_started", "task already started");
    });
    render(<Harness {...props({ state: baseState(session(), [proposal()]), onStartTask })} />);
    fireEvent.click(screen.getByRole("button", { name: "Görevi başlat" }));
    expect(await within(screen.getByTestId("task-card-p-1")).findByRole("alert")).toHaveTextContent("Bu görev zaten başlatıldı.");
    // Bilinmeyen kod genel hata metnine düşer.
    onStartTask.mockImplementationOnce(async () => {
      throw new ApiRequestError(500, "boom", "patladı");
    });
    fireEvent.click(screen.getByRole("button", { name: "Görevi başlat" }));
    expect(await within(screen.getByTestId("task-card-p-1")).findByRole("alert")).toHaveTextContent("patladı [boom]");
  });

  it("proje yoksa başlat düğmesi devre dışı ve açıklama görünür", () => {
    const st = baseState(session({ project_id: null }), [proposal()]);
    render(<Harness {...props({ state: st })} />);
    expect(screen.getByRole("button", { name: "Görevi başlat" })).toBeDisabled();
    expect(screen.getByTestId("task-blocked")).toHaveTextContent("Görev için proje gerekir");
  });

  it("Yoksay yalnız UI durumudur (localStorage), Geri al kartı geri getirir; sunucuya istek gitmez", () => {
    const p = props({ state: baseState(session(), [proposal()]) });
    const { unmount } = render(<Harness {...p} />);
    fireEvent.click(screen.getByRole("button", { name: "Yoksay" }));
    expect(screen.getByTestId("task-card-p-1-dismissed")).toHaveTextContent("Öneri yoksayıldı: Giriş testini düzelt");
    expect(JSON.parse(localStorage.getItem("aios.chat.dismissedTasks")!)).toEqual(["p-1"]);
    expect(p.onStartTask).not.toHaveBeenCalled();
    unmount();
    resetDismissedCache();
    render(<Harness {...p} />);
    expect(screen.getByTestId("task-card-p-1-dismissed")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Geri al" }));
    expect(screen.getByRole("button", { name: "Görevi başlat" })).toBeInTheDocument();
  });

  it("başlatılmış görev koşu durumunu ve 'Koşuyu aç'ı gösterir", () => {
    const p = props({ state: baseState(session(), [proposal({ run_id: "r1" })]), runStates: { r1: "PLANNING" } });
    render(<Harness {...p} />);
    const card = screen.getByTestId("task-card-p-1");
    expect(within(card).getByTestId("task-run-state")).toHaveTextContent("Planlanıyor");
    expect(within(card).queryByRole("button", { name: "Görevi başlat" })).toBeNull();
    fireEvent.click(within(card).getByRole("button", { name: "Koşuyu aç" }));
    expect(p.onOpenRun).toHaveBeenCalledWith("r1");
  });

  it("otomatik başlamış görev: 'Görev başlatıldı' + koşu durumu; koşu sürerken iptal, bitince iptal yok (ADR-013)", async () => {
    const onCancelRun = vi.fn(async () => {});
    const st = baseState(session(), [proposal({ run_id: "r1" })]);
    const { rerender } = render(<Harness {...props({ state: st, runStates: { r1: "PLANNING" }, onCancelRun })} />);
    const card = screen.getByTestId("task-card-p-1");
    expect(card).toHaveTextContent("Görev başlatıldı");
    expect(within(card).queryByRole("button", { name: "Görevi başlat" })).toBeNull();
    fireEvent.click(within(card).getByTestId("task-cancel-run"));
    await waitFor(() => expect(onCancelRun).toHaveBeenCalledWith("r1"));
    rerender(<Harness {...props({ state: st, runStates: { r1: "COMPLETED" }, onCancelRun })} />);
    expect(screen.queryByTestId("task-cancel-run")).toBeNull();
    rerender(<Harness {...props({ state: st, runStates: { r1: "unknown" }, onCancelRun })} />);
    expect(screen.queryByTestId("task-cancel-run")).toBeNull();
  });

  it("başlatma hatası ve atlanma nedeni anlık görüntüden (sayfa yenilenince) görünür", () => {
    const failed = baseState(session(), [proposal({ start_error: "build_start_failed" })]);
    const { unmount } = render(<Harness {...props({ state: failed })} />);
    expect(screen.getByTestId("task-start-failed")).toHaveTextContent("Build koşusu başlatılamadı");
    unmount();
    const skipped = baseState(session(), [proposal({ skip_reason: "auto_limit" })]);
    render(<Harness {...props({ state: skipped })} />);
    expect(screen.getByTestId("task-auto-skipped")).toHaveTextContent("otomatik görev sınırına ulaşıldı");
    expect(screen.getByRole("button", { name: "Görevi başlat" })).toBeEnabled();
  });

  it("session.task_auto_skipped olayı kartta nedeni gösterir; task_started siler", () => {
    let st = baseState(session(), [proposal()]);
    st = sessionReducer(st, { kind: "event", event: evt("session.task_auto_skipped", { proposal_id: "p-1", turn_id: "a1", reason: "task_running" }, 4) });
    expect(st.tasks[0]?.skip_reason).toBe("task_running");
    st = sessionReducer(st, {
      kind: "event",
      event: evt("session.task_started", { proposal_id: "p-1", turn_id: "a1", source: "model", run_id: "r1", project_id: "p1", title: "T" }, 5),
    });
    expect(st.tasks[0]?.skip_reason).toBeNull();
  });

  it("iptal başarılı olunca düğme 'İptal ediliyor' durumunda kalır", async () => {
    const onCancelRun = vi.fn(async () => {});
    render(<Harness {...props({ state: baseState(session(), [proposal({ run_id: "r1" })]), runStates: { r1: "PLANNING" }, onCancelRun })} />);
    fireEvent.click(screen.getByTestId("task-cancel-run"));
    await waitFor(() => expect(onCancelRun).toHaveBeenCalled());
    expect(screen.getByTestId("task-cancel-run")).toBeDisabled();
    expect(screen.getByTestId("task-cancel-run")).toHaveTextContent("İptal ediliyor");
  });

  it("iptal hatası kartta görünür", async () => {
    const onCancelRun = vi.fn(async () => {
      throw new Error("iptal edilemedi");
    });
    render(<Harness {...props({ state: baseState(session(), [proposal({ run_id: "r1" })]), runStates: { r1: "PLANNING" }, onCancelRun })} />);
    fireEvent.click(screen.getByTestId("task-cancel-run"));
    expect(await screen.findByText("iptal edilemedi")).toBeInTheDocument();
  });

  it("session.task_start_failed: kartta hata kodu iletisi + 'Yeniden dene'; sonra task_started hatayı siler", () => {
    let st = baseState(session(), [proposal()]);
    st = sessionReducer(st, { kind: "event", event: evt("session.task_start_failed", { proposal_id: "p-1", turn_id: "a1", code: "build_start_failed" }, 4) });
    const { unmount } = render(<Harness {...props({ state: st })} />);
    expect(screen.getByTestId("task-start-failed")).toHaveTextContent("Otomatik başlatma başarısız: Build koşusu başlatılamadı");
    expect(screen.getByRole("button", { name: "Yeniden dene" })).toBeInTheDocument();
    unmount();
    st = sessionReducer(st, {
      kind: "event",
      event: evt("session.task_started", { proposal_id: "p-1", turn_id: "a1", source: "model", run_id: "r1", project_id: "p1", title: "T" }, 5),
    });
    expect(st.tasks[0]?.start_error).toBeNull();
    render(<Harness {...props({ state: st })} />);
    expect(screen.queryByTestId("task-start-failed")).toBeNull();
  });

  it("öneri henüz gelmediyse blok başlıkla yer tutucu kart olur; akış sürerken 'hazırlanıyor'", () => {
    render(<Harness {...props()} />);
    expect(screen.getByTestId("task-card-pending")).toHaveTextContent("Giriş testini düzelt");
    expect(screen.queryByRole("button", { name: "Görevi başlat" })).toBeNull();
  });
});

describe("Sohbet düzeni (ADR-013 D5)", () => {
  it("yazma alanı akış kaydırma alanının DIŞINDA, panelin sonunda (altta sabit)", () => {
    render(<Harness {...props({ state: baseState(session(), [proposal({ run_id: "r1" })]) })} />);
    const panel = screen.getByTestId("chat-panel");
    const scroll = within(panel).getByTestId("chat-scroll");
    const box = within(panel).getByLabelText("Mesaj");
    expect(scroll.contains(box)).toBe(false);
    expect(scroll.contains(screen.getByTestId("turns"))).toBe(true);
    expect(panel.lastElementChild!.contains(box)).toBe(true);
    expect(panel.className).toContain("flex-col");
    expect(scroll.className).toContain("overflow-y-auto");
  });

  it("'Görev olarak gönder' düğmesi yoktur", () => {
    render(<Harness {...props()} />);
    expect(screen.queryByTestId("send-as-task")).toBeNull();
    expect(screen.queryByRole("button", { name: /Görev olarak gönder/ })).toBeNull();
  });
});

describe("Mesaj eylemleri", () => {
  it("kopyala düğmesi ileti metnini panoya yazar", async () => {
    const writeText = vi.fn(async () => {});
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    render(<Harness {...props()} />);
    fireEvent.click(within(screen.getByTestId("turn-actions-0")).getByRole("button", { name: "İletiyi kopyala" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("Testi düzeltir misin?"));
    expect(await within(screen.getByTestId("turn-actions-0")).findByText("Kopyalandı")).toBeInTheDocument();
  });

  it("kod bloğu kendi kopyala düğmesiyle çizilir", () => {
    const st = baseState();
    const withCode = { ...st, turns: [...st.turns, { ...turns[1]!, turn_id: "a2", idx: 2, content: "```sh\nnpm test\n```" } as ChatTurn] };
    render(<Harness {...props({ state: withCode })} />);
    const block = within(screen.getByTestId("turn-2")).getByTestId("code-block");
    expect(block).toHaveTextContent("npm test");
    expect(within(block).getByRole("button", { name: "Kodu kopyala" })).toBeInTheDocument();
  });

  it("kullanıcı iletisinde 'Görev olarak başlat' turn_id ile ister; proje yoksa devre dışı ve açıklamalı", async () => {
    const p = props();
    const { unmount } = render(<Harness {...p} />);
    const btn = within(screen.getByTestId("turn-actions-0")).getByRole("button", { name: "Görev olarak başlat" });
    fireEvent.click(btn);
    await waitFor(() => expect(p.onStartTask).toHaveBeenCalledWith({ turn_id: "u1" }));
    // Asistan iletisinde bu eylem yoktur.
    expect(within(screen.getByTestId("turn-actions-1")).queryByRole("button", { name: /Görev olarak/ })).toBeNull();
    unmount();
    render(<Harness {...props({ state: baseState(session({ project_id: null })) })} />);
    const off = within(screen.getByTestId("turn-actions-0")).getByRole("button", { name: /Görev olarak başlat/ });
    expect(off).toBeDisabled();
    expect(off).toHaveAttribute("title", expect.stringContaining("Görev için proje gerekir"));
  });

  it("elle görev hatası iletinin altında anlaşılır iletiyle görünür; başlatılmış elle görev kart olur", async () => {
    const onStartTask = vi.fn(async () => {
      throw new ApiRequestError(409, "project_required", "x");
    });
    const { unmount } = render(<Harness {...props({ onStartTask })} />);
    fireEvent.click(within(screen.getByTestId("turn-actions-0")).getByRole("button", { name: "Görev olarak başlat" }));
    expect(await screen.findByTestId("turn-task-error")).toHaveTextContent("Bu sohbet projeye bağlı değil");
    unmount();
    const manual = proposal({ proposal_id: "m-1", turn_id: "u1", source: "manual", run_id: "r5", title: "Testi düzelt" });
    render(<Harness {...props({ state: baseState(session(), [manual]) })} />);
    expect(screen.getByTestId("task-card-m-1")).toHaveTextContent("Görev");
    expect(within(screen.getByTestId("turn-actions-0")).queryByRole("button", { name: "Görev olarak başlat" })).toBeNull();
  });

  it("başarısız turda 'Yeniden dene' önceki kullanıcı iletisini yeniden gönderir", async () => {
    let st = baseState();
    st = sessionReducer(st, { kind: "event", event: evt("session.turn_failed", { turn_id: "a3", idx: 3, error_kind: "timeout", interrupted: false }, 9) });
    const onSend = vi.fn(async () => true);
    render(<Harness {...props({ state: st, onSend })} />);
    fireEvent.click(within(screen.getByTestId("turn-failure")).getByRole("button", { name: "Yeniden dene" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("Testi düzeltir misin?"));
  });

  it("context_truncated uyarısı bant değil ince bilgi satırıdır", () => {
    const st = sessionReducer(baseState(), {
      kind: "event",
      event: evt("session.limit_warning", { code: "context_truncated", message: "m", dropped_turns: 3, window_turns: 12 }, 9),
    });
    render(<Harness {...props({ state: st })} />);
    expect(screen.getByTestId("context-truncated")).toHaveTextContent("3 eski tur modelin bağlamından düştü (pencere: 12 tur)");
    expect(screen.queryByTestId("warning-context_truncated")).toBeNull();
  });

  it("Claude dışı model + proje bağlıyken gizli dosya uyarısı görünür; proje çipi yoktur", () => {
    const codex = session({ active_provider: "codex", active_model: "gpt5", active_family: "openai" });
    render(<Harness {...props({ state: baseState(codex) })} />);
    expect(screen.queryByTestId("project-chip")).toBeNull();
    expect(screen.getByTestId("secret-warning")).toHaveTextContent("gizli dosya koruması yalnız Claude'da tam");
  });

  it("Claude ailesinde uyarı yoktur", () => {
    render(<Harness {...props()} />);
    expect(screen.queryByTestId("secret-warning")).toBeNull();
  });
});

class FakeSocket implements WsLike {
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  constructor(readonly url: string) {}
  close() {}
  push(o: unknown) {
    this.onmessage?.({ data: JSON.stringify(o) } as MessageEvent);
  }
}

function Env({ client, children }: { client: ApiClient; children: ReactNode }) {
  return (
    <ApiContext.Provider value={client}>
      <CommandRegistryContext.Provider value={new CommandRegistry()}>
        <ProjectsContext.Provider value={{ projects: [{ id: "p1", name: "demo", path: "/d", added_at: "x" } as ProjectInfo], loaded: true, error: null }}>
          <ShellProvider>{children}</ShellProvider>
        </ProjectsContext.Provider>
      </CommandRegistryContext.Provider>
    </ApiContext.Provider>
  );
}

describe("Sohbetten görev akışı (SessionScreen)", () => {
  it("olay → kart; başlat → POST /tasks; koşu durumu snapshot'tan sonra /ws/events ile canlı; 'Koşuyu aç' projeyle", async () => {
    const calls: { method: string; url: string; body: unknown }[] = [];
    const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
      const u = String(url);
      const method = init?.method ?? "GET";
      calls.push({ method, url: u, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (u.includes("/api/sessions/s1/snapshot"))
        return json(200, { session: session(), turns, ledger: null, last_seq: 3, in_flight: null, critiques: [], tasks: [] });
      if (u.endsWith("/api/sessions/s1/tasks") && method === "POST") return json(201, { run_id: "r1", proposal_id: "p-1", title: "Giriş testini düzelt" });
      if (u.endsWith("/api/runs/r1/snapshot")) return json(200, { run_id: "r1", state: "PLANNING", request: "x", tasks: [] });
      return json(200, []);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    const sessionSockets: FakeSocket[] = [];
    const eventSockets: FakeSocket[] = [];
    const onOpenRun = vi.fn();
    render(
      <Env client={client}>
        <SessionScreen
          selected="s1"
          onSelect={() => {}}
          onOpenRun={onOpenRun}
          createSocket={(url) => {
            const s = new FakeSocket(url);
            sessionSockets.push(s);
            return s;
          }}
          createEventsSocket={(url) => {
            const s = new FakeSocket(url);
            eventSockets.push(s);
            return s;
          }}
        />
      </Env>,
    );
    await waitFor(() => expect(sessionSockets).toHaveLength(1));
    // Öneri gelmeden: yer tutucu kart; olay gelince gerçek kart.
    expect(await screen.findByTestId("task-card-pending")).toBeInTheDocument();
    act(() =>
      sessionSockets[0]!.push({
        session_id: "s1", type: "session.task_proposed", seq: 4, ts: "x",
        payload: { proposal_id: "p-1", turn_id: "a1", title: "Giriş testini düzelt", request: "R" },
      }),
    );
    const card = await screen.findByTestId("task-card-p-1");
    expect(eventSockets).toHaveLength(0); // izlenecek koşu yokken /ws/events açılmaz
    fireEvent.click(within(card).getByRole("button", { name: "Görevi başlat" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.url.endsWith("/tasks"))?.body).toEqual({ proposal_id: "p-1" }));
    await waitFor(() => expect(eventSockets).toHaveLength(1));
    const u = new URL(eventSockets[0]!.url);
    expect(u.pathname).toBe("/ws/events");
    expect(u.searchParams.get("types")).toContain("run.state_changed");
    // Anlık görüntü hello'dan SONRA alınır (boşluk koruması; P2-F m3).
    expect(calls.some((c) => c.url.endsWith("/api/runs/r1/snapshot"))).toBe(false);
    act(() => eventSockets[0]!.push({ type: "hello", last_seq: 10 }));
    expect(await within(card).findByText("Planlanıyor")).toBeInTheDocument();
    act(() => {
      eventSockets[0]!.push({ seq_id: 11, run_id: "other", event_type: "run.state_changed", payload: { to: "ABORTED" }, ts: "x" });
      eventSockets[0]!.push({ seq_id: 12, run_id: "r1", event_type: "run.state_changed", payload: { from: "PLANNING", to: "AWAITING_PLAN_APPROVAL" }, ts: "x" });
    });
    expect(await within(card).findByText("Plan onayı bekliyor")).toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Koşuyu aç" }));
    expect(onOpenRun).toHaveBeenCalledWith("r1", "p1");
  });
});

describe("TaskCard (en)", () => {
  useEnglish();
  it("İngilizce çizilir", () => {
    render(<Harness {...props({ state: baseState(session(), [proposal()]) })} />);
    expect(screen.getByRole("button", { name: "Start task" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Dismiss" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start as task" })).toBeInTheDocument();
    // Görev/ileti içeriği Türkçe olabilir (kullanıcı verisi).
    expectEnglishUi(document.body, ["Testi düzeltir misin?", "Şunu yapalım:", "Giriş testini düzelt", "login.test.ts dosyasındaki beklenen değeri güncelle."]);
  });
});

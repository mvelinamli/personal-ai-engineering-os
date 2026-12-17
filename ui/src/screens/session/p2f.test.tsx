// P2-F FixPacket testleri: görev olarak gönder (M2), taşıma/hata kalıcılığı (m1), varsayılan model ve
// aile uyarısı (m2), koşu durumu akışı (m3), akış sürerken model seçici (m4), task_starting (m5),
// yeniden adlandırma (m6), model değişimi hatası ve küçük erişilebilirlik düzeltmeleri.
import { useState, type ReactNode } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import { INITIAL_SESSION_STATE, sessionReducer } from "../../api/sessionWs";
import type { ChatTurn, ModelCatalog, ProjectInfo, Session, SessionTask } from "../../api/types";
import type { WsLike } from "../../api/ws";
import { CommandRegistry, CommandRegistryContext } from "../../commands/registry";
import { ApiContext } from "../../hooks";
import { ProjectsContext } from "../../layout/projects";
import { initialShellState, ShellProvider } from "../../layout/shellState";
import { useEnglish } from "../../test/en";
import { ChatPanel, type ChatPanelProps } from "./ChatPanel";
import { resetDismissedCache } from "./chatPrefs";
import { ModelPicker } from "./ModelPicker";
import { SessionMenu } from "./SessionMenu";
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

const CATALOG: ModelCatalog = {
  providers: [
    {
      provider: "claude", driver: "claude_code_cli", family: "anthropic", kind: "subscription", health: "ok",
      capabilities: { read_project: true, stream: true, json_schema: true },
      models: [
        { alias: "opus", model_id: "claude-opus-4", label: "Opus 4", source: "config", default: false },
        { alias: "sonnet", model_id: "claude-sonnet-4", label: "Sonnet 4", source: "config", default: false },
      ],
      error: null,
    },
    {
      provider: "codex", driver: "openai_codex_cli", family: "openai", kind: "subscription", health: "ok",
      capabilities: { read_project: true, stream: false, json_schema: true },
      models: [{ alias: "gpt5", model_id: "gpt-5", label: "GPT-5", source: "config", default: true }],
      error: null,
    },
  ],
};

const PROJECT = { id: "p1", name: "demo", path: "/d", added_at: "x" } as ProjectInfo;

class FakeSocket implements WsLike {
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  closed: number[] = [];
  constructor(readonly url: string) {}
  close(code?: number) {
    this.closed.push(code ?? -1);
  }
  push(o: unknown) {
    this.onmessage?.({ data: JSON.stringify(o) } as MessageEvent);
  }
}

type Call = { method: string; url: string; body: unknown };
type Route = (u: string, method: string, body: unknown) => Response | undefined;

function makeClient(route: Route, calls: Call[]) {
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, url: u, body });
    return route(u, method, body) ?? json(200, []);
  });
  return new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
}

function Env({
  client,
  children,
  activeProjectId = null,
  registry,
}: {
  client: ApiClient;
  children: ReactNode;
  activeProjectId?: string | null;
  registry?: CommandRegistry;
}) {
  const [reg] = useState(() => registry ?? new CommandRegistry());
  return (
    <ApiContext.Provider value={client}>
      <CommandRegistryContext.Provider value={reg}>
        <ProjectsContext.Provider value={{ projects: [PROJECT], loaded: true, error: null }}>
          <ShellProvider initial={{ activeProjectId }}>{children}</ShellProvider>
        </ProjectsContext.Provider>
      </CommandRegistryContext.Provider>
    </ApiContext.Provider>
  );
}

/** Seçimi kendi tutan SessionScreen sarmalayıcısı (yeni sohbet ↔ oturum gidiş-dönüşü için). */
function Screen({
  initial = null,
  onSelectSpy,
  sockets,
  eventSockets,
}: {
  initial?: string | null;
  onSelectSpy?: (id: string | null) => void;
  sockets?: FakeSocket[];
  eventSockets?: FakeSocket[];
}) {
  const [sel, setSel] = useState<string | null>(initial);
  return (
    <>
      <button type="button" onClick={() => setSel(null)}>
        test-yeni
      </button>
      <button type="button" onClick={() => setSel("n2")}>
        test-n2
      </button>
      <SessionScreen
        selected={sel}
        onSelect={(id) => {
          onSelectSpy?.(id);
          setSel(id);
        }}
        onOpenRun={() => {}}
        createSocket={(url) => {
          const s = new FakeSocket(url);
          sockets?.push(s);
          return s;
        }}
        createEventsSocket={(url) => {
          const s = new FakeSocket(url);
          eventSockets?.push(s);
          return s;
        }}
      />
    </>
  );
}

const snapshot = (s: Session, extra: { turns?: ChatTurn[]; tasks?: SessionTask[]; in_flight?: unknown } = {}) =>
  json(200, {
    session: s,
    turns: extra.turns ?? [],
    ledger: null,
    last_seq: 1,
    in_flight: extra.in_flight ?? null,
    critiques: [],
    tasks: extra.tasks ?? [],
  });

afterEach(() => {
  localStorage.clear();
  resetDismissedCache();
});

const box = () => screen.getByLabelText("Mesaj") as HTMLTextAreaElement;
const taskBtn = () => screen.getByTestId("send-as-task");

describe("M2: Görev olarak gönder", () => {
  function setupSession(tasksResp: () => Response, sess = session()) {
    const calls: Call[] = [];
    const client = makeClient((u, method) => {
      if (u.includes("/api/sessions/s1/snapshot")) return snapshot(sess);
      if (u.endsWith("/api/sessions/s1/tasks") && method === "POST") return tasksResp();
      if (u.endsWith("/api/models")) return json(200, CATALOG);
      return undefined;
    }, calls);
    render(
      <Env client={client}>
        <Screen initial="s1" />
      </Env>,
    );
    return calls;
  }

  it("proje bağlıyken POST /tasks {request} (model turu yok); başarıda metin temizlenir ve kart akışta görünür", async () => {
    const calls = setupSession(() => json(201, { run_id: "r9", proposal_id: "p-9", title: "Önbelleği ekle" }));
    await screen.findByLabelText("Mesaj");
    expect(taskBtn()).toBeDisabled(); // metin yokken
    fireEvent.change(box(), { target: { value: "  Önbelleği ekle\nayrıntı  " } });
    expect(taskBtn()).toHaveAccessibleName("Görev olarak gönder");
    fireEvent.click(taskBtn());
    await waitFor(() => expect(box().value).toBe(""));
    const post = calls.find((c) => c.method === "POST" && c.url.endsWith("/tasks"))!;
    expect(post.body).toEqual({ request: "Önbelleği ekle\nayrıntı" });
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/turns"))).toBe(false);
    const card = await screen.findByTestId("task-card-p-9");
    expect(card).toHaveTextContent("Önbelleği ekle");
  });

  it("Shift+Cmd+Enter (ve Ctrl+Shift+Enter) görev olarak gönderir; düz Cmd+Enter iletir", async () => {
    const calls = setupSession(() => json(201, { run_id: "r9", proposal_id: "p-9", title: "x" }));
    await screen.findByLabelText("Mesaj");
    fireEvent.change(box(), { target: { value: "görev" } });
    fireEvent.keyDown(box(), { key: "Enter", metaKey: true, shiftKey: true });
    await waitFor(() => expect(calls.filter((c) => c.method === "POST" && c.url.endsWith("/tasks"))).toHaveLength(1));
    await waitFor(() => expect(box().value).toBe(""));
    fireEvent.change(box(), { target: { value: "ikinci" } });
    fireEvent.keyDown(box(), { key: "Enter", ctrlKey: true, shiftKey: true });
    await waitFor(() => expect(calls.filter((c) => c.method === "POST" && c.url.endsWith("/tasks"))).toHaveLength(2));
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/turns"))).toBe(false);
  });

  it("hata (413 task_too_large) anlaşılır iletiyle görünür; metin korunur", async () => {
    setupSession(() => json(413, { code: "task_too_large", message: "too large" }));
    await screen.findByLabelText("Mesaj");
    fireEvent.change(box(), { target: { value: "uzun görev" } });
    fireEvent.click(taskBtn());
    expect(await screen.findByText("Görev çok uzun (20.000 karakteri aşıyor).")).toBeInTheDocument();
    expect(box().value).toBe("uzun görev");
  });

  it("proje yoksa düğme devre dışı ve nedeni açıklanır", async () => {
    setupSession(() => json(500, {}), session({ project_id: null }));
    await screen.findByLabelText("Mesaj");
    fireEvent.change(box(), { target: { value: "görev" } });
    expect(taskBtn()).toBeDisabled();
    expect(taskBtn()).toHaveTextContent("Görev olarak gönder (Görev için proje gerekir");
    expect(taskBtn()).toHaveAttribute("title", expect.stringMatching(/proje/i));
  });

  it("yeni sohbette: önce createSession, sonra POST /tasks; oturum seçilir; tur gönderilmez", async () => {
    const calls: Call[] = [];
    const client = makeClient((u, method) => {
      if (u.endsWith("/api/sessions") && method === "POST") return json(201, session({ session_id: "n2" }));
      if (u.endsWith("/api/sessions/n2/tasks") && method === "POST") return json(201, { run_id: "r1", proposal_id: "p-1", title: "x" });
      if (u.includes("/api/sessions/n2/snapshot")) return snapshot(session({ session_id: "n2" }));
      return undefined;
    }, calls);
    const onSel = vi.fn();
    render(
      <Env client={client} activeProjectId="p1">
        <Screen onSelectSpy={onSel} />
      </Env>,
    );
    const panel = await screen.findByTestId("new-chat");
    fireEvent.change(within(panel).getByLabelText("Mesaj"), { target: { value: "Testleri ekle" } });
    fireEvent.click(within(panel).getByTestId("send-as-task"));
    await waitFor(() => expect(onSel).toHaveBeenCalledWith("n2"));
    const order = calls.filter((c) => c.method === "POST").map((c) => c.url.replace("http://x", ""));
    expect(order).toEqual(["/api/sessions", "/api/sessions/n2/tasks"]);
    expect(calls.find((c) => c.url.endsWith("/n2/tasks"))!.body).toEqual({ request: "Testleri ekle" });
  });

  it("yeni sohbette proje yoksa devre dışı", async () => {
    const client = makeClient(() => undefined, []);
    render(
      <Env client={client}>
        <Screen />
      </Env>,
    );
    const panel = await screen.findByTestId("new-chat");
    fireEvent.change(within(panel).getByLabelText("Mesaj"), { target: { value: "x" } });
    expect(within(panel).getByTestId("send-as-task")).toBeDisabled();
  });
});

describe("m1: yeni sohbet taşıma/hata kalıcılığı", () => {
  it("sendTurn hatası: metin ve hata oturumda görünür; geri dönüşte yinelenmez; başarılı gönderim hatayı temizler", async () => {
    let fail = true;
    const client = makeClient((u, method) => {
      if (u.endsWith("/api/sessions") && method === "POST") return json(201, session({ session_id: "n2", project_id: null }));
      if (u.endsWith("/api/sessions/n2/turns") && method === "POST")
        return fail
          ? json(500, { code: "x", message: "kapalı" })
          : json(202, { session_id: "n2", user_turn_id: "u1", user_idx: 0, assistant_turn_id: "a1" });
      if (u.includes("/api/sessions/n2/snapshot")) return snapshot(session({ session_id: "n2", project_id: null }));
      return undefined;
    }, []);
    render(
      <Env client={client}>
        <Screen />
      </Env>,
    );
    fireEvent.change(within(await screen.findByTestId("new-chat")).getByLabelText("Mesaj"), { target: { value: "selam" } });
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    await screen.findByTestId("session-header");
    await waitFor(() => expect(box().value).toBe("selam"));
    expect(screen.getAllByText(/kapalı/).length).toBeGreaterThan(0);
    // Yeni sohbete geç ve geri dön: eski metin/hata yok.
    fireEvent.click(screen.getByRole("button", { name: "test-yeni" }));
    await screen.findByTestId("new-chat");
    fireEvent.click(screen.getByRole("button", { name: "test-n2" }));
    await screen.findByTestId("session-header");
    expect(box().value).toBe("");
    expect(screen.queryByText(/kapalı/)).toBeNull();
  });

  it("taşınan hata ilk başarılı gönderimde temizlenir", async () => {
    let fail = true;
    const client = makeClient((u, method) => {
      if (u.endsWith("/api/sessions") && method === "POST") return json(201, session({ session_id: "n2", project_id: null }));
      if (u.endsWith("/api/sessions/n2/turns") && method === "POST") {
        if (fail) {
          fail = false;
          return json(500, { code: "x", message: "kapalı" });
        }
        return json(202, { session_id: "n2", user_turn_id: "u1", user_idx: 0, assistant_turn_id: "a1" });
      }
      if (u.includes("/api/sessions/n2/snapshot")) return snapshot(session({ session_id: "n2", project_id: null }));
      return undefined;
    }, []);
    render(
      <Env client={client}>
        <Screen />
      </Env>,
    );
    fireEvent.change(within(await screen.findByTestId("new-chat")).getByLabelText("Mesaj"), { target: { value: "selam" } });
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    await screen.findByTestId("session-header");
    await waitFor(() => expect(screen.getAllByText(/kapalı/).length).toBeGreaterThan(0));
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    await waitFor(() => expect(screen.queryByText(/kapalı/)).toBeNull());
  });

  it("createSession hatası: metin ve hata yeni sohbette kalır; başarılı denemeden sonra geri dönüşte yinelenmez", async () => {
    let fail = true;
    const client = makeClient((u, method) => {
      if (u.endsWith("/api/sessions") && method === "POST") {
        if (fail) {
          fail = false;
          return json(500, { code: "x", message: "oluşturulamadı" });
        }
        return json(201, session({ session_id: "n2", project_id: null }));
      }
      if (u.endsWith("/api/sessions/n2/turns") && method === "POST")
        return json(202, { session_id: "n2", user_turn_id: "u1", user_idx: 0, assistant_turn_id: "a1" });
      if (u.includes("/api/sessions/n2/snapshot")) return snapshot(session({ session_id: "n2", project_id: null }));
      return undefined;
    }, []);
    render(
      <Env client={client}>
        <Screen />
      </Env>,
    );
    const panel = await screen.findByTestId("new-chat");
    fireEvent.change(within(panel).getByLabelText("Mesaj"), { target: { value: "selam" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Gönder" }));
    expect(await within(panel).findByText(/oluşturulamadı/)).toBeInTheDocument();
    expect((within(panel).getByLabelText("Mesaj") as HTMLTextAreaElement).value).toBe("selam");
    fireEvent.click(within(panel).getByRole("button", { name: "Gönder" }));
    await screen.findByTestId("session-header");
    expect(box().value).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "test-yeni" }));
    const again = await screen.findByTestId("new-chat");
    expect((within(again).getByLabelText("Mesaj") as HTMLTextAreaElement).value).toBe("");
    expect(screen.queryByText(/oluşturulamadı/)).toBeNull();
  });

  it("NewChat: gönderim sürerken yazma alanı salt okunur", async () => {
    let release!: () => void;
    const client = makeClient((u, method) => {
      if (u.endsWith("/api/sessions") && method === "POST") return undefined;
      return undefined;
    }, []);
    // createSession'ı askıda tut.
    const orig = client.createSession;
    client.createSession = (b) =>
      new Promise((res) => {
        release = () => void orig(b).then(res);
      });
    render(
      <Env client={client}>
        <Screen />
      </Env>,
    );
    const panel = await screen.findByTestId("new-chat");
    const ta = within(panel).getByLabelText("Mesaj") as HTMLTextAreaElement;
    fireEvent.change(ta, { target: { value: "selam" } });
    expect(ta.readOnly).toBe(false);
    fireEvent.click(within(panel).getByRole("button", { name: "Gönder" }));
    await waitFor(() => expect(ta.readOnly).toBe(true));
    act(() => release());
  });
});

describe("m2: varsayılan model ve aile uyarısı", () => {
  function renderNew(catalogResp: Response) {
    const client = makeClient((u) => (u.endsWith("/api/models") ? catalogResp : undefined), []);
    render(
      <Env client={client} activeProjectId="p1">
        <Screen />
      </Env>,
    );
    return screen.findByTestId("new-chat");
  }

  it("seçim yokken katalogdaki default (Claude dışı) seçicide görünür ve gizli dosya uyarısı çıkar", async () => {
    const panel = await renderNew(json(200, CATALOG));
    expect(await within(panel).findByRole("button", { name: "Model: GPT-5" })).toBeInTheDocument();
    expect(within(panel).getByTestId("secret-warning")).toBeInTheDocument();
  });

  it("aile bilinmiyorsa (katalog alınamadı) ve okuma açıkken uyarı gösterilir; okuma kapanınca kalkar", async () => {
    const panel = await renderNew(json(500, { code: "x", message: "yok" }));
    expect(within(panel).getByTestId("secret-warning")).toBeInTheDocument();
    fireEvent.click(within(panel).getByTestId("project-chip"));
    expect(within(panel).queryByTestId("secret-warning")).toBeNull();
  });

  it("Claude default'ta uyarı yok", async () => {
    const claudeDefault: ModelCatalog = {
      providers: [{ ...CATALOG.providers![0]!, models: [{ ...CATALOG.providers![0]!.models![0]!, default: true }] }],
    };
    const panel = await renderNew(json(200, claudeDefault));
    await within(panel).findByRole("button", { name: "Model: Opus 4" });
    expect(within(panel).queryByTestId("secret-warning")).toBeNull();
  });
});

describe("m3: koşu durumu akışı", () => {
  const started = (id: string, run: string): SessionTask => ({
    proposal_id: id,
    session_id: "s1",
    turn_id: null,
    source: "manual",
    title: `Görev ${id}`,
    request: "x",
    run_id: run,
    created_at: "2026-12-17T10:00:00Z",
    started_at: "2026-12-17T10:00:00Z",
  });

  function setup(runSnapshot: (id: string) => Response) {
    const calls: Call[] = [];
    const client = makeClient((u) => {
      if (u.includes("/api/sessions/s1/snapshot")) return snapshot(session(), { tasks: [started("t1", "r1")] });
      const m = /\/api\/runs\/([^/]+)\/snapshot$/.exec(u);
      if (m) return runSnapshot(m[1]!);
      return undefined;
    }, calls);
    const sockets: FakeSocket[] = [];
    const eventSockets: FakeSocket[] = [];
    const view = render(
      <Env client={client}>
        <Screen initial="s1" sockets={sockets} eventSockets={eventSockets} />
      </Env>,
    );
    return { calls, sockets, eventSockets, ...view };
  }

  it("anlık görüntü hatasında 'bilinmiyor' (sonsuz yükleme yok); unmount'ta akış kapanır", async () => {
    const t = setup(() => json(500, { code: "x", message: "y" }));
    await waitFor(() => expect(t.eventSockets).toHaveLength(1));
    const card = await screen.findByTestId("task-card-t1");
    expect(within(card).getByTestId("task-run-state")).toHaveTextContent("Koşu başladı");
    act(() => t.eventSockets[0]!.push({ type: "hello", last_seq: 1 }));
    await waitFor(() => expect(within(card).getByTestId("task-run-state")).toHaveTextContent("Koşu durumu bilinmiyor"));
    // Sonraki olay düzeltir.
    act(() => t.eventSockets[0]!.push({ seq_id: 2, run_id: "r1", event_type: "run.state_changed", payload: { to: "PLANNING" }, ts: "x" }));
    expect(within(card).getByTestId("task-run-state")).toHaveTextContent("Planlanıyor");
    t.unmount();
    expect(t.eventSockets[0]!.closed.length).toBeGreaterThan(0);
  });

  it("yeni görev eklenince akış yeniden açılmaz; süzgeç güncellenir ve yeni koşunun durumu çekilir", async () => {
    const t = setup((id) => json(200, { run_id: id, state: id === "r1" ? "PLANNING" : "EXECUTING_TASKS", request: "x", tasks: [] }));
    await waitFor(() => expect(t.sockets).toHaveLength(1));
    await waitFor(() => expect(t.eventSockets).toHaveLength(1));
    act(() => t.eventSockets[0]!.push({ type: "hello", last_seq: 1 }));
    expect(await within(await screen.findByTestId("task-card-t1")).findByText("Planlanıyor")).toBeInTheDocument();
    act(() =>
      t.sockets[0]!.push({
        session_id: "s1", type: "session.task_started", seq: 2, ts: "x",
        payload: { proposal_id: "t2", run_id: "r2", title: "İkinci", source: "manual" },
      }),
    );
    const card2 = await screen.findByTestId("task-card-t2");
    await waitFor(() => expect(t.calls.some((c) => c.url.endsWith("/api/runs/r2/snapshot"))).toBe(true));
    expect(await within(card2).findByText("Görevler yürütülüyor")).toBeInTheDocument();
    expect(t.eventSockets).toHaveLength(1);
    // Yeni koşunun olayı aynı akıştan süzülür.
    act(() => t.eventSockets[0]!.push({ seq_id: 3, run_id: "r2", event_type: "run.completed", payload: {}, ts: "x" }));
    expect(await within(card2).findByText("Tamamlandı")).toBeInTheDocument();
  });

  it("anlık görüntü sürerken gelen olay, dönen (bayat) anlık görüntüyle ezilmez", async () => {
    const client = makeClient((u) => (u.includes("/api/sessions/s1/snapshot") ? snapshot(session(), { tasks: [started("t1", "r1")] }) : undefined), []);
    let resolve!: (v: unknown) => void;
    client.snapshot = () => new Promise((r) => (resolve = r)) as never;
    const ev: FakeSocket[] = [];
    render(
      <Env client={client}>
        <Screen initial="s1" eventSockets={ev} />
      </Env>,
    );
    await waitFor(() => expect(ev).toHaveLength(1));
    act(() => ev[0]!.push({ type: "hello", last_seq: 1 }));
    act(() => ev[0]!.push({ seq_id: 2, run_id: "r1", event_type: "run.state_changed", payload: { to: "EXECUTING_TASKS" }, ts: "x" }));
    const card = await screen.findByTestId("task-card-t1");
    expect(within(card).getByText("Görevler yürütülüyor")).toBeInTheDocument();
    await act(async () => {
      resolve({ run_id: "r1", state: "PLANNING", request: "x", tasks: [] });
      await Promise.resolve();
    });
    expect(within(card).getByText("Görevler yürütülüyor")).toBeInTheDocument();
  });
});

describe("m4: akış sürerken model seçici", () => {
  it("ChatPanel: yanıt akarken denetimli açılış (palet) listeyi açmaz", () => {
    const st = sessionReducer(INITIAL_SESSION_STATE, {
      kind: "snapshot",
      snapshot: { session: session(), turns: [], ledger: null, last_seq: 0, in_flight: { turn_id: "a1", text_so_far: "x", offset: 1 }, critiques: [] },
    });
    const onOpen = vi.fn();
    const props: ChatPanelProps = {
      session: session(),
      state: st,
      status: "open",
      busy: false,
      actionError: null,
      onSend: vi.fn(async () => true),
      onCancel: vi.fn(),
      onChangeModel: vi.fn(async () => true),
      onToggleAskTools: vi.fn(),
      onDismissWarning: vi.fn(),
      modelFormOpen: true,
      onModelFormOpen: onOpen,
      catalog: { data: CATALOG, loading: false, error: null },
    };
    render(
      <ShellProvider>
        <ChatPanel {...props} />
      </ShellProvider>,
    );
    expect(screen.queryByTestId("model-picker")).toBeNull();
    expect(onOpen).toHaveBeenCalledWith(false);
  });

  it("SessionScreen: 'Modeli değiştir' komutu tur uçuştayken yoktur", async () => {
    const registry = new CommandRegistry();
    const client = makeClient((u) => {
      if (u.includes("/api/sessions/s1/snapshot")) return snapshot(session(), { in_flight: { turn_id: "a1", text_so_far: "x", offset: 1 } });
      return undefined;
    }, []);
    render(
      <Env client={client} registry={registry}>
        <Screen initial="s1" />
      </Env>,
    );
    const ctx = { shell: initialShellState(), dispatch: vi.fn(), projects: [] };
    await waitFor(() => expect(registry.list(ctx).map((c) => c.title)).toContain("Oturumu sil"));
    expect(registry.list(ctx).map((c) => c.title)).not.toContain("Modeli değiştir");
  });
});

describe("m5 / m6 / model değişimi hatası (SessionScreen)", () => {
  function setup(route: Route) {
    const calls: Call[] = [];
    let title = "Sohbet";
    const client = makeClient((u, method, body) => {
      const r = route(u, method, body);
      if (r) return r;
      if (u.includes("/api/sessions/s1/snapshot")) return snapshot(session({ title }));
      if (u.endsWith("/api/models")) return json(200, CATALOG);
      if (u.endsWith("/api/sessions/s1") && method === "PATCH") {
        title = (body as { title: string }).title;
        return json(200, session({ title }));
      }
      if (u.includes("/api/sessions?")) return json(200, u.includes("status=active") ? [session({ title })] : []);
      return undefined;
    }, calls);
    render(
      <Env client={client}>
        <Screen initial="s1" />
      </Env>,
    );
    return calls;
  }
  const openMenu = async () => {
    fireEvent.click(await screen.findByRole("button", { name: "Diğer eylemler" }));
    return screen.getByRole("menu");
  };

  it("m5: DELETE 409 task_starting anlaşılır iletiyle görünür", async () => {
    setup((_u, method) => (method === "DELETE" ? json(409, { code: "task_starting", message: "busy" }) : undefined));
    fireEvent.click(within(await openMenu()).getByRole("menuitem", { name: "Oturumu sil" }));
    const dlg = await screen.findByRole("dialog", { name: "Oturumu sil" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Oturumu sil" }));
    expect(await screen.findByText("Bir görev başlatılıyor; birkaç saniye sonra yeniden deneyin.")).toBeInTheDocument();
  });

  it("m6: Yeniden adlandır: Enter PATCH {title} gönderir; başlık ve oturum listesi güncellenir; Esc iptal eder", async () => {
    const calls = setup(() => undefined);
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Oturum" })).toHaveTextContent("Sohbet"));
    // Esc iptal: istek yok.
    fireEvent.click(within(await openMenu()).getByRole("menuitem", { name: "Yeniden adlandır" }));
    let dlg = await screen.findByRole("dialog", { name: "Sohbeti yeniden adlandır" });
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls.some((c) => c.method === "PATCH")).toBe(false);
    fireEvent.click(within(await openMenu()).getByRole("menuitem", { name: "Yeniden adlandır" }));
    dlg = await screen.findByRole("dialog", { name: "Sohbeti yeniden adlandır" });
    const input = within(dlg).getByRole("textbox", { name: "Başlık" });
    await waitFor(() => expect(document.activeElement).toBe(input));
    expect(input).toHaveAttribute("maxLength", "200");
    fireEvent.change(input, { target: { value: "  Yeni ad  " } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ title: "Yeni ad" });
    await waitFor(() => expect(screen.getByTestId("session-header")).toHaveTextContent("Yeni ad"));
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Oturum" })).toHaveTextContent("Yeni ad"));
  });

  it("m6: boş başlık ve sunucu hatası iletişim kutusunda görünür; kutu açık kalır", async () => {
    setup((u, method) => (u.endsWith("/api/sessions/s1") && method === "PATCH" ? json(422, { code: "validation_error", message: "çok uzun" }) : undefined));
    fireEvent.click(within(await openMenu()).getByRole("menuitem", { name: "Yeniden adlandır" }));
    const dlg = await screen.findByRole("dialog", { name: "Sohbeti yeniden adlandır" });
    const input = within(dlg).getByRole("textbox", { name: "Başlık" });
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Kaydet" }));
    expect(await within(dlg).findByText("Başlık boş olamaz.")).toBeInTheDocument();
    fireEvent.change(input, { target: { value: "Ad" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(await within(dlg).findByText(/çok uzun/)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("model değişimi hatası: seçim geri alınır (seçici eski modeli gösterir) ve hata metni görünür", async () => {
    setup((u, method) => (u.endsWith("/model") && method === "PATCH" ? json(422, { code: "unknown_model", message: "bilinmeyen model" }) : undefined));
    const trigger = await screen.findByRole("button", { name: "Model: Opus 4" });
    fireEvent.click(trigger);
    fireEvent.click(within(screen.getByTestId("model-picker")).getByRole("option", { name: /GPT-5/ }));
    expect(await screen.findByText(/unknown_model/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Model: Opus 4" })).toBeInTheDocument();
    expect(localStorage.getItem("aios.chat.lastModel")).toBeNull();
  });
});

describe("küçük düzeltmeler (nit)", () => {
  it("ModelPicker: `a.b` ile `a_b` seçenek kimlikleri çakışmaz", () => {
    const cat: ModelCatalog = {
      providers: [
        {
          ...CATALOG.providers![0]!,
          models: [
            { alias: "a.b", model_id: "a.b", label: "Nokta", source: "config", default: false },
            { alias: "a_b", model_id: "a_b", label: "Alt", source: "config", default: false },
          ],
        },
      ],
    };
    render(<ModelPicker catalog={cat} loading={false} error={null} value={null} onSelect={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: /^Model:/ }));
    const ids = screen.getAllByRole("option").map((o) => o.id);
    expect(new Set(ids).size).toBe(ids.length);
    const groupIds = Array.from(document.querySelectorAll("[id]")).map((e) => e.id);
    expect(new Set(groupIds).size).toBe(groupIds.length);
  });

  it("SessionMenu: iki menüde neden kimlikleri benzersiz; eylem sonrası odak tetik düğmesine döner", () => {
    const run = vi.fn();
    render(
      <>
        <SessionMenu items={[{ id: "x", label: "A", run, disabled: true, reason: "neden" }, { id: "y", label: "B", run }]} />
        <SessionMenu items={[{ id: "x", label: "A", run, disabled: true, reason: "neden" }]} />
      </>,
    );
    const [b1, b2] = screen.getAllByRole("button", { name: "Diğer eylemler" });
    fireEvent.click(b1!);
    const d1 = screen.getByRole("menuitem", { name: /^A/ }).getAttribute("aria-describedby");
    fireEvent.click(screen.getByRole("menuitem", { name: "B" }));
    expect(run).toHaveBeenCalled();
    expect(document.activeElement).toBe(b1);
    fireEvent.click(b2!);
    const d2 = screen.getByRole("menuitem", { name: /^A/ }).getAttribute("aria-describedby");
    expect(d1).toBeTruthy();
    expect(d2).toBeTruthy();
    expect(d1).not.toBe(d2);
    expect(document.getElementById(d2!)).toHaveTextContent("neden");
  });
});

describe("P2-F (en)", () => {
  useEnglish();
  it("Görev olarak gönder ve yeniden adlandır İngilizce", async () => {
    const client = makeClient((u) => (u.includes("/api/sessions/s1/snapshot") ? snapshot(session()) : undefined), []);
    render(
      <Env client={client}>
        <Screen initial="s1" />
      </Env>,
    );
    await screen.findByLabelText("Message");
    expect(screen.getByTestId("send-as-task")).toHaveTextContent("Send as task");
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    expect(screen.getByRole("menuitem", { name: "Rename" })).toBeInTheDocument();
  });
});

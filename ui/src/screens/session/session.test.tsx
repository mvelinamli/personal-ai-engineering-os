import { useState, type ReactNode } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import { INITIAL_SESSION_STATE, sessionReducer, type SessionViewState } from "../../api/sessionWs";
import type {
  CritiqueCard,
  DecisionLedger,
  ModelCatalog,
  ProjectInfo,
  PromotePlan,
  Session,
  SessionEvent,
  SessionSnapshot,
} from "../../api/types";
import type { WsLike } from "../../api/ws";
import { ApiContext } from "../../hooks";
import { builtinCommands, CommandRegistry, CommandRegistryContext } from "../../commands/registry";
import { ProjectsContext } from "../../layout/projects";
import { TopBarSlotContext } from "../../layout/topBarSlot";
import { initialShellState, ShellProvider, useShell, type ShellState } from "../../layout/shellState";
import { expectEnglishUi, useEnglish } from "../../test/en";
import { ChatPanel, type ChatPanelProps } from "./ChatPanel";
import { CritiqueCardView } from "./CritiqueCard";
import { LedgerPanel } from "./LedgerPanel";
import { PromoteCard } from "./PromoteCard";
import { SessionCommands } from "./SessionCommands";
import { SessionScreen } from "./SessionScreen";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

const session = (over: Partial<Session> = {}): Session => ({
  session_id: "s1",
  mode: "design",
  title: "Tasarım A",
  project_id: null,
  active_provider: "claude",
  active_model: "opus",
  model_source: "config",
  active_family: "anthropic",
  ask_tools: true,
  status: "active",
  ledger_rev: 1,
  promoted_run_id: null,
  promoted_project_id: null,
  created_at: "2026-12-15T10:00:00Z",
  updated_at: "2026-12-15T10:00:00Z",
  ...over,
});

const CATALOG: ModelCatalog = {
  providers: [
    {
      provider: "claude", driver: "claude_code_cli", family: "anthropic", kind: "subscription", health: "ok",
      capabilities: { read_project: true, stream: true, json_schema: true },
      models: [
        { alias: "opus", model_id: "claude-opus-4", label: "Opus 4", source: "config", default: true },
        { alias: "sonnet", model_id: "claude-sonnet-4", label: "Sonnet 4", source: "config", default: false },
      ],
      error: null,
    },
    {
      provider: "codex", driver: "openai_codex_cli", family: "openai", kind: "subscription", health: "degraded",
      capabilities: { read_project: true, stream: false, json_schema: true },
      models: [{ alias: "gpt5", model_id: "gpt-5", label: "GPT-5", source: "config", default: true }],
      error: null,
    },
    {
      provider: "ollama", driver: "openai_compatible_http", family: "local", kind: "local", health: "ok",
      capabilities: { read_project: false, stream: true, json_schema: false },
      models: [{ alias: "qwen3:8b", model_id: "qwen3:8b", label: "qwen3:8b", source: "discovered", default: false }],
      error: null,
    },
    {
      provider: "lmstudio", driver: "openai_compatible_http", family: "local", kind: "local", health: "offline",
      capabilities: { read_project: false, stream: true, json_schema: false },
      models: [{ alias: "mistral", model_id: "mistral-7b", label: "Mistral", source: "config", default: false }],
      error: "connection refused",
    },
  ],
};

const ledger = (over: Partial<DecisionLedger> = {}): DecisionLedger => ({
  revision: 2,
  updated_at: "2026-12-15T10:00:00Z",
  based_on_turn_idx: 3,
  decided_items: ["SQLite kullan"],
  rejected_ideas: ["Mongo"],
  open_questions: ["Kimlik doğrulama?"],
  revised_decisions: [],
  active_spec_markdown: "# Spec\nİçerik",
  ...over,
});

type ChatProps = Omit<ChatPanelProps, "modelFormOpen" | "onModelFormOpen">;

/** ChatPanel'i kabuk bağlamıyla (mod seçici) ve model formu durumuyla sarar. */
function ChatHarness(props: ChatProps) {
  const [open, setOpen] = useState(false);
  return (
    <ShellProvider>
      <ChatPanel {...props} modelFormOpen={open} onModelFormOpen={setOpen} />
    </ShellProvider>
  );
}

function chatProps(over: Partial<ChatProps> = {}): ChatProps {
  return {
    session: session(),
    state: { ...INITIAL_SESSION_STATE, session: session() },
    status: "open",
    busy: false,
    actionError: null,
    onSend: vi.fn(async () => true),
    onCancel: vi.fn(),
    onChangeModel: vi.fn(async () => true),
    onToggleAskTools: vi.fn(),
    onDismissWarning: vi.fn(),
    catalog: { data: CATALOG, loading: false, error: null },
    ...over,
  };
}

const evt = (type: SessionEvent["type"], payload: Record<string, unknown>, seq: number | null = 1): SessionEvent => ({
  session_id: "s1",
  type,
  seq: type === "session.message_delta" ? null : seq,
  payload,
  ts: "2026-12-15T10:00:00Z",
});

afterEach(() => vi.unstubAllGlobals());

describe("ChatPanel", () => {
  it("canlı akış metnini gösterir ve yanıt sürerken iptal sunar", () => {
    let st = sessionReducer(INITIAL_SESSION_STATE, {
      kind: "snapshot",
      snapshot: { session: session(), turns: [], ledger: null, last_seq: 0, in_flight: { turn_id: "a1", text_so_far: "Merhaba", offset: 7 }, critiques: [] },
    });
    st = sessionReducer(st, { kind: "event", event: evt("session.message_delta", { turn_id: "a1", text: " dünya", offset: 7 }) });
    const onCancel = vi.fn();
    render(<ChatHarness {...chatProps({ state: st, onCancel })} />);
    expect(screen.getByTestId("in-flight")).toHaveTextContent("Merhaba dünya");
    expect(screen.getByRole("button", { name: "Gönder" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "İptal et" }));
    expect(onCancel).toHaveBeenCalled();
  });

  it("mesaj gönderir ve başarıda kutuyu temizler", async () => {
    const onSend = vi.fn(async () => true);
    render(<ChatHarness {...chatProps({ onSend })} />);
    fireEvent.change(screen.getByLabelText("Mesaj"), { target: { value: " selam " } });
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("selam"));
    await waitFor(() => expect(screen.getByLabelText("Mesaj")).toHaveValue(""));
  });

  it("başarısız gönderimde metni korur", async () => {
    render(<ChatHarness {...chatProps({ onSend: vi.fn(async () => false), actionError: "Bu oturumda bir yanıt hâlâ üretiliyor" })} />);
    fireEvent.change(screen.getByLabelText("Mesaj"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    await screen.findByRole("alert");
    expect(screen.getByLabelText("Mesaj")).toHaveValue("x");
  });

  it("turn_failed sonrası hata ve 'modeli değiştir' ipucunu gösterir; ipucu model formunu açar", () => {
    const st = sessionReducer(
      { ...INITIAL_SESSION_STATE, session: session() },
      {
        kind: "event",
        event: evt("session.turn_failed", { turn_id: "a1", idx: 1, error_kind: "unavailable", partial_text: "", interrupted: false, hints: ["change_model"] }),
      },
    );
    render(<ChatHarness {...chatProps({ state: st })} />);
    const box = screen.getByTestId("turn-failure");
    expect(box).toHaveTextContent("kullanılamıyor");
    expect(screen.getByTestId("hint-change_model")).toHaveTextContent("modelini değiştirmeyi");
    fireEvent.click(within(box).getByRole("button", { name: "Modeli değiştir" }));
    expect(screen.getByTestId("model-picker")).toBeInTheDocument();
  });

  it("limit uyarı bantlarını gösterir ve kapatır", () => {
    let st: SessionViewState = { ...INITIAL_SESSION_STATE, session: session() };
    st = sessionReducer(st, { kind: "event", event: evt("session.limit_warning", { code: "prompt_over_budget", message: "m" }) });
    const onDismissWarning = vi.fn();
    render(<ChatHarness {...chatProps({ state: st, onDismissWarning })} />);
    expect(screen.getByTestId("warning-prompt_over_budget")).toHaveTextContent("bütçeyi aşıyor");
    fireEvent.click(screen.getByRole("button", { name: "Uyarıyı kapat" }));
    expect(onDismissWarning).toHaveBeenCalledWith("prompt_over_budget");
  });

  it("session_est_tokens uyarısında gönderim onay ister", async () => {
    let st: SessionViewState = { ...INITIAL_SESSION_STATE, session: session() };
    st = sessionReducer(st, { kind: "event", event: evt("session.limit_warning", { code: "session_est_tokens", message: "m" }) });
    const onSend = vi.fn(async () => true);
    const confirmFn = vi.fn(() => false);
    render(<ChatHarness {...chatProps({ state: st, onSend, confirmFn })} />);
    fireEvent.change(screen.getByLabelText("Mesaj"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    await waitFor(() => expect(confirmFn).toHaveBeenCalled());
    expect(onSend).not.toHaveBeenCalled();
  });

  it("session_est_tokens onayı: uyarı kapatılsa da istenir; onaydan sonra oturumda tekrar sorulmaz", async () => {
    let st: SessionViewState = { ...INITIAL_SESSION_STATE, session: session() };
    st = sessionReducer(st, { kind: "event", event: evt("session.limit_warning", { code: "session_est_tokens", message: "m" }) });
    const onSend = vi.fn(async () => true);
    const confirmFn = vi.fn(() => true);
    const { rerender } = render(<ChatHarness {...chatProps({ state: st, onSend, confirmFn })} />);
    expect(screen.getByTestId("warning-session_est_tokens")).toBeInTheDocument();
    // Kullanıcı bandı kapatır: yalnız banner gizlenir, onay ihtiyacı kalır.
    const dismissed = sessionReducer(st, { kind: "dismissWarning", code: "session_est_tokens" });
    rerender(<ChatHarness {...chatProps({ state: dismissed, onSend, confirmFn })} />);
    expect(screen.queryByTestId("warning-session_est_tokens")).toBeNull();
    fireEvent.change(screen.getByLabelText("Mesaj"), { target: { value: "bir" } });
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("bir"));
    expect(confirmFn).toHaveBeenCalledTimes(1);
    // Onay verildi: aynı oturumda ikinci turda sorulmaz.
    await waitFor(() => expect(screen.getByLabelText("Mesaj")).toHaveValue(""));
    fireEvent.change(screen.getByLabelText("Mesaj"), { target: { value: "iki" } });
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("iki"));
    expect(confirmFn).toHaveBeenCalledTimes(1);
  });

  it("session_est_tokens: onay reddedilirse (uyarı kapalıyken de) tekrar sorulur", async () => {
    let st: SessionViewState = { ...INITIAL_SESSION_STATE, session: session() };
    st = sessionReducer(st, { kind: "event", event: evt("session.limit_warning", { code: "session_est_tokens", message: "m" }) });
    const onSend = vi.fn(async () => true);
    const confirmFn = vi.fn(() => false);
    const { rerender } = render(<ChatHarness {...chatProps({ state: st, onSend, confirmFn })} />);
    rerender(<ChatHarness {...chatProps({ state: sessionReducer(st, { kind: "dismissWarning", code: "session_est_tokens" }), onSend, confirmFn })} />);
    fireEvent.change(screen.getByLabelText("Mesaj"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    await waitFor(() => expect(confirmFn).toHaveBeenCalledTimes(2));
    expect(onSend).not.toHaveBeenCalled();
  });

  it("session_est_tokens: gönderim başarısız olursa onay sıfırlanır, yeniden denemede tekrar sorulur", async () => {
    let st: SessionViewState = { ...INITIAL_SESSION_STATE, session: session() };
    st = sessionReducer(st, { kind: "event", event: evt("session.limit_warning", { code: "session_est_tokens", message: "m" }) });
    const onSend = vi.fn(async () => false); // gönderim başarısız
    const confirmFn = vi.fn(() => true);
    render(<ChatHarness {...chatProps({ state: st, onSend, confirmFn })} />);
    fireEvent.change(screen.getByLabelText("Mesaj"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(confirmFn).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Mesaj")).toHaveValue("x"); // metin korunur
    fireEvent.click(screen.getByRole("button", { name: "Gönder" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(2));
    expect(confirmFn).toHaveBeenCalledTimes(2); // onay sessizce geçerli sayılmadı
  });

  it("bayat akış (halka boşluğu) göstergesi çıkar", () => {
    let st = sessionReducer(INITIAL_SESSION_STATE, {
      kind: "snapshot",
      snapshot: { session: session(), turns: [], ledger: null, last_seq: 0, in_flight: { turn_id: "a1", text_so_far: "ab", offset: 2 }, critiques: [] },
    });
    st = sessionReducer(st, { kind: "event", event: evt("session.message_delta", { turn_id: "a1", text: "yz", offset: 9 }) });
    render(<ChatHarness {...chatProps({ state: st })} />);
    expect(screen.getByTestId("in-flight")).toHaveTextContent("ab");
    expect(screen.getByTestId("in-flight")).not.toHaveTextContent("yz");
    expect(screen.getByTestId("in-flight-stale")).toBeInTheDocument();
  });

  it("model seçici: listeden seçim sağlayıcı ve takma ad (alias) ile model değişimi ister", async () => {
    const onChangeModel = vi.fn(async () => true);
    render(<ChatHarness {...chatProps({ onChangeModel })} />);
    fireEvent.click(screen.getByRole("button", { name: /^Model:/ }));
    fireEvent.click(screen.getByRole("option", { name: /Sonnet 4/ }));
    await waitFor(() => expect(onChangeModel).toHaveBeenCalledWith("claude", "sonnet"));
    expect(screen.queryByTestId("model-picker")).toBeNull();
  });
});

describe("LedgerPanel", () => {
  it("kararları, açık soruları ve spec önizlemesini gösterir", () => {
    render(<LedgerPanel ledger={ledger()} revisions={[]} lastChange={null} busy={false} onRevert={() => {}} />);
    expect(screen.getByText("SQLite kullan")).toBeInTheDocument();
    expect(screen.getByText("Kimlik doğrulama?")).toBeInTheDocument();
    expect(screen.getByText("Mongo")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Spec önizleme" }));
    expect(screen.getByTestId("spec-preview")).toHaveTextContent("# Spec");
  });

  it("defter yokken açıklama gösterir", () => {
    render(<LedgerPanel ledger={null} revisions={[]} lastChange={null} busy={false} onRevert={() => {}} />);
    expect(screen.getByText(/Henüz Karar Defteri yok/)).toBeInTheDocument();
  });

  it("revizyon geri alma onaydan sonra çağrılır; geçerli revizyonda düğme yok", () => {
    vi.stubGlobal("confirm", () => true);
    const onRevert = vi.fn();
    const revs = [
      { revision: 1, reason: "llm" as const, created_at: "2026-12-15T10:00:00Z" },
      { revision: 2, reason: "finding" as const, created_at: "2026-12-15T10:05:00Z" },
    ];
    render(<LedgerPanel ledger={ledger()} revisions={revs} lastChange={null} busy={false} onRevert={onRevert} />);
    fireEvent.click(screen.getByRole("button", { name: /Revizyonlar/ }));
    expect(screen.getByText("geçerli")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /revizyonuna dön/ })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "r1 revizyonuna dön" }));
    expect(onRevert).toHaveBeenCalledWith(1);
  });
});

describe("CritiqueCardView", () => {
  const card: CritiqueCard = {
    critique_id: "c1",
    session_id: "s1",
    based_on_ledger_rev: 2,
    critic_provider: "gemini",
    critic_model_name: "pro",
    critic_model_family: "google",
    summary: "Genel özet",
    findings: [
      { severity: "critical", title: "Yarış durumu", detail: "ayrıntı" },
      { severity: "simplification", title: "Gereksiz katman", detail: "" },
    ],
    created_at: "2026-12-15T10:00:00Z",
  };

  it("bulguları gösterir; 'zaten var' sonucunu ayrı mesajla yazar", async () => {
    const onApply = vi.fn(async (_c: string, i: number) =>
      i === 0 ? { added: true, message: "Bulgu deftere işlendi" } : { added: false, message: "Bu bulgu zaten defterde" },
    );
    render(<CritiqueCardView card={card} busy={false} onApply={onApply} />);
    expect(screen.getByText("Yarış durumu")).toBeInTheDocument();
    expect(screen.getByText("Kritik")).toBeInTheDocument();
    const buttons = screen.getAllByRole("button", { name: "Karar Defterine İşle" });
    fireEvent.click(buttons[0]!);
    expect(await screen.findByTestId("finding-result-0")).toHaveTextContent("Bulgu deftere işlendi");
    fireEvent.click(buttons[1]!);
    expect(await screen.findByTestId("finding-result-1")).toHaveTextContent("zaten defterde");
    expect(onApply).toHaveBeenCalledWith("c1", 1);
  });
});

describe("CritiqueCardView ön ek", () => {
  const card2: CritiqueCard = {
    critique_id: "c2",
    session_id: "s1",
    based_on_ledger_rev: 1,
    critic_provider: "gemini",
    critic_model_name: "pro",
    critic_model_family: "google",
    summary: "s",
    findings: [{ severity: "tradeoff", title: "A", detail: "" }, { severity: "tradeoff", title: "B", detail: "" }],
    created_at: "2026-12-15T10:00:00Z",
  };

  it("'Zaten var:' ön eki yalnız added=false iken, mesaj metninden bağımsız eklenir", async () => {
    const onApply = vi.fn(async (_c: string, i: number) =>
      i === 0
        ? { added: true, message: "Bu karar zaten düşünülmüştü ama eklendi" }
        : { added: false, message: "Defterde mevcut" },
    );
    render(<CritiqueCardView card={card2} busy={false} onApply={onApply} />);
    const buttons = screen.getAllByRole("button", { name: "Karar Defterine İşle" });
    fireEvent.click(buttons[0]!);
    fireEvent.click(buttons[1]!);
    expect((await screen.findByTestId("finding-result-0")).textContent).toBe("Bu karar zaten düşünülmüştü ama eklendi");
    expect((await screen.findByTestId("finding-result-1")).textContent).toBe("Zaten var: Defterde mevcut");
  });
});

describe("PromoteCard", () => {
  const plan: PromotePlan = {
    plan_id: "p1",
    target_path: "/tmp/yeni",
    spec_path: "/tmp/yeni/.aios/specs/design-spec.md",
    will_init_git: true,
    will_register_project: true,
    will_write_project_yaml: true,
    spec_chars: 100,
    request_chars: 150,
    spec_truncated: true,
    warnings: ["dizin boş"],
    summary_markdown: "- git init",
  };

  function setup(handler: (url: string, init?: RequestInit) => Response | Promise<Response>, s = session()) {
    const calls: { url: string; body: unknown }[] = [];
    const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
      calls.push({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : undefined });
      return handler(String(url), init);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    const onOpenRun = vi.fn();
    render(
      <ApiContext.Provider value={client}>
        <PromoteCard session={s} onOpenRun={onOpenRun} />
      </ApiContext.Provider>,
    );
    return { calls, onOpenRun };
  }

  const fill = () => {
    fireEvent.change(screen.getByPlaceholderText("/Users/siz/projeler/yeni-proje"), { target: { value: "/tmp/yeni" } });
    fireEvent.click(screen.getByLabelText(/git init \+ ilk commit/));
  };

  it("prepare onay ekranını gösterir; confirm sonrası koşu bağlantısı verir", async () => {
    const { calls, onOpenRun } = setup((url) =>
      url.endsWith("/promote/prepare")
        ? json(200, plan)
        : json(200, { project_id: "pr1", spec_path: plan.spec_path, run_id: "run9", created_repo: true, spec_truncated: true }),
    );
    fill();
    fireEvent.click(screen.getByRole("button", { name: "Planı hazırla" }));
    const dlg = await screen.findByRole("dialog");
    expect(calls.map((c) => c.url)).toEqual(["http://x/api/sessions/s1/promote/prepare"]);
    expect(calls[0]!.body).toMatchObject({ target_project_path: "/tmp/yeni", spec_filename: "design-spec.md", init_git_if_missing: true });
    expect(within(dlg).getByText("/tmp/yeni")).toBeInTheDocument();
    expect(within(dlg).getByTestId("spec-truncated")).toBeInTheDocument();
    expect(within(dlg).getByTestId("no-gates")).toHaveTextContent("Kapı yok");
    expect(within(dlg).getByText("dizin boş")).toBeInTheDocument();
    fireEvent.click(within(dlg).getByRole("button", { name: "Onayla ve uygula" }));
    const link = await screen.findByRole("button", { name: /Koşuyu aç/ });
    expect(calls[1]!.body).toEqual({ plan_id: "p1", start_build: true, force: false });
    fireEvent.click(link);
    expect(onOpenRun).toHaveBeenCalledWith("run9", "pr1");
  });

  it("prepare hatasını Türkçe gösterir ve onay ekranı açılmaz", async () => {
    setup(() => json(409, { code: "not_git_repo", message: "x" }));
    fill();
    fireEvent.click(screen.getByRole("button", { name: "Planı hazırla" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("git deposu değil");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("already_promoted: plan kapanır, yeniden hazırlayınca 'yeniden aktar' kutusu çıkar", async () => {
    let n = 0;
    setup((url) => {
      if (url.endsWith("/prepare")) return json(200, plan);
      n += 1;
      return json(409, { code: "already_promoted", message: "x" });
    });
    fill();
    fireEvent.click(screen.getByRole("button", { name: "Planı hazırla" }));
    fireEvent.click(await within(await screen.findByRole("dialog")).findByRole("button", { name: "Onayla ve uygula" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(n).toBe(1);
    expect(screen.getByRole("alert")).toHaveTextContent("zaten Build'e aktarılmış");
    fireEvent.click(screen.getByRole("button", { name: "Planı hazırla" }));
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByLabelText(/Yeniden aktar/)).toBeInTheDocument();
  });

  it("geçersiz spec adında hazırlama kapalı; run_id yoksa koşu düğmesi çıkmaz", async () => {
    setup((url) =>
      url.endsWith("/prepare")
        ? json(200, { ...plan, spec_truncated: false })
        : json(200, { project_id: "pr1", spec_path: "/x", run_id: null, created_repo: false, spec_truncated: false }),
    );
    fill();
    fireEvent.change(screen.getByDisplayValue("design-spec.md"), { target: { value: "../x" } });
    expect(screen.getByRole("button", { name: "Planı hazırla" })).toBeDisabled();
    fireEvent.change(screen.getByDisplayValue("../x"), { target: { value: "iyi.md" } });
    fireEvent.click(screen.getByRole("button", { name: "Planı hazırla" }));
    const dlg = await screen.findByRole("dialog");
    fireEvent.click(within(dlg).getByLabelText(/hemen başlat/));
    fireEvent.click(within(dlg).getByRole("button", { name: "Onayla ve uygula" }));
    await screen.findByTestId("promote-result");
    expect(screen.queryByRole("button", { name: /Koşuyu aç/ })).toBeNull();
  });

  it("daha önce aktarılmış oturumda mevcut koşuya bağlantı verir; proje bilinmiyorsa not gösterir", () => {
    const { onOpenRun } = setup(() => json(200, {}), session({ promoted_run_id: "run1" }));
    expect(screen.getByTestId("promoted-project-unknown")).toHaveTextContent("Proje bilinmiyor");
    fireEvent.click(screen.getByRole("button", { name: "Koşuyu aç" }));
    expect(onOpenRun).toHaveBeenCalledWith("run1", null);
  });

  it("proje kimliği biliniyorsa not çıkmaz ve project_id iletilir", () => {
    const { onOpenRun } = setup(() => json(200, {}), session({ promoted_run_id: "run1", project_id: "pz" }));
    expect(screen.queryByTestId("promoted-project-unknown")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Koşuyu aç" }));
    expect(onOpenRun).toHaveBeenCalledWith("run1", "pz");
  });

  it("promoted_project_id varsa Koşuyu aç onu kullanır (project_id boş olsa da)", () => {
    const { onOpenRun } = setup(
      () => json(200, {}),
      session({ promoted_run_id: "run1", promoted_project_id: "pp" }),
    );
    expect(screen.queryByTestId("promoted-project-unknown")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Koşuyu aç" }));
    expect(onOpenRun).toHaveBeenCalledWith("run1", "pp");
  });

  it("'~' ile başlayan yol reddedilir ve açık ipucu gösterilir", () => {
    setup(() => json(200, plan));
    fireEvent.change(screen.getByPlaceholderText("/Users/siz/projeler/yeni-proje"), { target: { value: "~/proje" } });
    expect(screen.getByRole("button", { name: "Planı hazırla" })).toBeDisabled();
    expect(screen.getByTestId("path-hint")).toHaveTextContent("'~' desteklenmez");
    fireEvent.change(screen.getByPlaceholderText("/Users/siz/projeler/yeni-proje"), { target: { value: "proje" } });
    expect(screen.getByTestId("path-hint")).toHaveTextContent("Mutlak yol");
    fireEvent.change(screen.getByPlaceholderText("/Users/siz/projeler/yeni-proje"), { target: { value: "/ok" } });
    expect(screen.queryByTestId("path-hint")).toBeNull();
    expect(screen.getByRole("button", { name: "Planı hazırla" })).toBeEnabled();
  });

  it("spec_exists hatasından sonra 'yeniden aktar' kutusu çıkar; oturum sonradan aktarılmış olursa da çıkar", async () => {
    let first = true;
    const calls: unknown[] = [];
    setup((url, init) => {
      if (url.endsWith("/prepare")) return json(200, plan);
      calls.push(JSON.parse(String(init?.body)));
      if (first) {
        first = false;
        return json(409, { code: "spec_exists", message: "x" });
      }
      return json(200, { project_id: "pr1", spec_path: "/x", run_id: null, created_repo: false, spec_truncated: false });
    });
    fill();
    fireEvent.click(screen.getByRole("button", { name: "Planı hazırla" }));
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).queryByLabelText(/Yeniden aktar/)).toBeNull();
    fireEvent.click(within(dlg).getByRole("button", { name: "Onayla ve uygula" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Planı hazırla" }));
    const dlg2 = await screen.findByRole("dialog");
    fireEvent.click(within(dlg2).getByLabelText(/Yeniden aktar/));
    fireEvent.click(within(dlg2).getByRole("button", { name: "Onayla ve uygula" }));
    await screen.findByTestId("promote-result");
    expect(calls[1]).toMatchObject({ force: true });
  });
});

// --- uçtan uca: snapshot → WS → ekran ----------------------------------------------------------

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

let shellSnapshot: ShellState;
function ShellCapture() {
  shellSnapshot = useShell().state;
  return null;
}

function Env({
  client,
  children,
  projects = [],
  registry,
  slot = null,
}: {
  client: ApiClient;
  children: ReactNode;
  projects?: ProjectInfo[];
  registry?: CommandRegistry;
  slot?: HTMLElement | null;
}) {
  const [reg] = useState(() => registry ?? new CommandRegistry());
  return (
    <ApiContext.Provider value={client}>
      <CommandRegistryContext.Provider value={reg}>
        <ProjectsContext.Provider value={{ projects, loaded: true, error: null }}>
          <ShellProvider initial={{ selectedSession: "s1" }}>
            <ShellCapture />
            <TopBarSlotContext.Provider value={slot}>
              {children}
            </TopBarSlotContext.Provider>
          </ShellProvider>
        </ProjectsContext.Provider>
      </CommandRegistryContext.Provider>
    </ApiContext.Provider>
  );
}

describe("SessionScreen (snapshot + WS)", () => {
  it("önce snapshot, sonra since_seq ile WS; akış, tamamlanma ve defter güncellemesi ekrana yansır", async () => {
    const snapshot: SessionSnapshot = {
      session: session(),
      turns: [
        { turn_id: "u1", session_id: "s1", idx: 0, role: "user", content: "Merhaba tasarım", status: "complete", created_at: "2026-12-15T10:00:00Z" } as never,
      ],
      ledger: ledger({ revision: 1 }),
      last_seq: 7,
      in_flight: { turn_id: "a1", text_so_far: "Cevap", offset: 5 },
      critiques: [],
    };
    const order: string[] = [];
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      order.push(u);
      if (u.includes("/snapshot")) return json(200, snapshot);
      if (u.includes("/api/sessions?")) return json(200, [session()]);
      if (u.endsWith("/ledger")) return json(200, ledger({ revision: 2, decided_items: ["Yeni karar"] }));
      if (u.endsWith("/ledger/revisions")) return json(200, []);
      if (u.endsWith("/api/projects")) return json(200, []);
      if (u.endsWith("/providers/health")) return json(200, { server_time: "x", providers: [] });
      return json(200, []);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    const sockets: FakeSocket[] = [];
    render(
      <Env client={client}>
        <SessionScreen
          selected="s1"
          onSelect={() => {}}
          onOpenRun={() => {}}
          createSocket={(url) => {
            order.push(`WS ${url}`);
            const s = new FakeSocket(url);
            sockets.push(s);
            return s;
          }}
        />
      </Env>,
    );
    await waitFor(() => expect(sockets).toHaveLength(1));
    const snapIdx = order.findIndex((u) => u.includes("/snapshot"));
    const wsIdx = order.findIndex((u) => u.startsWith("WS "));
    expect(snapIdx).toBeGreaterThanOrEqual(0);
    expect(snapIdx).toBeLessThan(wsIdx);
    expect(new URL(sockets[0]!.url).searchParams.get("since_seq")).toBe("7");
    expect(await screen.findByTestId("in-flight")).toHaveTextContent("Cevap");

    act(() => {
      sockets[0]!.onopen?.(new Event("open"));
      // Halka tekrarı: ilk 5 code point zaten var.
      sockets[0]!.push({ session_id: "s1", type: "session.message_delta", seq: null, payload: { turn_id: "a1", text: "Cevap", offset: 0 }, ts: "x" });
      sockets[0]!.push({ session_id: "s1", type: "session.message_delta", seq: null, payload: { turn_id: "a1", text: " devam", offset: 5 }, ts: "x" });
    });
    expect(screen.getByTestId("in-flight")).toHaveTextContent("Cevap devam");

    act(() => {
      sockets[0]!.push({
        session_id: "s1", type: "session.turn_completed", seq: 8, ts: "2026-12-15T10:00:05Z",
        payload: { turn_id: "a1", idx: 1, content: "Cevap devam tam", model: "opus" },
      });
      sockets[0]!.push({
        session_id: "s1", type: "session.ledger_updated", seq: 9, ts: "2026-12-15T10:00:06Z",
        payload: { revision: 2, reason: "llm", added: ["Yeni karar"], removed: [], dropped: [] },
      });
    });
    await waitFor(() => expect(screen.queryByTestId("in-flight")).toBeNull());
    expect(screen.getByTestId("turn-1")).toHaveTextContent("Cevap devam tam");
    // Defter güncellemesi akışta özetlenir (gövde orta alan sekmesindedir).
    expect(await screen.findByTestId("ledger-change")).toHaveTextContent("+1");
  });

  it("snapshot 404 ise hata gösterir ve WS açmaz", async () => {
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      if (u.includes("/snapshot")) return json(404, { code: "session_not_found", message: "yok" });
      if (u.endsWith("/api/projects")) return json(200, []);
      return json(200, []);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    const create = vi.fn();
    render(
      <Env client={client}>
        <SessionScreen selected="zz" onSelect={() => {}} onOpenRun={() => {}} createSocket={create as never} />
      </Env>,
    );
    expect(await screen.findByText(/Oturum bulunamadı/)).toBeInTheDocument();
    expect(create).not.toHaveBeenCalled();
  });

  it("yeni sohbet: form yok; ilk iletide etkin proje + son model ile chat oturumu açılır, ileti gönderilir, seçilir", async () => {
    localStorage.setItem("aios.chat.lastModel", JSON.stringify({ provider: "codex", model: "gpt5" }));
    const onSelect = vi.fn();
    const calls: { method: string; url: string; body: unknown }[] = [];
    const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
      const u = String(url);
      const method = init?.method ?? "GET";
      calls.push({ method, url: u, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (u.endsWith("/api/sessions") && method === "POST") return json(201, session({ session_id: "new1", mode: "chat", project_id: "p1" }));
      if (u.endsWith("/api/sessions/new1/turns") && method === "POST")
        return json(202, { session_id: "new1", user_turn_id: "u1", user_idx: 0, assistant_turn_id: "a1" });
      if (u.endsWith("/api/models")) return json(200, CATALOG);
      return json(200, []);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <CommandRegistryContext.Provider value={new CommandRegistry()}>
          <ProjectsContext.Provider value={{ projects: [{ id: "p1", name: "demo", path: "/d", added_at: "x" } as ProjectInfo], loaded: true, error: null }}>
            <ShellProvider initial={{ activeProjectId: "p1" }}>
              <SessionScreen selected={null} onSelect={onSelect} onOpenRun={() => {}} />
            </ShellProvider>
          </ProjectsContext.Provider>
        </CommandRegistryContext.Provider>
      </ApiContext.Provider>,
    );
    const panel = await screen.findByTestId("new-chat");
    expect(screen.queryByRole("button", { name: "Oluştur" })).toBeNull();
    expect(within(panel).getByTestId("project-chip")).toHaveTextContent("Proje: demo · okuma açık");
    // Son model (localStorage) seçicide görünür; Claude dışı + okuma açık → gizli dosya uyarısı.
    expect(await within(panel).findByRole("button", { name: "Model: GPT-5" })).toBeInTheDocument();
    expect(within(panel).getByTestId("secret-warning")).toHaveTextContent("yalnız Claude'da tam");
    fireEvent.change(within(panel).getByLabelText("Mesaj"), { target: { value: "Merhaba\nikinci satır" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Gönder" }));
    await waitFor(() => expect(onSelect).toHaveBeenCalledWith("new1"));
    const create = calls.find((c) => c.method === "POST" && c.url.endsWith("/api/sessions"))!;
    expect(create.body).toEqual({ mode: "chat", title: "Merhaba", project_id: "p1", provider: "codex", model: "gpt5", ask_tools: true });
    expect(calls.find((c) => c.url.endsWith("/new1/turns"))!.body).toEqual({ content: "Merhaba\nikinci satır" });
    localStorage.removeItem("aios.chat.lastModel");
  });

  it("yeni sohbet: proje yoksa düz sohbet; proje çipi 'Proje yok', okuma alanı gönderilmez; varsayılan model", async () => {
    const onSelect = vi.fn();
    const bodies: unknown[] = [];
    const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
      const u = String(url);
      if (u.endsWith("/api/sessions") && init?.method === "POST") {
        bodies.push(JSON.parse(String(init.body)));
        return json(201, session({ session_id: "n2", mode: "chat" }));
      }
      if (u.endsWith("/turns") && init?.method === "POST") return json(500, { code: "x", message: "kapalı" });
      return json(200, []);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <Env client={client}>
        <SessionScreen selected={null} onSelect={onSelect} onOpenRun={() => {}} />
      </Env>,
    );
    const panel = await screen.findByTestId("new-chat");
    expect(within(panel).getByTestId("project-chip-none")).toHaveTextContent("Proje yok");
    expect(within(panel).getByRole("button", { name: "Model: Varsayılan model" })).toBeInTheDocument();
    fireEvent.change(within(panel).getByLabelText("Mesaj"), { target: { value: "selam" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Gönder" }));
    // İleti gitmese de oturum açıldı: seçilir (metin ve hata oturum görünümüne taşınır).
    await waitFor(() => expect(onSelect).toHaveBeenCalledWith("n2"));
    expect(bodies[0]).toEqual({ mode: "chat", title: "selam" });
  });
});

describe("useSession yaşam döngüsü", () => {
  function setupScreen() {
    const snapshot: SessionSnapshot = {
      session: session({ mode: "ask" }),
      turns: [],
      ledger: null,
      last_seq: 0,
      in_flight: null,
      critiques: [],
    };
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      if (u.includes("/snapshot")) return json(200, snapshot);
      if (u.endsWith("/providers/health")) return json(200, { server_time: "x", providers: [] });
      return json(200, []);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    const sockets: (FakeSocket & { closed: number[] })[] = [];
    const view = render(
      <Env client={client}>
        <SessionScreen
          selected="s1"
          onSelect={() => {}}
          onOpenRun={() => {}}
          createSocket={(url) => {
            const s = new FakeSocket(url) as FakeSocket & { closed: number[] };
            s.closed = [];
            s.close = (code?: number) => void s.closed.push(code ?? -1);
            sockets.push(s);
            return s;
          }}
        />
      </Env>,
    );
    return { sockets, ...view };
  }

  afterEach(() => vi.useRealTimers());

  it("unmount WS'yi normal kodla kapatır; geç kapanış olayı yeni soket açmaz", async () => {
    const { sockets, unmount } = setupScreen();
    await waitFor(() => expect(sockets).toHaveLength(1));
    act(() => sockets[0]!.onopen?.(new Event("open")));
    unmount();
    expect(sockets[0]!.closed).toEqual([1000]);
    // Davranış: unmount sonrası geç gelen kapanış (varsa) yeniden bağlanma başlatmaz.
    vi.useFakeTimers();
    sockets[0]!.onclose?.({ code: 1006 } as CloseEvent);
    vi.advanceTimersByTime(120_000);
    expect(sockets).toHaveLength(1);
  });

  it("unmount bekleyen yeniden bağlanma zamanlayıcısını temizler; sonra yeni soket açılmaz", async () => {
    const { sockets, unmount } = setupScreen();
    await waitFor(() => expect(sockets).toHaveLength(1));
    act(() => sockets[0]!.onopen?.(new Event("open")));
    vi.useFakeTimers();
    const base = vi.getTimerCount();
    act(() => sockets[0]!.onclose?.({ code: 1006 } as CloseEvent));
    expect(vi.getTimerCount()).toBeGreaterThan(base); // yeniden bağlanma zamanlayıcısı kuruldu
    unmount();
    expect(vi.getTimerCount()).toBeLessThanOrEqual(base);
    vi.advanceTimersByTime(120_000);
    expect(sockets).toHaveLength(1);
  });
});

// --- Faz 8 C2: eylemler, üst çubuk tekil eylemi, Cmd+K komutları -------------------------------------

const critiqueCard = (over: Partial<CritiqueCard> = {}): CritiqueCard => ({
  critique_id: "c1",
  session_id: "s1",
  based_on_ledger_rev: 2,
  critic_provider: "gemini",
  critic_model_name: "pro",
  critic_model_family: "google",
  summary: "Genel özet",
  findings: [{ severity: "critical", title: "Yarış durumu", detail: "" }],
  created_at: "2026-12-15T10:00:00Z",
  ...over,
});

interface ScreenOpts {
  session?: Session;
  ledger?: DecisionLedger | null;
  critiques?: CritiqueCard[];
  mode?: "ask" | "design";
  inFlight?: { turn_id: string; text_so_far: string; offset: number };
}

function screenSetup(opts: ScreenOpts = {}) {
  const mode = opts.mode ?? "design";
  const sess = opts.session ?? session({ mode, ...(mode === "ask" ? { project_id: "p1" } : {}) });
  const calls: { method: string; url: string; body: unknown }[] = [];
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url);
    const method = init?.method ?? "GET";
    calls.push({ method, url: u, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (u.includes("/snapshot"))
      return json(200, {
        session: sess,
        turns: [],
        ledger: opts.ledger === undefined ? null : opts.ledger,
        last_seq: 0,
        in_flight: opts.inFlight ?? null,
        critiques: opts.critiques ?? [],
      });
    if (u.endsWith("/ledger")) return json(200, opts.ledger ?? ledger());
    if (u.endsWith("/ledger/revisions")) return json(200, []);
    if (u.endsWith("/critique") && method === "POST") return json(202, {});
    if (u.endsWith("/api/models")) return json(200, CATALOG);
    if (method === "PATCH" && u.endsWith("/model")) {
      const b = JSON.parse(String(init?.body)) as { provider: string; model: string };
      return json(200, { ...sess, active_provider: b.provider, active_model: b.model });
    }
    if (method === "PATCH") return json(200, { ...sess, ...(JSON.parse(String(init?.body)) as object) });
    if (method === "DELETE") return new Response(null, { status: 204 });
    if (u.endsWith("/providers/health")) return json(200, { server_time: "x", providers: [] });
    return json(200, []);
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  const registry = new CommandRegistry();
  const slot = document.createElement("div");
  document.body.appendChild(slot);
  slots.push(slot);
  const onSelect = vi.fn();
  const onOpenRun = vi.fn();
  const onListChanged = vi.fn();
  const view = render(
    <Env client={client} registry={registry} slot={slot} projects={[{ id: "p1", name: "demo", path: "/d", added_at: "x" } as ProjectInfo]}>
      <SessionScreen
        selected="s1"
        onSelect={onSelect}
        onOpenRun={onOpenRun}
        onListChanged={onListChanged}
        createSocket={(url) => new FakeSocket(url)}
      />
    </Env>,
  );
  const ctx = { shell: initialShellState(), dispatch: vi.fn(), projects: [] };
  const titles = () => registry.list(ctx).map((c) => c.title);
  const run = (title: string) => {
    const c = registry.list(ctx).find((x) => x.title === title);
    if (!c) throw new Error(`komut yok: ${title}; var olanlar: ${titles().join(" | ")}`);
    act(() => c.run(ctx));
  };
  const slotButtons = () => Array.from(slot.querySelectorAll("button")).map((b) => b.textContent);
  return { calls, registry, slot, onSelect, onOpenRun, onListChanged, run, titles, slotButtons, ...view };
}

const slots: HTMLElement[] = [];
afterEach(() => {
  for (const el of slots.splice(0)) el.remove();
});

describe("Design: üst çubuktaki tekil bağlamsal eylem", () => {
  it("defter yokken eylem yok; defter ve eleştiri yoksa tek eylem 'Eleştiri Al' ve POST critique yapar", async () => {
    const empty = screenSetup({ ledger: null });
    await screen.findByLabelText("Mesaj");
    await waitFor(() => expect(empty.calls.some((c) => c.url.includes("/snapshot"))).toBe(true));
    expect(empty.slotButtons()).toEqual([]);
    expect(empty.titles()).not.toContain("Eleştiri al");
    empty.unmount();

    const withLedger = screenSetup({ ledger: ledger() });
    await waitFor(() => expect(withLedger.slotButtons()).toEqual(["Eleştiri Al"]));
    fireEvent.click(within(withLedger.slot).getByRole("button", { name: "Eleştiri Al" }));
    await waitFor(() => expect(withLedger.calls.some((c) => c.method === "POST" && c.url.endsWith("/critique"))).toBe(true));
  });

  it("güncel eleştiriden sonra tek eylem 'Build'e Aktar'; tıklayınca aktarma kartı açılır, 'Vazgeç' kapatır", async () => {
    const t = screenSetup({ ledger: ledger({ revision: 2 }), critiques: [critiqueCard({ based_on_ledger_rev: 2 })] });
    await waitFor(() => expect(t.slotButtons()).toEqual(["Build'e Aktar"]));
    expect(screen.queryByTestId("promote-card")).toBeNull();
    fireEvent.click(within(t.slot).getByRole("button", { name: "Build'e Aktar" }));
    const card = await screen.findByTestId("promote-card");
    expect(within(card).getByRole("button", { name: "Planı hazırla" })).toBeInTheDocument();
    expect(t.slotButtons()).toEqual([]); // kart açıkken üst çubuk eylemi çekilir
    fireEvent.click(within(card).getByRole("button", { name: "Vazgeç" }));
    expect(screen.queryByTestId("promote-card")).toBeNull();
  });

  it("defter eleştiriden yeniyse (eski eleştiri) yine 'Eleştiri Al' önerilir", async () => {
    const t = screenSetup({ ledger: ledger({ revision: 3 }), critiques: [critiqueCard({ based_on_ledger_rev: 2 })] });
    await waitFor(() => expect(t.slotButtons()).toEqual(["Eleştiri Al"]));
  });

  it("aktarılmış oturumda tek eylem 'Koşuyu aç' ve proje kimliğiyle çağrılır", async () => {
    const t = screenSetup({
      session: session({ promoted_run_id: "run7", promoted_project_id: "pp" }),
      ledger: ledger(),
      critiques: [critiqueCard()],
    });
    await waitFor(() => expect(t.slotButtons()).toEqual(["Koşuyu aç"]));
    fireEvent.click(within(t.slot).getByRole("button", { name: "Koşuyu aç" }));
    expect(t.onOpenRun).toHaveBeenCalledWith("run7", "pp");
    expect(await screen.findByTestId("promoted-line")).toBeInTheDocument();
  });

  it("Ask oturumunda üst çubuk eylemi, defter satırı ve eleştiri komutu yoktur", async () => {
    const t = screenSetup({ mode: "ask" });
    await screen.findByLabelText("Mesaj");
    await waitFor(() => expect(t.titles()).toContain("Oturumu sil"));
    expect(t.slotButtons()).toEqual([]);
    expect(screen.queryByTestId("ledger-line")).toBeNull();
    expect(t.titles()).not.toContain("Eleştiri al");
    expect(t.titles()).not.toContain("Build'e aktar");
  });

  it("eleştiri kartı akışta görünür; Karar Defteri özeti defteri ORTA ALAN sekmesi olarak açar (satır içi değil)", async () => {
    screenSetup({ ledger: ledger({ revision: 2 }), critiques: [critiqueCard()], session: session({ project_id: "pp" }) });
    const card = await screen.findByTestId("critique-c1");
    expect(within(card).getByText("Yarış durumu")).toBeInTheDocument();
    const line = await screen.findByTestId("ledger-line");
    expect(line).toHaveTextContent("r2");
    expect(line).toHaveTextContent("1 karar");
    expect(screen.queryByText("SQLite kullan")).toBeNull();
    fireEvent.click(within(line).getByRole("button", { name: "Aç ▸" }));
    // Panelde satır içi defter yok; kabuk durumunda ön izleme sekmesi (ref.projectId'li) açıldı.
    expect(screen.queryByText("SQLite kullan")).toBeNull();
    expect(screen.queryByLabelText("Müfettiş çekmecesi")).toBeNull();
    expect(shellSnapshot.tabs).toHaveLength(1);
    expect(shellSnapshot.tabs[0]).toMatchObject({
      id: "ledger:s1",
      kind: "spec",
      preview: true,
      ref: { sessionId: "s1", view: "ledger", projectId: "pp" },
    });
    expect(shellSnapshot.activeTabId).toBe("ledger:s1");
    fireEvent.click(within(line).getByRole("button", { name: "Spec ▸" }));
    expect(shellSnapshot.tabs.map((x) => x.id)).toContain("spec:s1");
  });

  it("taslak oturumda (proje yok) defter sekmesi ref.projectId taşımaz", async () => {
    screenSetup({ ledger: ledger(), session: session({ project_id: null }) });
    const line = await screen.findByTestId("ledger-line");
    fireEvent.click(within(line).getByRole("button", { name: "Aç ▸" }));
    expect(shellSnapshot.tabs[0]!.ref).toEqual({ sessionId: "s1", view: "ledger" });
  });

  it("mod seçici yoktur (ADR-012 R4): yazma alanında model seçici ve '⋯' menüsü vardır", async () => {
    screenSetup();
    const box = await screen.findByLabelText("Mesaj");
    expect(screen.queryByRole("group", { name: "Çalışma modu" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Sor" })).toBeNull();
    expect(screen.queryByRole("button", { name: "İnşa" })).toBeNull();
    const picker = screen.getByRole("button", { name: /^Model:/ });
    expect(picker).toHaveAttribute("aria-haspopup", "listbox");
    expect(picker.closest("form")).toContainElement(box);
    expect(screen.getByRole("button", { name: "Diğer eylemler" })).toHaveAttribute("aria-haspopup", "menu");
  });
});

describe("'⋯' menüsü (ADR-012 R8)", () => {
  const chatSession = (over: Partial<Session> = {}) => session({ mode: "chat", project_id: "p1", ...over });

  it("chat'te defter yokken Eleştiri/Promote/Karar Defteri devre dışı ve nedeni görünür", async () => {
    const t = screenSetup({ session: chatSession(), ledger: null });
    const btn = await screen.findByRole("button", { name: "Diğer eylemler" });
    fireEvent.click(btn);
    const menu = screen.getByRole("menu");
    for (const name of [/Eleştiri al/, /Build'e aktar/, /^Karar Defteri/]) {
      const item = within(menu).getByRole("menuitem", { name });
      expect(item).toBeDisabled();
      expect(item).toHaveTextContent("Karar Defteri henüz yok");
    }
    expect(within(menu).getByRole("menuitem", { name: "Oturumu arşivle" })).toBeEnabled();
    // Komut paletinde de Promote yalnız defter varken.
    expect(t.titles()).not.toContain("Build'e aktar");
    // Esc kapatır, odak düğmeye döner.
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(btn);
    // Eski Design oturumu değil: üst çubukta tekil eylem yok.
    expect(t.slotButtons()).toEqual([]);
  });

  it("chat'te defter varken: Karar Defteri orta alan sekmesini açar, Promote kartı açar, Eleştiri POST eder", async () => {
    const t = screenSetup({ session: chatSession(), ledger: ledger() });
    const open = async () => {
      fireEvent.click(await screen.findByRole("button", { name: "Diğer eylemler" }));
      return screen.getByRole("menu");
    };
    await screen.findByTestId("ledger-line");
    fireEvent.click(within(await open()).getByRole("menuitem", { name: "Karar Defteri" }));
    expect(shellSnapshot.tabs.map((x) => x.id)).toContain("ledger:s1");
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.click(within(await open()).getByRole("menuitem", { name: "Build'e aktar" }));
    expect(await screen.findByTestId("promote-card")).toBeInTheDocument();
    fireEvent.click(within(await open()).getByRole("menuitem", { name: /Eleştiri al/ }));
    await waitFor(() => expect(t.calls.some((c) => c.method === "POST" && c.url.endsWith("/critique"))).toBe(true));
  });

  it("menü ↓/↑ ile gezinir; dış tık kapatır; Sil onay kutusunu açar", async () => {
    screenSetup({ session: chatSession(), ledger: ledger() });
    fireEvent.click(await screen.findByRole("button", { name: "Diğer eylemler" }));
    const menu = screen.getByRole("menu");
    const items = within(menu).getAllByRole("menuitem").filter((x) => !(x as HTMLButtonElement).disabled);
    await waitFor(() => expect(document.activeElement).toBe(items[0]));
    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(document.activeElement).toBe(items[1]);
    fireEvent.keyDown(menu, { key: "ArrowUp" });
    fireEvent.keyDown(menu, { key: "ArrowUp" });
    expect(document.activeElement).toBe(items[items.length - 1]);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Diğer eylemler" }));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Oturumu sil" }));
    expect(await screen.findByRole("dialog", { name: "Oturumu sil" })).toBeInTheDocument();
  });

  it("eski Ask oturumunda menüde yalnız yeniden adlandır/arşivle/sil vardır; başlıkta eski etiketi", async () => {
    screenSetup({ mode: "ask" });
    fireEvent.click(await screen.findByRole("button", { name: "Diğer eylemler" }));
    expect(within(screen.getByRole("menu")).getAllByRole("menuitem").map((x) => x.textContent)).toEqual([
      "Yeniden adlandır",
      "Oturumu arşivle",
      "Oturumu sil",
    ]);
    expect(screen.getByTestId("legacy-tag")).toHaveTextContent("Ask (eski)");
  });
});

describe("Oturum komutları (Cmd+K)", () => {
  it("arşivle PATCH eder; arşivli oturumda 'etkinleştir' sunulur ve giriş kutusu kapanır", async () => {
    const t = screenSetup();
    await waitFor(() => expect(t.titles()).toContain("Oturumu arşivle"));
    t.run("Oturumu arşivle");
    await waitFor(() => expect(t.calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(t.calls.find((c) => c.method === "PATCH")!.body).toEqual({ status: "archived" });
    await waitFor(() => expect(t.onListChanged).toHaveBeenCalled());
  });

  it("arşivdeki oturumda komut 'etkinleştir' ve PATCH status=active gönderir; yazı alanı devre dışı", async () => {
    const t = screenSetup({ session: session({ status: "archived" }) });
    await waitFor(() => expect(t.titles()).toContain("Oturumu etkinleştir"));
    expect(screen.getByLabelText("Mesaj")).toBeDisabled();
    t.run("Oturumu etkinleştir");
    await waitFor(() => expect(t.calls.find((c) => c.method === "PATCH")?.body).toEqual({ status: "active" }));
  });

  it("oturumu sil: önce onay kutusu; Esc/Vazgeç silmez; onaylayınca DELETE ve seçim temizlenir", async () => {
    const t = screenSetup();
    await waitFor(() => expect(t.titles()).toContain("Oturumu sil"));
    t.run("Oturumu sil");
    const dlg = await screen.findByRole("dialog", { name: "Oturumu sil" });
    expect(dlg).toHaveTextContent("Aktarılmış proje/koşu etkilenmez");
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(t.calls.some((c) => c.method === "DELETE")).toBe(false);
    t.run("Oturumu sil");
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Vazgeç" }));
    expect(t.calls.some((c) => c.method === "DELETE")).toBe(false);
    t.run("Oturumu sil");
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Oturumu sil" }));
    await waitFor(() => expect(t.onSelect).toHaveBeenCalledWith(null));
    expect(t.calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
    expect(t.onListChanged).toHaveBeenCalled();
  });

  it("Ask: 'Dosya araçlarını kapat' ask_tools=false PATCH eder; proje çipi de aynı davranışı verir", async () => {
    const t = screenSetup({ mode: "ask" });
    await waitFor(() => expect(t.titles()).toContain("Dosya araçlarını kapat"));
    t.run("Dosya araçlarını kapat");
    await waitFor(() => expect(t.calls.find((c) => c.method === "PATCH")?.body).toEqual({ ask_tools: false }));
    fireEvent.click(await screen.findByTestId("project-chip"));
    await waitFor(() => expect(t.calls.filter((c) => c.method === "PATCH")).toHaveLength(2));
  });

  it("Design'da (projesiz eski oturum) proje çipi ve okuma anahtarı yoktur", async () => {
    const t = screenSetup();
    await waitFor(() => expect(t.titles()).toContain("Modeli değiştir"));
    expect(screen.queryByTestId("project-chip")).toBeNull();
    expect(t.titles().some((x) => x.startsWith("Dosya araçlarını"))).toBe(false);
  });

  it("'Modeli değiştir' komutu model seçiciyi açar; seçim PATCH /model gönderir", async () => {
    const t = screenSetup({ mode: "ask" });
    await waitFor(() => expect(t.titles()).toContain("Modeli değiştir"));
    t.run("Modeli değiştir");
    const picker = await screen.findByTestId("model-picker");
    fireEvent.click(await within(picker).findByRole("option", { name: /Sonnet 4/ }));
    await waitFor(() => expect(t.calls.some((c) => c.url.endsWith("/model"))).toBe(true));
    expect(t.calls.find((c) => c.url.endsWith("/model"))!.body).toEqual({ provider: "claude", model: "sonnet" });
  });

  it("'Eleştiri al' ve 'Build'e aktar' komutları yalnız Design + defter varken sunulur ve çalışır", async () => {
    const t = screenSetup({ ledger: ledger() });
    await waitFor(() => expect(t.titles()).toContain("Eleştiri al"));
    expect(t.titles()).toContain("Build'e aktar");
    t.run("Build'e aktar");
    expect(await screen.findByTestId("promote-card")).toBeInTheDocument();
    t.run("Eleştiri al");
    await waitFor(() => expect(t.calls.some((c) => c.method === "POST" && c.url.endsWith("/critique"))).toBe(true));
  });
});

describe("Oturum seçici ve oturum açma komutları", () => {
  it("seçici aktif ve arşiv oturumlarını listeler; seçim onSelect'e gider", async () => {
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      if (u.includes("status=archived")) return json(200, [session({ session_id: "old", title: "Eski" })]);
      if (u.includes("/api/sessions?")) return json(200, [session({ session_id: "a1", title: "Güncel" })]);
      if (u.endsWith("/providers/health")) return json(200, { server_time: "x", providers: [] });
      return json(200, []);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    const onSelect = vi.fn();
    render(
      <Env client={client}>
        <SessionScreen selected={null} onSelect={onSelect} onOpenRun={() => {}} />
      </Env>,
    );
    const select = await screen.findByRole("combobox", { name: "Oturum" });
    await waitFor(() => expect(within(select).getAllByRole("option")).toHaveLength(3));
    expect(within(select).getByRole("option", { name: /Güncel/ })).toBeInTheDocument();
    expect(within(select).getByRole("group", { name: "Arşiv" })).toHaveTextContent("Eski");
    fireEvent.change(select, { target: { value: "old" } });
    expect(onSelect).toHaveBeenCalledWith("old");
  });

  it("SessionCommands: 'Oturum aç: <ad>' ve 'Arşivden oturum aç' komutları oturumu birleşik panelde açar", async () => {
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      if (u.includes("status=archived")) return json(200, [session({ session_id: "old", title: "Eski", mode: "design" })]);
      if (u.includes("/api/sessions?")) return json(200, [session({ session_id: "a1", title: "Soru", mode: "ask" })]);
      return json(200, []);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    const registry = new CommandRegistry();
    render(
      <Env client={client} registry={registry}>
        <SessionCommands />
      </Env>,
    );
    const dispatch = vi.fn();
    const ctx = { shell: initialShellState(), dispatch, projects: [] };
    await waitFor(() => expect(registry.list(ctx).map((c) => c.title)).toEqual(["Oturum aç: Soru", "Arşivden oturum aç: Eski"]));
    act(() => registry.list(ctx)[0]!.run(ctx));
    expect(dispatch).toHaveBeenCalledWith({ type: "openSession", id: "a1" });
    act(() => registry.list(ctx)[1]!.run(ctx));
    expect(dispatch).toHaveBeenCalledWith({ type: "openSession", id: "old" });
  });

  it("yerleşik 'Yeni sohbet' komutu newChat gönderir; mod komutları (Ask/Design/Build) yoktur", () => {
    const registry = new CommandRegistry();
    registry.register(builtinCommands);
    const dispatch = vi.fn();
    const ctx = { shell: initialShellState(), dispatch, projects: [] };
    act(() => registry.list(ctx).find((c) => c.title === "Yeni sohbet")!.run(ctx));
    expect(dispatch).toHaveBeenLastCalledWith({ type: "newChat" });
    const titles = registry.list(ctx).map((c) => c.title);
    expect(titles.some((x) => /Mod değiştir|Yeni Ask oturumu|Yeni fikir taslağı/.test(x))).toBe(false);
  });
});

describe("PromoteCard kapatma", () => {
  it("onClose verilmezse 'Vazgeç' çıkmaz; verilirse çağrılır", () => {
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: vi.fn() as unknown as typeof fetch });
    const onClose = vi.fn();
    const { rerender } = render(
      <ApiContext.Provider value={client}>
        <PromoteCard session={session()} onOpenRun={() => {}} />
      </ApiContext.Provider>,
    );
    expect(screen.queryByRole("button", { name: "Vazgeç" })).toBeNull();
    rerender(
      <ApiContext.Provider value={client}>
        <PromoteCard session={session()} onOpenRun={() => {}} onClose={onClose} />
      </ApiContext.Provider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Vazgeç" }));
    expect(onClose).toHaveBeenCalled();
  });
});

describe("Faz 8 C2-F düzeltmeleri", () => {
  it("Cmd+K 'Dosya araçlarını' komutu yanıt akarken gizlenir, akış bitince yoktur/vardır", async () => {
    const busy = screenSetup({
      mode: "ask",
      inFlight: { turn_id: "a1", text_so_far: "x", offset: 1 },
    });
    await waitFor(() => expect(busy.titles()).toContain("Oturumu sil"));
    await screen.findByTestId("in-flight");
    expect(busy.titles().some((x) => x.startsWith("Dosya araçlarını"))).toBe(
      false,
    );
    busy.unmount();
    const idle = screenSetup({ mode: "ask" });
    await waitFor(() =>
      expect(idle.titles()).toContain("Dosya araçlarını kapat"),
    );
  });

  it("Ask'ta proje çipi okuma durumunu gösterir (açık/kapalı)", async () => {
    const on = screenSetup({
      mode: "ask",
      session: session({ mode: "ask", project_id: "p1", ask_tools: true }),
    });
    expect(await screen.findByTestId("project-chip")).toHaveTextContent("Proje: demo · okuma açık");
    on.unmount();
    screenSetup({
      mode: "ask",
      session: session({ mode: "ask", project_id: "p1", ask_tools: false }),
    });
    expect(await screen.findByTestId("project-chip")).toHaveTextContent("Proje: demo · okuma kapalı");
  });

  it("arşivli ve aktarılmış Design oturumunda üst çubukta 'Koşuyu aç'; promoted-line da tıklanabilir", async () => {
    const t = screenSetup({
      session: session({
        status: "archived",
        promoted_run_id: "run9",
        promoted_project_id: "pp",
      }),
      ledger: ledger(),
    });
    await waitFor(() => expect(t.slotButtons()).toEqual(["Koşuyu aç"]));
    fireEvent.click(within(t.slot).getByRole("button", { name: "Koşuyu aç" }));
    expect(t.onOpenRun).toHaveBeenCalledWith("run9", "pp");
    fireEvent.click(
      within(await screen.findByTestId("promoted-line")).getByRole("button"),
    );
    expect(t.onOpenRun).toHaveBeenCalledTimes(2);
  });

  it("arşivli oturumda 'Eleştiri al' ve 'Build'e aktar' komutları listelenmez", async () => {
    const t = screenSetup({
      session: session({ status: "archived" }),
      ledger: ledger(),
    });
    await waitFor(() => expect(t.titles()).toContain("Oturumu etkinleştir"));
    expect(t.titles()).not.toContain("Eleştiri al");
    expect(t.titles()).not.toContain("Build'e aktar");
  });

  it("defter yokken de 'Build'e aktar' komutu aktif oturumda sunulur (sunucu reddi kartta gösterilir)", async () => {
    const t = screenSetup({ ledger: null });
    await waitFor(() => expect(t.titles()).toContain("Build'e aktar"));
    t.run("Build'e aktar");
    expect(await screen.findByTestId("promote-card")).toBeInTheDocument();
  });

  it("akış başında oturum başlığı ve sağlayıcı/model tek satırda görünür", async () => {
    screenSetup({ session: session({ title: "Kasa tasarımı" }) });
    expect(await screen.findByTestId("session-header")).toHaveTextContent(
      "Kasa tasarımı · claude/opus",
    );
  });

  it("PromoteCard: koşu başlatılmadan aktarılınca 'Kapat' düğmesi kartı kapatır", async () => {
    const onClose = vi.fn();
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      if (u.endsWith("/promote/prepare"))
        return json(200, {
          plan_id: "p1",
          target_path: "/tmp/y",
          spec_path: "/tmp/y/s.md",
          will_init_git: false,
          will_register_project: false,
          will_write_project_yaml: false,
          spec_chars: 1,
          request_chars: 1,
          spec_truncated: false,
          warnings: [],
          summary_markdown: "",
        });
      return json(200, {
        spec_path: "/tmp/y/s.md",
        project_id: null,
        run_id: null,
        created_repo: false,
        spec_truncated: false,
      });
    });
    const client = new ApiClient({
      baseUrl: "http://x",
      token: () => "t",
      fetch: fetchFn as typeof fetch,
    });
    render(
      <ApiContext.Provider value={client}>
        <PromoteCard
          session={session()}
          onOpenRun={() => {}}
          onClose={onClose}
        />
      </ApiContext.Provider>,
    );
    fireEvent.change(
      screen.getByPlaceholderText("/Users/siz/projeler/yeni-proje"),
      { target: { value: "/tmp/y" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Planı hazırla" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "Onayla ve uygula" }),
    );
    const res = await screen.findByTestId("promote-result");
    fireEvent.click(within(res).getByRole("button", { name: "Kapat" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("oturum seçici: seçenekte proje adı; Cmd+K ile proje/taslak süzgeci API parametresiyle uygulanır ve temizlenir", async () => {
    const urls: string[] = [];
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      urls.push(u);
      if (u.endsWith("/api/projects"))
        return json(200, [{ id: "p1", name: "demo" }]);
      if (u.includes("status=active"))
        return json(200, [
          session({ session_id: "a1", title: "Güncel", project_id: "p1" }),
        ]);
      if (u.endsWith("/providers/health"))
        return json(200, { server_time: "x", providers: [] });
      return json(200, []);
    });
    const client = new ApiClient({
      baseUrl: "http://x",
      token: () => "t",
      fetch: fetchFn as typeof fetch,
    });
    const registry = new CommandRegistry();
    render(
      <Env client={client} registry={registry} projects={[{ id: "p1", name: "demo" } as ProjectInfo]}>
        <SessionScreen
          selected={null}
          onSelect={() => {}}
          onOpenRun={() => {}}
        />
      </Env>,
    );
    const select = await screen.findByRole("combobox", { name: "Oturum" });
    await waitFor(() =>
      expect(
        within(select).getByRole("option", { name: /Güncel — demo/ }),
      ).toBeInTheDocument(),
    );
    const ctx = { shell: initialShellState(), dispatch: vi.fn(), projects: [] };
    const run = (title: string) =>
      act(() =>
        registry
          .list(ctx)
          .find((c) => c.title === title)!
          .run(ctx),
      );
    expect(registry.list(ctx).map((c) => c.title)).not.toContain(
      "Süzgeci temizle",
    );
    run("Oturumları süz: demo");
    run("Yalnız taslaklar: aç");
    await waitFor(() =>
      expect(
        urls.some(
          (u) => u.includes("project_id=p1") && u.includes("drafts_only=true"),
        ),
      ).toBe(true),
    );
    expect(screen.getByTestId("session-filter")).toHaveTextContent(
      "süzgeç: demo · taslaklar",
    );
    // Her iki liste (aktif + arşiv) süzgeç parametrelerini taşır.
    for (const status of ["active", "archived"]) {
      await waitFor(() =>
        expect(
          urls.some(
            (u) =>
              u.includes(`status=${status}`) &&
              u.includes("project_id=p1") &&
              u.includes("drafts_only=true"),
          ),
        ).toBe(true),
      );
    }
    // Süzgeçsiz ilk istekler bu parametreleri taşımaz; proje listesi ayrıca çekilmez (useProjects).
    expect(
      urls.filter((u) => u.includes("/api/sessions?") && !u.includes("project_id")).length,
    ).toBeGreaterThan(0);
    expect(urls.filter((u) => u.endsWith("/api/projects"))).toHaveLength(0);
    run("Süzgeci temizle");
    await waitFor(() =>
      expect(screen.queryByTestId("session-filter")).toBeNull(),
    );
  });

  it("süzgeç seçili oturumu gizlediğinde seçici yanlış değer göstermez: seçili oturum ayrı seçenekle temsil edilir", async () => {
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      if (u.includes("/api/sessions?") && u.includes("status=active"))
        return json(200, u.includes("drafts_only=true") ? [] : [session({ session_id: "s1", title: "Seçili" })]);
      if (u.includes("/snapshot"))
        return json(200, { session: session({ session_id: "s1", title: "Seçili" }), turns: [], ledger: ledger({ revision: 1 }), last_seq: 0, in_flight: null, critiques: [] });
      return json(200, []);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    const registry = new CommandRegistry();
    render(
      <Env client={client} registry={registry}>
        <SessionScreen selected="s1" onSelect={() => {}} onOpenRun={() => {}} createSocket={(url) => new FakeSocket(url)} />
      </Env>,
    );
    const select = (await screen.findByRole("combobox", { name: "Oturum" })) as HTMLSelectElement;
    await waitFor(() => expect(within(select).getByRole("option", { name: /Seçili/ })).toBeInTheDocument());
    expect(select.value).toBe("s1");
    const ctx = { shell: initialShellState(), dispatch: vi.fn(), projects: [] };
    act(() => registry.list(ctx).find((c) => c.title === "Yalnız taslaklar: aç")!.run(ctx));
    await waitFor(() =>
      expect(within(select).getByRole("option", { name: "Seçili oturum (süzgeç dışında)" })).toBeInTheDocument(),
    );
    expect(select.value).toBe("s1");
    expect(select.selectedOptions[0]).toHaveTextContent("süzgeç dışında");
  });
});

describe("İngilizce: Session", () => {
  useEnglish();

  it("ChatPanel İngilizce çizilir", () => {
    render(<ChatHarness {...chatProps()} />);
    expect(screen.getByLabelText("Message")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
    expectEnglishUi();
  });

  it("LedgerPanel İngilizce çizilir ve düşürülen karar çoğulu doğru", () => {
    const dropped = (n: number) => ({ revision: 2, reason: "x", added: [], removed: [], dropped: Array.from({ length: n }, (_, i) => `k${i}`) });
    const en = ledger({ decided_items: ["Use SQLite"], rejected_ideas: ["Mongo"], open_questions: ["Auth?"], active_spec_markdown: "# Spec" });
    const { rerender } = render(<LedgerPanel ledger={en} revisions={[]} lastChange={dropped(1)} busy={false} onRevert={() => {}} />);
    expect(screen.getByText(/1 decision dropped/)).toBeInTheDocument();
    rerender(<LedgerPanel ledger={en} revisions={[]} lastChange={dropped(2)} busy={false} onRevert={() => {}} />);
    expect(screen.getByText(/2 decisions dropped/)).toBeInTheDocument();
    expectEnglishUi();
  });

  it("PromoteCard İngilizce çizilir", () => {
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: vi.fn() as unknown as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <PromoteCard session={session()} onOpenRun={vi.fn()} />
      </ApiContext.Provider>,
    );
    expect(screen.getByLabelText(/Initialize git if missing \(git init \+ first commit\)/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Prepare plan" })).toBeInTheDocument();
    expectEnglishUi();
  });
});

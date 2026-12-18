import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import { CommandRegistry, CommandRegistryContext } from "../../commands/registry";
import { ApiContext } from "../../hooks";
import { LabNavButton } from "../../layout/LabNavButton";
import { initialShellState, ShellProvider } from "../../layout/shellState";
import { shadowReasonLabel } from "../../lib/labels";
import { Lab } from "../Lab";

type Call = { method: string; url: string; body: unknown };
type Handler = (call: Call) => { status?: number; body: unknown } | undefined;

let registry: CommandRegistry;
/** Lab açıkken (view=lab) Cmd+K'de görünen komutlar. */
const labCommands = (view: "lab" | "workspace" = "lab") =>
  registry.list({ shell: initialShellState({ view }), dispatch: () => {}, projects: [] });
const runCommand = (id: string) => {
  const c = labCommands().find((x) => x.id === id);
  if (!c) throw new Error(`komut yok: ${id}`);
  act(() => c.run({ shell: initialShellState({ view: "lab" }), dispatch: () => {}, projects: [] }));
};

function setup(handlers: Record<string, Handler | { status?: number; body: unknown }>, opts: { strict?: boolean; withShell?: boolean } = {}) {
  const calls: Call[] = [];
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url).replace("http://x", "");
    const method = init?.method ?? "GET";
    const call: Call = { method, url: u, body: init?.body ? JSON.parse(String(init.body)) : undefined };
    calls.push(call);
    const key = Object.keys(handlers).find((k) => `${method} ${u}`.startsWith(k));
    const h = key ? handlers[key] : undefined;
    const r = typeof h === "function" ? h(call) : h;
    const res = r ?? { status: 200, body: {} };
    return new Response(JSON.stringify(res.body), {
      status: res.status ?? 200,
      headers: { "content-type": "application/json" },
    });
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  registry = new CommandRegistry();
  const tree = (
    <CommandRegistryContext.Provider value={registry}>
      <ApiContext.Provider value={client}>
        {opts.withShell ? (
          <ShellProvider>
            <LabNavButton className="nav" />
            <Lab />
          </ShellProvider>
        ) : (
          <Lab />
        )}
      </ApiContext.Provider>
    </CommandRegistryContext.Provider>
  );
  render(opts.strict ? <StrictMode>{tree}</StrictMode> : tree);
  return calls;
}

const rate = (k: number, n: number, insufficient = false) => ({
  k,
  n,
  value: n ? k / n : null,
  ci_low: n ? 0.58 : null,
  ci_high: n ? 0.84 : null,
  insufficient_data: insufficient,
});

const openTab = (name: string) => fireEvent.click(screen.getByRole("tab", { name }));
const policyDoc = { revision: "rev2", sha256: "abc", text: "x: 1" };
const err = (status: number, code: string, message: string) => ({ status, body: { code, message } });

describe("İstatistik sekmesi", () => {
  const snapshot = {
    project: null,
    window_days: 30,
    policy_revision: "rev2",
    params: { min_samples_display: 10 },
    slices: [
      { task_category: "bugfix", role: "worker", provider: "claude", model_name: "opus", calls: 40, fpy: rate(30, 40), success: rate(38, 40) },
      { task_category: "docs", role: "worker", provider: "codex", model_name: "x1", calls: 3, fpy: rate(2, 3), success: rate(3, 3) },
    ],
    tier_miss: { skip: rate(1, 20) },
    tier_miss_by_category: [],
    escalation_reasons: { max_attempts: 4 },
    escalation_by_category: [],
    provider_calls: [{ provider: "claude", calls: 50, failure_tags: { none: 45, timeout: 5 } }],
    circuit: [{ provider: "claude", opened: 2, by_reason: { quota_limit: 2 }, open_seconds: 600, open_since: null }],
    full_verify: [{ task_category: "bugfix", full_verifications: 12, recent_window: 20, recent_n: 12, recent_blocking: 0, zero_streak: 12 }],
    architect_timeout: rate(1, 30),
    skipped_rows: 0,
    snapshot_hash: "h",
  };

  it("oranı Wilson aralığıyla gösterir, az örnekli dilimde sayı göstermez", async () => {
    const calls = setup({ "GET /api/lab/stats": { body: snapshot } });
    openTab("İstatistik");
    const rows = await screen.findAllByTestId("slice-row");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("%75");
    expect(rows[0]).toHaveTextContent("%58–%84");
    expect(rows[1]).toHaveTextContent("yetersiz veri");
    expect(rows[1]).not.toHaveTextContent("%67");
    expect(screen.getByText(/^zaman aşımı:/)).toBeInTheDocument();
    expect(screen.getByText(/^Deneme hakkı bitti:/)).toBeInTheDocument();
    expect(calls.some((c) => c.url === "/api/lab/stats?days=30")).toBe(true);
  });

  it("süzgeç değişince istek parametreleri güncellenir", async () => {
    const calls = setup({ "GET /api/lab/stats": { body: snapshot } });
    openTab("İstatistik");
    await screen.findAllByTestId("slice-row");
    fireEvent.change(screen.getByLabelText("Proje adı"), { target: { value: "demo" } });
    fireEvent.click(screen.getByRole("button", { name: "Süz" }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("project=demo"))).toBe(true));
  });

  it("boş veri ve hata durumunu gösterir", async () => {
    setup({ "GET /api/lab/stats": { body: { skipped_rows: 0, snapshot_hash: "" } } });
    openTab("İstatistik");
    expect(await screen.findByText("Bu dönem için henüz istatistik yok.")).toBeInTheDocument();
  });

  it("istek hatasını gösterir", async () => {
    setup({ "GET /api/lab/stats": err(500, "internal", "patladı") });
    openTab("İstatistik");
    expect(await screen.findByRole("alert")).toHaveTextContent("patladı");
  });
});

describe("Gölge sekmesi", () => {
  const status = (enabled: boolean) => ({
    enabled,
    today_count: 1,
    max_per_day: 3,
    today_llm_calls: 2,
    queue_len: 1,
    running: null,
    last_skip_reason: "daily_cap",
  });
  const board = {
    items: [
      {
        experiment_id: "e1", run_id: "r", task_id: "T1", project_name: "demo", project_lang: "py",
        task_category: "bugfix", status: "dropped", status_reason: "queue_full", verify_tier: "light",
        candidate_tier_would_be: "full", primary_provider: "claude", primary_model: "opus",
        candidate_provider: "codex", candidate_model: "x1", winner: "none", created_at: "2026-12-13T10:00:00Z",
      },
    ],
    total: 1,
    skipped_rows: 0,
    leaderboard: [
      { candidate_provider: "codex", candidate_model: "x1", primary_provider: "claude", primary_model: "opus", task_category: "bugfix", n: 25, parity: rate(20, 25), candidate_fpy: rate(18, 25), primary_fpy: rate(20, 25), mcnemar_p: 0.0321, median_token_ratio: 1.25, token_ratio_n: 20, tier_mismatch: 2, insufficient_data: false },
      { candidate_provider: "codex", candidate_model: "x1", primary_provider: "claude", primary_model: "opus", task_category: "docs", n: 3, parity: rate(2, 3), candidate_fpy: rate(2, 3), primary_fpy: rate(2, 3), mcnemar_p: 0.5, median_token_ratio: 1, token_ratio_n: 3, tier_mismatch: 0, insufficient_data: true },
    ],
  };

  it("durum, liderlik tablosu ve deney listesini gösterir", async () => {
    setup({
      "GET /api/lab/shadow/status": { body: status(true) },
      "GET /api/lab/shadow?": { body: board },
      "GET /api/lab/policy": { body: policyDoc },
    });
    openTab("Gölge");
    expect(await screen.findByText("1 / 3 (günlük sınır)")).toBeInTheDocument();
    expect(screen.getByText("günlük sınıra ulaşıldı")).toBeInTheDocument();
    const rows = await screen.findAllByTestId("leader-row");
    expect(rows[0]).toHaveTextContent("0,032");
    expect(rows[0]).toHaveTextContent("1,25×");
    expect(rows[1]).toHaveTextContent("yetersiz veri");
    expect(screen.getByText(/kuyruk dolu/)).toBeInTheDocument();
    expect(screen.getByText(/kademe farkı/)).toBeInTheDocument();
  });

  it("boş listeyi gösterir", async () => {
    setup({
      "GET /api/lab/shadow/status": { body: status(false) },
      "GET /api/lab/shadow?": { body: { items: [], total: 0, skipped_rows: 0, leaderboard: [] } },
      "GET /api/lab/policy": { body: policyDoc },
    });
    openTab("Gölge");
    expect(await screen.findByText("Henüz karşılaştırma yok.")).toBeInTheDocument();
    expect(screen.getByText("Kayıt yok.")).toBeInTheDocument();
  });

  it("aç/kapa onay kutusundan sonra tek istek atar", async () => {
    const calls = setup({
      "GET /api/lab/shadow/status": { body: status(false) },
      "GET /api/lab/shadow?": { body: board },
      "GET /api/lab/policy": { body: policyDoc },
      "POST /api/lab/shadow/toggle": { body: { revision: { revision: "rev3" }, document: policyDoc } },
    });
    openTab("Gölge");
    const btn = await screen.findByRole("button", { name: "Gölgeyi aç" });
    await waitFor(() => expect(btn).toBeEnabled());
    fireEvent.click(btn);
    const dlg = await screen.findByRole("dialog");
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
    fireEvent.click(within(dlg).getByRole("button", { name: "Aç" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1));
    const post = calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({ enabled: true, base_revision: "rev2", base_sha256: "abc" });
    expect(await screen.findByText("Gölge deneyleri açıldı.")).toBeInTheDocument();
  });

  async function openShadowDialog() {
    openTab("Gölge");
    const btn = await screen.findByRole("button", { name: "Gölgeyi aç" });
    await waitFor(() => expect(btn).toBeEnabled());
    btn.focus();
    fireEvent.click(btn);
    return screen.findByRole("dialog");
  }
  const shadowHandlers = {
    "GET /api/lab/shadow/status": { body: status(false) },
    "GET /api/lab/shadow?": { body: board },
    "GET /api/lab/policy": { body: policyDoc },
    "POST /api/lab/shadow/toggle": { body: { revision: { revision: "rev3" }, document: policyDoc } },
  };

  it("onay kutusu açılmadan önce politika taze okunur", async () => {
    const calls = setup(shadowHandlers);
    openTab("Gölge");
    const btn = await screen.findByRole("button", { name: "Gölgeyi aç" });
    await waitFor(() => expect(btn).toBeEnabled());
    const before = calls.filter((c) => c.url === "/api/lab/policy").length;
    fireEvent.click(btn);
    await screen.findByRole("dialog");
    expect(calls.filter((c) => c.url === "/api/lab/policy").length).toBe(before + 1);
  });

  it("toggle'a giden base_revision taze GET'ten gelir (ilk yükleme değil)", async () => {
    let gets = 0;
    const calls = setup({
      ...shadowHandlers,
      "GET /api/lab/policy": () => ({ body: ++gets === 1 ? policyDoc : { revision: "rev9", sha256: "zzz", text: "x: 2" } }),
    });
    openTab("Gölge");
    const btn = await screen.findByRole("button", { name: "Gölgeyi aç" });
    await waitFor(() => expect(btn).toBeEnabled());
    fireEvent.click(btn);
    const dlg = await screen.findByRole("dialog");
    fireEvent.click(within(dlg).getByRole("button", { name: "Aç" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1));
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ enabled: true, base_revision: "rev9", base_sha256: "zzz" });
  });

  it("onay düğmesine çift tıklamada tek POST gider", async () => {
    const calls = setup(shadowHandlers);
    const dlg = await openShadowDialog();
    const ok = within(dlg).getByRole("button", { name: "Aç" });
    fireEvent.click(ok);
    fireEvent.click(ok);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
  });

  it("Escape kutuyu kapatır, odak açılışta Vazgeç'tedir, istek gitmez", async () => {
    const calls = setup(shadowHandlers);
    const dlg = await openShadowDialog();
    expect(within(dlg).getByRole("button", { name: "Vazgeç" })).toHaveFocus();
    expect(dlg).toHaveAttribute("aria-labelledby");
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Gölgeyi aç" })).toHaveFocus();
  });

  it("Vazgeç hiç yazma isteği göndermez; Tab odağı kutuda tutar", async () => {
    const calls = setup(shadowHandlers);
    const dlg = await openShadowDialog();
    const cancel = within(dlg).getByRole("button", { name: "Vazgeç" });
    const ok = within(dlg).getByRole("button", { name: "Aç" });
    ok.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(cancel).toHaveFocus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(ok).toHaveFocus();
    fireEvent.click(cancel);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });

  it("yetersiz veri yalnız daemon bayrağından gelir; süzgeç ofseti sıfırlar", async () => {
    const many = { ...board, total: 60 };
    const calls = setup({
      ...shadowHandlers,
      "GET /api/lab/shadow?": (c: Call) => ({
        body: {
          ...many,
          leaderboard: [{ ...board.leaderboard[0], n: 4, insufficient_data: false }],
          items: c.url.includes("offset=25") ? [] : board.items,
        },
      }),
    });
    openTab("Gölge");
    const rows = await screen.findAllByTestId("leader-row");
    expect(rows[0]).not.toHaveTextContent("yetersiz veri");
    fireEvent.click(await screen.findByRole("button", { name: "Sonraki" }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("offset=25"))).toBe(true));
    fireEvent.change(screen.getByLabelText("Proje adı"), { target: { value: "demo" } });
    fireEvent.click(screen.getByRole("button", { name: "Süz" }));
    await waitFor(() => {
      const last = [...calls].reverse().find((c) => c.url.startsWith("/api/lab/shadow?"));
      expect(last?.url).toContain("project=demo");
      expect(last?.url).not.toContain("offset=25");
    });
  });

  it("409 → yenileme mesajı, kutu açık kalır", async () => {
    setup({
      "GET /api/lab/shadow/status": { body: status(true) },
      "GET /api/lab/shadow?": { body: board },
      "GET /api/lab/policy": { body: policyDoc },
      "POST /api/lab/shadow/toggle": err(409, "conflict", "sha"),
    });
    openTab("Gölge");
    const btn = await screen.findByRole("button", { name: "Gölgeyi kapat" });
    await waitFor(() => expect(btn).toBeEnabled());
    fireEvent.click(btn);
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Kapat" }));
    expect(await within(screen.getByRole("dialog")).findByRole("alert")).toHaveTextContent("başka yerde değişti");
  });
});

describe("Danışman sekmesi", () => {
  const mut = (id: string, group: string | null, path: string, old: string | null, nw: string) => ({
    mutation_id: id, group_id: group, rule_id: "R1", yaml_path: path, old_value: old, new_value: nw,
    supporting_metric: "ilk geçiş %90", window: "30 gün", based_on_policy_revision: "rev2",
    expected_impact: "daha az token", risk: "düşük", rollback_hint: "geri al",
  });
  const report = {
    report_id: "rp1",
    based_on_policy_revision: "rev2",
    snapshot_hash: "h",
    executive_summary: "Hafif denetim yeterli görünüyor.",
    mutations: [
      mut("m1", null, "verification.skip_max_lines", "5", "10"),
      mut("m2", "g1", "verification.a", "1", "2"),
      mut("m3", "g1", "verification.b", null, "3"),
    ],
    context_suggestions: [],
    warnings: [],
    insufficient_data_slices: 2,
  };
  const revs = {
    items: [
      { revision: "rev2", applied_at: "2026-12-13T10:00:00Z", source: "advisor", file_sha256: "a", summary: "son", diff: [{ yaml_path: "p.q", old_value: "1", new_value: "2" }] },
      { revision: "rev1", applied_at: "2026-12-12T10:00:00Z", source: "manual_toggle", file_sha256: "b", summary: "ilk", diff: [] },
    ],
  };
  const base = {
    "POST /api/lab/advisor/analyze": { body: report },
    "GET /api/lab/policy/revisions": { body: revs },
    "GET /api/lab/policy": { body: policyDoc },
  };

  async function analyze() {
    openTab("Danışman");
    fireEvent.click(await screen.findByRole("button", { name: "Analiz et" }));
    await screen.findByText("Hafif denetim yeterli görünüyor.");
  }

  it("öneriler listelenir; 'hepsini uygula' düğmesi yoktur", async () => {
    setup(base);
    await analyze();
    expect(screen.getAllByTestId("mutation-single")).toHaveLength(1);
    expect(screen.getAllByTestId("mutation-group")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /hepsini/i })).toBeNull();
    expect(screen.getByRole("button", { name: "Uygula" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Grubu uygula" })).toBeInTheDocument();
    expect(screen.getByText(/2 dilimde veri yetersiz/)).toBeInTheDocument();
  });

  it("tek öneri: fark gösterilir, onayda tek istek gider", async () => {
    const calls = setup({
      ...base,
      "POST /api/lab/policy/apply": { body: { revision: { revision: "rev3" }, document: policyDoc } },
    });
    await analyze();
    fireEvent.click(screen.getByRole("button", { name: "Uygula" }));
    const dlg = await screen.findByRole("dialog");
    expect(dlg).toHaveTextContent("verification.skip_max_lines");
    expect(dlg).toHaveTextContent("5");
    expect(dlg).toHaveTextContent("10");
    expect(calls.filter((c) => c.method === "POST" && c.url.includes("apply"))).toHaveLength(0);
    fireEvent.click(within(dlg).getByRole("button", { name: "Onayla ve uygula" }));
    await screen.findByText(/Değişiklik uygulandı/);
    const applies = calls.filter((c) => c.url === "/api/lab/policy/apply");
    expect(applies).toHaveLength(1);
    expect(applies[0]?.body).toEqual({
      report_id: "rp1", mutation_ids: ["m1"], group_id: null, base_revision: "rev2", base_sha256: "abc",
    });
  });

  it("hazırlık kilidi: Uygula'ya çift tıklamada tek taze politika okuması yapılır", async () => {
    const calls = setup(base);
    await analyze();
    const before = calls.filter((c) => c.url === "/api/lab/policy").length;
    const btn = screen.getByRole("button", { name: "Uygula" });
    fireEvent.click(btn);
    fireEvent.click(btn);
    await screen.findByRole("dialog");
    expect(calls.filter((c) => c.url === "/api/lab/policy").length).toBe(before + 1);
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
  });

  it("uygulama başarısında tetikleyen düğme devre dışı kalsa da odak bildirime taşınır", async () => {
    setup({
      ...base,
      "POST /api/lab/policy/apply": { body: { revision: { revision: "rev3" }, document: policyDoc } },
    });
    await analyze();
    const trigger = screen.getByRole("button", { name: "Uygula" });
    trigger.focus();
    fireEvent.click(trigger);
    const dlg = await screen.findByRole("dialog");
    fireEvent.click(within(dlg).getByRole("button", { name: "Onayla ve uygula" }));
    const note = await screen.findByText(/Değişiklik uygulandı/);
    await waitFor(() => expect(screen.getByRole("button", { name: "Uygulandı" })).toBeDisabled());
    expect(note).toHaveAttribute("tabindex", "-1");
    await waitFor(() => expect(note).toHaveFocus());
  });

  it("grup tek istekle uygulanır", async () => {
    const calls = setup({
      ...base,
      "POST /api/lab/policy/apply": { body: { revision: { revision: "rev3" }, document: policyDoc } },
    });
    await analyze();
    fireEvent.click(screen.getByRole("button", { name: "Grubu uygula" }));
    const dlg = await screen.findByRole("dialog");
    expect(dlg).toHaveTextContent("verification.a");
    expect(dlg).toHaveTextContent("verification.b");
    fireEvent.click(within(dlg).getByRole("button", { name: "Onayla ve uygula" }));
    await screen.findByText(/Değişiklik uygulandı/);
    const applies = calls.filter((c) => c.url === "/api/lab/policy/apply");
    expect(applies).toHaveLength(1);
    expect(applies[0]?.body).toMatchObject({ mutation_ids: ["m2", "m3"], group_id: "g1" });
  });

  it("409 → yenile mesajı, 422 → hata metni", async () => {
    let n = 0;
    setup({
      ...base,
      "POST /api/lab/policy/apply": () => (n++ === 0 ? err(409, "conflict", "eski") : err(422, "config_invalid", "değer geçersiz")),
    });
    await analyze();
    fireEvent.click(screen.getByRole("button", { name: "Uygula" }));
    let dlg = await screen.findByRole("dialog");
    fireEvent.click(within(dlg).getByRole("button", { name: "Onayla ve uygula" }));
    expect(await within(dlg).findByRole("alert")).toHaveTextContent("başka yerde değişti");
    fireEvent.click(within(dlg).getByRole("button", { name: "Onayla ve uygula" }));
    await waitFor(() => expect(within(dlg).getByRole("alert")).toHaveTextContent("değer geçersiz"));
    dlg = screen.getByRole("dialog");
    expect(dlg).toBeInTheDocument();
  });

  it("analiz hatasını gösterir", async () => {
    setup({ ...base, "POST /api/lab/advisor/analyze": err(500, "internal", "çöktü") });
    openTab("Danışman");
    fireEvent.click(await screen.findByRole("button", { name: "Analiz et" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("çöktü");
  });

  it("revizyon geçmişi: geri al onayla; güncel revizyon geri alınamaz", async () => {
    const calls = setup({
      ...base,
      "POST /api/lab/policy/rollback/rev1": { body: { revision: { revision: "rev3" }, document: policyDoc } },
    });
    openTab("Danışman");
    expect(await screen.findAllByTestId("revision-row")).toHaveLength(2);
    await waitFor(() => expect(screen.getByRole("button", { name: "Geri al: rev2" })).toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "Geri al: rev1" }));
    const dlg = await screen.findByRole("dialog");
    fireEvent.click(within(dlg).getByRole("button", { name: "Onayla ve geri al" }));
    await screen.findByText(/geri yüklendi/);
    const rb = calls.filter((c) => c.url === "/api/lab/policy/rollback/rev1");
    expect(rb).toHaveLength(1);
    expect(rb[0]?.body).toEqual({ base_revision: "rev2", base_sha256: "abc" });
  });
});

describe("Lab sekme klavyesi", () => {
  it("Ok tuşları, Home ve End sekmeler arasında gezdirir; panel odaklanabilir", () => {
    setup({});
    const tab = (n: string) => screen.getByRole("tab", { name: n });
    tab("Genel").focus();
    fireEvent.keyDown(tab("Genel"), { key: "ArrowRight" });
    expect(tab("İstatistik")).toHaveFocus();
    expect(tab("İstatistik")).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(tab("İstatistik"), { key: "End" });
    expect(tab("Danışman")).toHaveFocus();
    fireEvent.keyDown(tab("Danışman"), { key: "ArrowRight" });
    expect(tab("Genel")).toHaveFocus(); // başa sarar
    fireEvent.keyDown(tab("Genel"), { key: "ArrowLeft" });
    expect(tab("Danışman")).toHaveFocus(); // sona sarar
    fireEvent.keyDown(tab("Danışman"), { key: "Home" });
    expect(tab("Genel")).toHaveFocus();
    expect(tab("Genel")).toHaveAttribute("tabindex", "0");
    expect(tab("Danışman")).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("tabpanel")).toHaveAttribute("tabindex", "0");
  });
});

describe("Danışman sonucu sol şerit noktasını belirler (C3-F)", () => {
  const mut = (id: string, group: string | null) => ({
    mutation_id: id, group_id: group, rule_id: "R1", yaml_path: `a.${id}`, old_value: "1", new_value: "2",
    supporting_metric: "m", window: "30 gün", based_on_policy_revision: "rev2",
    expected_impact: "e", risk: "r", rollback_hint: "h",
  });
  const report = (mutations: unknown[]) => ({
    report_id: "rp1", based_on_policy_revision: "rev2", snapshot_hash: "h", executive_summary: "Özet.",
    mutations, context_suggestions: [], warnings: [], insufficient_data_slices: 0,
  });
  const common = {
    "GET /api/lab/policy/revisions": { body: { items: [] } },
    "GET /api/lab/policy": { body: policyDoc },
    "POST /api/lab/policy/apply": { body: { revision: { revision: "rev3" }, document: policyDoc } },
  };

  it("analizden önce nokta yok; analiz sonrası yanar; öneri uygulandıkça söner (kalıcı yanmaz)", async () => {
    const calls = setup({ ...common, "POST /api/lab/advisor/analyze": { body: report([mut("m1", null), mut("m2", "g1")]) } }, { withShell: true });
    expect(screen.queryByTestId("lab-pending-dot")).toBeNull();
    openTab("Danışman");
    fireEvent.click(await screen.findByRole("button", { name: "Analiz et" }));
    await screen.findByText("Özet.");
    expect(await screen.findByTestId("lab-pending-dot")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Uygula" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Onayla ve uygula" }));
    await screen.findByText(/Değişiklik uygulandı/);
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.getByTestId("lab-pending-dot")).toBeInTheDocument(); // grup hâlâ bekliyor
    fireEvent.click(screen.getByRole("button", { name: "Grubu uygula" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Onayla ve uygula" }));
    await waitFor(() => expect(screen.queryByTestId("lab-pending-dot")).toBeNull());
    expect(calls.filter((c) => c.url === "/api/lab/advisor/analyze")).toHaveLength(1);
  });

  it("öneri yoksa nokta yanmaz", async () => {
    setup({ ...common, "POST /api/lab/advisor/analyze": { body: report([]) } }, { withShell: true });
    openTab("Danışman");
    fireEvent.click(await screen.findByRole("button", { name: "Analiz et" }));
    await screen.findByText("Özet.");
    expect(screen.queryByTestId("lab-pending-dot")).toBeNull();
  });

  it("Lab açılırken / sekmeler arasında gezinirken analiz kendiliğinden çağrılmaz", async () => {
    const calls = setup({ ...common, "POST /api/lab/advisor/analyze": { body: report([mut("m1", null)]) } }, { withShell: true });
    openTab("Danışman");
    await screen.findByRole("button", { name: "Analiz et" });
    openTab("Genel");
    expect(calls.filter((c) => c.url === "/api/lab/advisor/analyze")).toHaveLength(0);
    expect(screen.queryByTestId("lab-pending-dot")).toBeNull();
  });

  it("StrictMode'da Cmd+K analizi tek istek gönderir (m3)", async () => {
    const calls = setup({ ...common, "POST /api/lab/advisor/analyze": { body: report([]) } }, { strict: true });
    runCommand("lab.advisor.analyze");
    await screen.findByText("Özet.");
    expect(calls.filter((c) => c.url === "/api/lab/advisor/analyze")).toHaveLength(1);
  });
});

describe("Lab görsel dil ve Cmd+K komutları (Faz 8 C3)", () => {
  const board = (rows: object[]) => ({ items: [], total: 0, skipped_rows: 0, leaderboard: rows });
  const lb = (over: object) => ({
    candidate_provider: "codex", candidate_model: "x1", primary_provider: "claude", primary_model: "opus",
    task_category: "bugfix", n: 40, parity: rate(30, 40), candidate_fpy: rate(30, 40), primary_fpy: rate(20, 40),
    mcnemar_p: 0.01, median_token_ratio: 1, token_ratio_n: 30, tier_mismatch: 0, insufficient_data: false, ...over,
  });
  const shadowBase = (rows: object[]) => ({
    "GET /api/lab/shadow/status": { body: { enabled: true, today_count: 0, max_per_day: 3, today_llm_calls: 0, queue_len: 0, running: null, last_skip_reason: null } },
    "GET /api/lab/shadow?": { body: board(rows) },
    "GET /api/lab/policy": { body: policyDoc },
  });

  it("anlamlı iyileşme yeşil, anlamlı gerileme kırmızı; anlamsız/yetersiz nötr", async () => {
    setup(
      shadowBase([
        lb({ task_category: "bugfix" }),
        lb({ task_category: "docs", candidate_fpy: rate(10, 40), primary_fpy: rate(30, 40) }),
        lb({ task_category: "refactor", mcnemar_p: 0.4 }),
        lb({ task_category: "test", insufficient_data: true }),
      ]),
    );
    openTab("Gölge");
    const rows = await screen.findAllByTestId("leader-row");
    const cell = (i: number) => rows[i]?.querySelector("[data-significance]") ?? null;
    expect(cell(0)).toHaveAttribute("data-significance", "better");
    expect(cell(0)).toHaveClass("text-signal-green");
    expect(cell(1)).toHaveAttribute("data-significance", "worse");
    expect(cell(1)).toHaveClass("text-signal-red");
    expect(cell(2)).toBeNull();
    expect(cell(3)).toBeNull();
  });

  it("onay bekleyen öneri kehribar çerçeveli; uygulanınca nötre döner ve sayaç düşer", async () => {
    setup({
      "POST /api/lab/advisor/analyze": {
        body: {
          report_id: "rp1", based_on_policy_revision: "rev2", snapshot_hash: "h", executive_summary: "özet",
          mutations: [{ mutation_id: "m1", group_id: null, rule_id: "R1", yaml_path: "a.b", old_value: "1", new_value: "2", supporting_metric: "m", window: "30 gün", based_on_policy_revision: "rev2", expected_impact: "e", risk: "r", rollback_hint: "h" }],
          context_suggestions: [], warnings: [], insufficient_data_slices: 0,
        },
      },
      "GET /api/lab/policy/revisions": { body: { items: [] } },
      "GET /api/lab/policy": { body: policyDoc },
      "POST /api/lab/policy/apply": { body: { revision: { revision: "rev3" }, document: policyDoc } },
    });
    openTab("Danışman");
    fireEvent.click(await screen.findByRole("button", { name: "Analiz et" }));
    const card = await screen.findByTestId("mutation-single");
    expect(card).toHaveClass("border-signal-amber/40");
    expect(screen.getByTestId("pending-count")).toHaveTextContent("1 öneri onayınızı bekliyor");
    fireEvent.click(screen.getByRole("button", { name: "Uygula" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Onayla ve uygula" }));
    await screen.findByText(/Değişiklik uygulandı/);
    expect(screen.getByTestId("mutation-single")).not.toHaveClass("border-signal-amber/40");
    expect(screen.queryByTestId("pending-count")).toBeNull();
  });

  it("renkli (zinc/sky/emerald/rose/violet/indigo/blue/amber-NNN) sınıf kalmamıştır", async () => {
    const { container } = (() => {
      setup(shadowBase([lb({})]));
      return { container: document.body };
    })();
    openTab("Gölge");
    await screen.findAllByTestId("leader-row");
    expect(container.innerHTML).not.toMatch(/\b(zinc|sky|emerald|rose|violet|indigo|blue|amber|red|green|slate|gray)-\d{2,3}\b/);
  });

  it("komutlar yalnız Lab görünümünde listelenir; dönem komutu isteği günceller, yenile yeniden yükler", async () => {
    const calls = setup({ "GET /api/lab/stats": { body: { slices: [], skipped_rows: 0, snapshot_hash: "" } } });
    expect(labCommands("workspace")).toHaveLength(0);
    expect(labCommands().map((c) => c.id)).toEqual(
      expect.arrayContaining(["lab.refresh", "lab.filter.clear", "lab.days.7", "lab.tab.stats", "lab.advisor.analyze"]),
    );
    runCommand("lab.tab.stats");
    await screen.findByText("Bu dönem için henüz istatistik yok.");
    const before = calls.filter((c) => c.url.startsWith("/api/lab/stats")).length;
    runCommand("lab.refresh");
    await waitFor(() => expect(calls.filter((c) => c.url.startsWith("/api/lab/stats")).length).toBe(before + 1));
    runCommand("lab.days.7");
    await waitFor(() => expect(calls.some((c) => c.url === "/api/lab/stats?days=7")).toBe(true));
    runCommand("lab.filter.clear");
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/lab/stats?days=30").length).toBeGreaterThan(1));
  });

  it("'Danışman analizini çalıştır' komutu sekmeyi açar ve analizi tek kez çalıştırır", async () => {
    const calls = setup({
      "POST /api/lab/advisor/analyze": { body: { report_id: "r", based_on_policy_revision: "rev2", snapshot_hash: "h", executive_summary: "Komutla geldi.", mutations: [], insufficient_data_slices: 0 } },
      "GET /api/lab/policy/revisions": { body: { items: [] } },
      "GET /api/lab/policy": { body: policyDoc },
    });
    runCommand("lab.advisor.analyze");
    expect(await screen.findByText("Komutla geldi.")).toBeInTheDocument();
    expect(calls.filter((c) => c.url === "/api/lab/advisor/analyze")).toHaveLength(1);
    openTab("Genel");
    openTab("Danışman");
    await screen.findByRole("button", { name: "Analiz et" });
    expect(calls.filter((c) => c.url === "/api/lab/advisor/analyze")).toHaveLength(1);
  });
});

describe("gölge neden etiketleri", () => {
  it("bilinen ve değişken nedenleri Türkçeleştirir", () => {
    expect(shadowReasonLabel("primary_work")).toContain("asıl iş");
    expect(shadowReasonLabel("worker_timeout")).toContain("timeout");
    expect(shadowReasonLabel("exception:ValueError")).toContain("ValueError");
    expect(shadowReasonLabel(null)).toBe("—");
  });
});

describe("AI Lab benchmark", () => {
  const models = ["qwen3.5:4b", "qwen3.5:9b"];
  const snapshot = {
    started_at: "2026-12-18T09:01:00Z",
    load_ms: { "qwen3.5:4b": 3200 },
    results: models.map((model, i) => ({
      model, task: "logic", expected: "Ece,Can", answer: i ? "Can,Ece" : "Ece,Can",
      correct: i === 0, duration_ms: i ? 1245 : 610, tokens_in: 34, tokens_out: 8, error: null,
    })),
  };

  it("iki farklı modeli çalıştırır, geçmişi ve yanlış yanıtı gösterir", async () => {
    let ran = false;
    const calls = setup({
      "GET /api/lab/benchmarks": () => ({ body: { models, running: false, runs: ran ? [snapshot] : [] } }),
      "POST /api/lab/benchmarks": () => { ran = true; return { body: snapshot }; },
    });
    openTab("Benchmark");
    const second = await screen.findByLabelText("Model B");
    expect(second).toHaveValue(models[1]);
    expect(within(second).queryByRole("option", { name: models[0] })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Testi başlat" }));
    expect(await screen.findByText("Beklenen · Ece,Can")).toBeInTheDocument();
    expect(screen.getByText("3200 ms")).toBeInTheDocument();
    expect(screen.getByLabelText("Test geçmişi")).toHaveValue(snapshot.started_at);
    expect(calls.filter((c) => c.method === "POST")).toEqual([
      { method: "POST", url: "/api/lab/benchmarks", body: { models, suite: "engineering50" } },
    ]);
  });

  it("mühendislik sorularını kategori ve hataya göre süzer", async () => {
    const run = { ...snapshot, suite: "engineering50", results: snapshot.results.flatMap(r => [
      { ...r, task: "sql-01", question: "SQL örneği" },
      { ...r, task: "git-01", question: "Git örneği", correct: true },
    ]) };
    setup({ "GET /api/lab/benchmarks": { body: { models, running: false, runs: [run] } } });
    openTab("Benchmark");
    fireEvent.click(await screen.findByText("sql-01"));
    expect(screen.getByText("SQL örneği")).toBeVisible();
    fireEvent.click(screen.getByLabelText("En az bir yanlış veya hata"));
    expect(screen.queryByText("git-01")).toBeNull();
    fireEvent.change(screen.getByLabelText("Kategori"), { target: { value: "git" } });
    expect(screen.queryByText("sql-01")).toBeNull();
  });

  it("Python paketini açık seçimle çalıştırır, hatalı kodu ve test sonuçlarını gösterir", async () => {
    const run = { ...snapshot, suite: "python12", results: snapshot.results.map((r, i) => ({
      ...r, task: "fix-01", question: "Fonksiyonu düzelt", expected: "5/5", tests_total: 5,
      tests_passed: i ? 3 : 5, test_ms: 48, answer: "def solve(): return " + i,
    })) };
    const calls = setup({
      "GET /api/lab/benchmarks": { body: { models, running: false, runs: [run] } },
      "POST /api/lab/benchmarks": { body: run },
    });
    openTab("Benchmark");
    const suite = await screen.findByLabelText("Test paketi");
    expect(suite).toHaveValue("engineering50");
    fireEvent.change(suite, { target: { value: "python12" } });
    expect(screen.getByText(/python:3.12-slim/)).toBeVisible();
    expect(screen.getByText("3/5")).toBeVisible();
    fireEvent.click(screen.getByText("fix-01"));
    expect(screen.getByText("def solve(): return 1")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Testi başlat" }));
    await waitFor(() => expect(calls).toContainEqual({
      method: "POST", url: "/api/lab/benchmarks", body: { models, suite: "python12" },
    }));
  });

  it("mevcut test sırasında ikinci bir test başlatmaz", async () => {
    setup({ "GET /api/lab/benchmarks": { body: { models, running: true, runs: [] } } });
    openTab("Benchmark");
    expect(await screen.findByText("Test sürüyor…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Testi başlat" })).toBeDisabled();
  });

  it("tek model ve istek hatasını destekler", async () => {
    const calls = setup({
      "GET /api/lab/benchmarks": { body: { models, running: false, runs: [] } },
      "POST /api/lab/benchmarks": err(500, "internal", "test başarısız"),
    });
    openTab("Benchmark");
    fireEvent.change(await screen.findByLabelText("Test paketi"), { target: { value: "quick" } });
    fireEvent.change(await screen.findByLabelText("Model B"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Testi başlat" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("test başarısız");
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ models: [models[0]], suite: "quick" });
  });
});

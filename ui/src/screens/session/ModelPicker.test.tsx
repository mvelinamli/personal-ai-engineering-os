import { useState } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ModelCatalog } from "../../api/types";
import { expectEnglishUi, useEnglish } from "../../test/en";
import {
  buildSections,
  enabledOptions,
  LAST_MODEL_KEY,
  readLastModel,
  writeLastModel,
  type ModelChoice,
} from "./chatPrefs";
import { ModelPicker } from "./ModelPicker";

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
      provider: "ollama", driver: "openai_compatible_http", family: "local", kind: "local", health: "ok",
      capabilities: { read_project: false, stream: true, json_schema: false },
      models: [{ alias: "qwen3:8b", model_id: "qwen3:8b", label: "qwen3:8b", source: "discovered", default: false }],
      error: null,
    },
    {
      provider: "codex", driver: "openai_codex_cli", family: "openai", kind: "subscription", health: "open",
      capabilities: { read_project: true, stream: false, json_schema: true },
      models: [{ alias: "gpt5", model_id: "gpt-5", label: "GPT-5", source: "config", default: true }],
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

function Harness({ initial = null, onSelect }: { initial?: ModelChoice | null; onSelect?: (c: ModelChoice) => void }) {
  const [v, setV] = useState<ModelChoice | null>(initial);
  return (
    <>
      <button type="button">dışarı</button>
      <ModelPicker
        catalog={CATALOG}
        loading={false}
        error={null}
        value={v}
        onSelect={(c) => {
          setV(c);
          onSelect?.(c);
        }}
      />
    </>
  );
}

const trigger = () => screen.getByRole("button", { name: /^Model:/ });
const open = () => fireEvent.click(trigger());
const search = () => screen.getByRole("combobox", { name: "Model ara" });

afterEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

describe("ModelPicker", () => {
  it("düğme listbox açar; abonelik sonra yerel başlıkları altında sağlayıcı grupları, rozetler ve sağlık", () => {
    render(<Harness initial={{ provider: "claude", model: "opus" }} />);
    expect(trigger()).toHaveAttribute("aria-haspopup", "listbox");
    expect(trigger()).toHaveAttribute("aria-expanded", "false");
    expect(trigger()).toHaveAccessibleName("Model: Opus 4");
    open();
    expect(trigger()).toHaveAttribute("aria-expanded", "true");
    const list = screen.getByRole("listbox", { name: "Modeller" });
    const sections = within(list).getAllByTestId(/^model-section-/).map((x) => x.dataset.testid);
    expect(sections).toEqual(["model-section-subscription", "model-section-local"]);
    // Gruplar katalog sırasında ama türe göre ayrık: claude, codex | ollama, lmstudio.
    expect(within(screen.getByTestId("model-section-subscription")).getAllByRole("group").map((g) => g.dataset.testid)).toEqual([
      "model-group-claude",
      "model-group-codex",
    ]);
    const claude = screen.getByRole("group", { name: /claude/ });
    expect(claude).toHaveTextContent("projeyi okur");
    expect(claude).toHaveTextContent("akış");
    expect(claude).toHaveTextContent("sağlıklı");
    expect(screen.getByTestId("model-group-codex")).toHaveTextContent("devre açık");
    expect(screen.getByTestId("model-group-codex")).not.toHaveTextContent("akış");
    expect(screen.getByRole("option", { name: /Opus 4/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("option", { name: /qwen3:8b/ })).toHaveTextContent("keşfedildi");
    expect(document.activeElement).toBe(search());
  });

  it("çevrimdışı sağlayıcı grubu hatasıyla görünür; seçenekleri devre dışıdır ve seçilemez", () => {
    const onSelect = vi.fn();
    render(<Harness onSelect={onSelect} />);
    open();
    const g = screen.getByTestId("model-group-lmstudio");
    expect(g).toHaveTextContent("çevrimdışı");
    expect(screen.getByTestId("model-group-error-lmstudio")).toHaveTextContent("connection refused");
    const opt = within(g).getByRole("option", { name: /Mistral/ });
    expect(opt).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(opt);
    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.getByTestId("model-picker")).toBeInTheDocument();
  });

  it("arama etiket, takma ad, kimlik ve sağlayıcıda eşleşir; eşleşme yoksa boş durum", () => {
    render(<Harness />);
    open();
    fireEvent.change(search(), { target: { value: "sonnet" } });
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([expect.stringContaining("Sonnet 4")]);
    fireEvent.change(search(), { target: { value: "OLLAMA" } });
    expect(screen.getAllByRole("option")).toHaveLength(1);
    expect(screen.queryByTestId("model-section-subscription")).toBeNull();
    fireEvent.change(search(), { target: { value: "gpt-5" } });
    expect(screen.getAllByRole("option")).toHaveLength(1);
    fireEvent.change(search(), { target: { value: "yok-boyle-model" } });
    expect(screen.queryAllByRole("option")).toHaveLength(0);
    expect(screen.getByTestId("model-picker-empty")).toHaveTextContent("Eşleşen model yok");
  });

  it("klavye: ↑/↓ yalnız etkin seçeneklerde gezinir (sarar), Enter seçer ve odak düğmeye döner", () => {
    const onSelect = vi.fn();
    render(<Harness initial={{ provider: "claude", model: "opus" }} onSelect={onSelect} />);
    open();
    const box = search();
    const active = () => document.getElementById(box.getAttribute("aria-activedescendant")!)!;
    expect(active()).toHaveTextContent("Opus 4");
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(active()).toHaveTextContent("Sonnet 4");
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(active()).toHaveTextContent("GPT-5");
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(active()).toHaveTextContent("qwen3:8b");
    // Çevrimdışı Mistral atlanır: sonraki sarar.
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(active()).toHaveTextContent("Opus 4");
    fireEvent.keyDown(box, { key: "ArrowUp" });
    expect(active()).toHaveTextContent("qwen3:8b");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledWith({ provider: "ollama", model: "qwen3:8b" });
    expect(screen.queryByTestId("model-picker")).toBeNull();
    expect(document.activeElement).toBe(trigger());
    expect(trigger()).toHaveAccessibleName("Model: qwen3:8b");
  });

  it("Esc kapatır ve odağı düğmeye döndürür; dış tık kapatır", () => {
    render(<Harness />);
    open();
    fireEvent.keyDown(search(), { key: "Escape" });
    expect(screen.queryByTestId("model-picker")).toBeNull();
    expect(document.activeElement).toBe(trigger());
    open();
    fireEvent.pointerDown(screen.getByRole("button", { name: "dışarı" }));
    expect(screen.queryByTestId("model-picker")).toBeNull();
    // İçeride tık kapatmaz.
    open();
    fireEvent.pointerDown(search());
    expect(screen.getByTestId("model-picker")).toBeInTheDocument();
  });

  it("değer yoksa 'Varsayılan model'; katalogda olmayan değer ham ad (fallback) ile gösterilir", () => {
    const { rerender } = render(<ModelPicker catalog={CATALOG} loading={false} error={null} value={null} onSelect={() => {}} />);
    expect(trigger()).toHaveAccessibleName("Model: Varsayılan model");
    rerender(
      <ModelPicker catalog={CATALOG} loading={false} error={null} value={{ provider: "x", model: "eski" }} fallbackLabel="eski-takma" onSelect={() => {}} />,
    );
    expect(trigger()).toHaveAccessibleName("Model: eski-takma");
  });

  it("katalog yüklenirken bilgi, hata varken görünür hata", () => {
    render(<ModelPicker catalog={null} loading error="katalog okunamadı" value={null} onSelect={() => {}} />);
    open();
    expect(screen.getByText("Modeller yükleniyor…")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("katalog okunamadı");
  });

  it("açılışta katalog tazelenir (onRefresh)", () => {
    const onRefresh = vi.fn();
    render(<ModelPicker catalog={CATALOG} loading={false} error={null} value={null} onSelect={() => {}} onRefresh={onRefresh} />);
    expect(onRefresh).not.toHaveBeenCalled();
    open();
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });
});

describe("chatPrefs", () => {
  it("son model localStorage'da tutulur; bozuk/eksik kayıt null; depolama hatası yutulur", () => {
    expect(readLastModel()).toBeNull();
    writeLastModel({ provider: "claude", model: "opus" });
    expect(JSON.parse(localStorage.getItem(LAST_MODEL_KEY)!)).toEqual({ provider: "claude", model: "opus" });
    expect(readLastModel()).toEqual({ provider: "claude", model: "opus" });
    localStorage.setItem(LAST_MODEL_KEY, "{bozuk");
    expect(readLastModel()).toBeNull();
    localStorage.setItem(LAST_MODEL_KEY, JSON.stringify({ provider: "", model: 3 }));
    expect(readLastModel()).toBeNull();
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("kapalı");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("kapalı");
    });
    expect(readLastModel()).toBeNull();
    expect(() => writeLastModel({ provider: "a", model: "b" })).not.toThrow();
  });

  it("buildSections: etkin seçenekler çevrimdışı sağlayıcıyı dışlar", () => {
    const flat = enabledOptions(buildSections(CATALOG, ""));
    expect(flat.map((o) => o.key)).toEqual(["claude::opus", "claude::sonnet", "codex::gpt5", "ollama::qwen3:8b"]);
    expect(buildSections(null, "x")).toEqual([]);
  });
});

describe("ModelPicker (en)", () => {
  useEnglish();
  it("İngilizce çizilir", () => {
    render(<Harness initial={{ provider: "claude", model: "opus" }} />);
    open();
    expect(screen.getByText("Subscriptions")).toBeInTheDocument();
    expect(screen.getByText("Local")).toBeInTheDocument();
    expect(screen.getByTestId("model-group-claude")).toHaveTextContent("reads project");
    expectEnglishUi(document.body, ["dışarı"]);
  });
});

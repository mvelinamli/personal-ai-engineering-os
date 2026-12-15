import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const tauri = await vi.hoisted(async () => (await import("../test/tauriMock")).createTauriMock());
vi.mock("@tauri-apps/api/core", () => ({ invoke: tauri.invoke }));
vi.mock("@tauri-apps/api/event", () => ({ listen: tauri.listen }));

import { EVENT_DAEMON_STATUS, type DaemonStatus } from "../desktop/bridge";
import { DaemonBanner } from "./DaemonBanner";
import { ApiRequestError } from "../api/client";
import { errText } from "../hooks";
import { I18nProvider, applyLocale, useLocale } from "../i18n";

function LangSwitch() {
  const { setLocale } = useLocale();
  return (
    <button type="button" onClick={() => setLocale("en")}>
      to-en
    </button>
  );
}

const st = (state: DaemonStatus["state"], message: string | null = null): DaemonStatus => ({
  state,
  base_url: "http://127.0.0.1:7337",
  message,
});

afterEach(() => tauri.reset());

async function mountTauri(initial: DaemonStatus, onStatus = vi.fn()) {
  tauri.enable();
  tauri.on("daemon_status", async () => initial);
  const r = render(<DaemonBanner onStatus={onStatus} />);
  await waitFor(() => expect(onStatus).toHaveBeenCalled());
  return { ...r, onStatus };
}

describe("DaemonBanner", () => {
  it("tarayıcıda hiçbir şey çizmez ve Tauri'ye dokunmaz", () => {
    const { container } = render(<DaemonBanner />);
    expect(container).toBeEmptyDOMElement();
    expect(tauri.invoke).not.toHaveBeenCalled();
    expect(tauri.listen).not.toHaveBeenCalled();
  });

  it("starting → 'Daemon başlatılıyor…'; ready olayı → gizlenir", async () => {
    const { container, onStatus } = await mountTauri(st("starting"));
    expect(screen.getByText("Daemon başlatılıyor…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Yeniden başlat" })).toBeNull();
    act(() => tauri.emit(EVENT_DAEMON_STATUS, st("ready")));
    expect(container).toBeEmptyDOMElement();
    expect(onStatus).toHaveBeenLastCalledWith(st("ready"));
  });

  it("failed → mesaj + 'Yeniden başlat' → restart_daemon; hata gösterilir", async () => {
    await mountTauri(st("failed", "çıkış kodu 1"));
    expect(screen.getByRole("alert")).toHaveTextContent("Daemon çalışmıyor: çıkış kodu 1");
    tauri.on("restart_daemon", async () => {
      throw new Error("external daemon yeniden başlatılamaz");
    });
    fireEvent.click(screen.getByRole("button", { name: "Yeniden başlat" }));
    expect(await screen.findByText(/Yeniden başlatılamadı: external daemon/)).toBeInTheDocument();
    expect(tauri.invoke).toHaveBeenCalledWith("restart_daemon");
  });

  it("stopped → mesaj + düğme; başarılı yeniden başlatma hata göstermez", async () => {
    await mountTauri(st("stopped"));
    expect(screen.getByText("Daemon durduruldu.")).toBeInTheDocument();
    tauri.on("restart_daemon", async () => undefined);
    fireEvent.click(screen.getByRole("button", { name: "Yeniden başlat" }));
    await waitFor(() => expect(tauri.invoke).toHaveBeenCalledWith("restart_daemon"));
    await waitFor(() => expect(screen.getByRole("button", { name: "Yeniden başlat" })).toBeEnabled());
    expect(screen.queryByText(/Yeniden başlatılamadı/)).toBeNull();
  });

  it("external → küçük bilgi; ready → hiçbir şey", async () => {
    const a = await mountTauri(st("external"));
    expect(screen.getByRole("status")).toHaveTextContent("Dışarıda çalışan daemon'a bağlı");
    a.unmount();
    tauri.reset();
    const b = await mountTauri(st("ready"));
    expect(b.container).toBeEmptyDOMElement();
  });

  it("açılış durumu okunamazsa hata + 'Tekrar dene'; tekrar deneme durumu yeniden okur", async () => {
    tauri.enable();
    let fail = true;
    tauri.on("daemon_status", async () => {
      if (fail) throw new Error("ipc kapalı");
      return st("starting");
    });
    const onStatus = vi.fn();
    const onStatusError = vi.fn();
    render(<DaemonBanner onStatus={onStatus} onStatusError={onStatusError} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Daemon durumu okunamadı: ipc kapalı");
    expect(onStatusError).toHaveBeenCalledWith({ key: "shell.daemon.statusUnreadable", params: { error: "ipc kapalı" } });
    expect(onStatus).not.toHaveBeenCalled();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Tekrar dene" }));
    expect(await screen.findByText("Daemon başlatılıyor…")).toBeInTheDocument();
    expect(onStatus).toHaveBeenCalledWith(st("starting"));
    expect(screen.queryByRole("button", { name: "Tekrar dene" })).toBeNull();
    // Eski denemenin dinleyicisi bırakıldı: yalnız bir dinleyici kalır.
    expect(tauri.listeners(EVENT_DAEMON_STATUS)).toBe(1);
  });

  it("unmount'ta olay dinleyicisi kaldırılır", async () => {
    const { unmount } = await mountTauri(st("ready"));
    expect(tauri.listeners(EVENT_DAEMON_STATUS)).toBe(1);
    unmount();
    expect(tauri.listeners(EVENT_DAEMON_STATUS)).toBe(0);
  });
});

describe("saklanan hata iletileri dil değişince güncellenir", () => {
  it("DaemonBanner hatası anahtar+parametre olarak saklanır; dil değişince yeniden çevrilir", async () => {
    tauri.enable();
    tauri.on("daemon_status", async () => {
      throw new Error("ipc kapalı");
    });
    render(
      <I18nProvider>
        <DaemonBanner />
        <LangSwitch />
      </I18nProvider>,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("Daemon durumu okunamadı: ipc kapalı");
    fireEvent.click(screen.getByRole("button", { name: "to-en" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Could not read daemon status: ipc kapalı"));
  });

  it("errText istemci hatalarını çizim anındaki dille çevirir", () => {
    const e = new ApiRequestError(0, "network", "eski", { key: "system.api.unreachable", params: { base: "http://x", detail: "d" } });
    const tr = errText(e);
    applyLocale("en", false);
    const en = errText(e);
    expect(en).not.toBe(tr);
    expect(en).toMatch(/\[network\]$/);
  });
});

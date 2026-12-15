import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";

const m = vi.hoisted(() => ({
  isTauri: vi.fn(() => true),
  confirmQuit: vi.fn(async () => {}),
  ackQuitRequest: vi.fn(async () => {}),
  daemonStatus: vi.fn(async () => ({ state: "ready", base_url: "http://127.0.0.1:7337", message: null })),
  cb: null as null | ((id: number) => void),
}));
vi.mock("./bridge", () => ({
  isTauri: m.isTauri,
  confirmQuit: m.confirmQuit,
  ackQuitRequest: m.ackQuitRequest,
  daemonStatus: m.daemonStatus,
  onQuitRequested: vi.fn(async (cb: (id: number) => void) => {
    m.cb = cb;
    return () => {};
  }),
}));

import { externalNote, QUIT_CHECK_TIMEOUT_MS, QuitGuard } from "./QuitGuard";

const api = (impl: () => Promise<unknown>) => ({ listRuns: vi.fn(impl) }) as unknown as ApiClient;
const run = (state: string) => ({ state });

async function request(id = 1) {
  await waitFor(() => expect(m.cb).not.toBeNull());
  m.cb!(id);
}

beforeEach(() => {
  m.isTauri.mockReturnValue(true);
  m.confirmQuit.mockClear();
  m.ackQuitRequest.mockReset();
  m.ackQuitRequest.mockResolvedValue(undefined);
  m.daemonStatus.mockReset();
  m.daemonStatus.mockResolvedValue({ state: "ready", base_url: "http://127.0.0.1:7337", message: null });
  m.cb = null;
});

describe("QuitGuard", () => {
  it("etkin koşu yok -> doğrudan çık", async () => {
    render(<QuitGuard api={api(async () => [run("COMPLETED"), run("ESCALATED"), run("INTERRUPTED"), run("ABORTED")])} />);
    await request();
    await waitFor(() => expect(m.confirmQuit).toHaveBeenCalledTimes(1));
  });
  it("etkin koşu -> modal; vazgeç çıkmaz", async () => {
    render(<QuitGuard api={api(async () => [run("EXECUTING_TASKS"), run("COMPLETED")])} />);
    await request();
    expect(await screen.findByText(/1 koşu sürüyor/)).toBeTruthy();
    fireEvent.click(screen.getByText("Vazgeç"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(m.confirmQuit).not.toHaveBeenCalled();
  });
  it("onay -> çık (çift tık tek çağrı)", async () => {
    render(<QuitGuard api={api(async () => [run("PLANNING")])} />);
    await request();
    const b = await screen.findByText("Yine de çık");
    fireEvent.click(b);
    fireEvent.click(b);
    expect(m.confirmQuit).toHaveBeenCalledTimes(1);
  });
  it("onaydan sonra 'Kapanıyor…' gösterilir, düğmeler devre dışı (confirm_quit sürerken)", async () => {
    let finish!: () => void;
    m.confirmQuit.mockImplementationOnce(() => new Promise<void>((r) => (finish = r)));
    render(<QuitGuard api={api(async () => [run("EXECUTING_TASKS")])} />);
    await request();
    fireEvent.click(await screen.findByText("Yine de çık"));
    expect(screen.getByRole("status")).toHaveTextContent("Kapanıyor…");
    expect(screen.getByText("Yine de çık")).toBeDisabled();
    expect(screen.getByText("Vazgeç")).toBeDisabled();
    finish();
  });
  it("etkin koşu yokken de 'Kapanıyor…'; confirm_quit hata verirse hata + kapat", async () => {
    let fail!: (e: Error) => void;
    m.confirmQuit.mockImplementationOnce(() => new Promise<void>((_, rej) => (fail = rej)));
    render(<QuitGuard api={api(async () => [])} />);
    await request();
    expect(await screen.findByRole("status")).toHaveTextContent("Kapanıyor…");
    fail(new Error("zaman aşımı"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Çıkış tamamlanamadı: zaman aşımı");
    expect(screen.queryByRole("status")).toBeNull();
    fireEvent.click(screen.getByText("Kapat"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("api hatası -> çık", async () => {
    render(<QuitGuard api={api(async () => Promise.reject(new Error("x")))} />);
    await request();
    await waitFor(() => expect(m.confirmQuit).toHaveBeenCalledTimes(1));
  });
  it("api null -> çık", async () => {
    render(<QuitGuard api={null} />);
    await request();
    await waitFor(() => expect(m.confirmQuit).toHaveBeenCalledTimes(1));
  });
  it("external daemon: etkin koşu olsa da uyarı yok, doğrudan çık; metin 'koşular sürecek'", async () => {
    m.daemonStatus.mockResolvedValue({ state: "external", base_url: "x", message: null });
    m.confirmQuit.mockImplementationOnce(() => new Promise<void>(() => {}));
    const a = api(async () => [run("EXECUTING_TASKS")]);
    render(<QuitGuard api={a} />);
    await request();
    await waitFor(() => expect(m.confirmQuit).toHaveBeenCalledTimes(1));
    expect(a.listRuns).not.toHaveBeenCalled();
    expect(screen.queryByText(/koşu sürüyor/)).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent(externalNote());
    expect(screen.getByRole("status")).not.toHaveTextContent("daemon durduruluyor");
  });
  it("daemon durumu okunamazsa listRuns ile devam eder", async () => {
    m.daemonStatus.mockRejectedValue(new Error("ipc"));
    render(<QuitGuard api={api(async () => [run("PLANNING")])} />);
    await request();
    expect(await screen.findByText(/1 koşu sürüyor/)).toBeTruthy();
  });
  it("listRuns asılı kalırsa zaman aşımında doğrudan çık; sonraki istek takılmaz", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      const a = api(() => new Promise(() => {}));
      render(<QuitGuard api={a} />);
      await vi.waitFor(() => expect(m.cb).not.toBeNull());
      m.confirmQuit.mockImplementationOnce(async () => Promise.reject(new Error("x")));
      m.cb!(3);
      await vi.advanceTimersByTimeAsync(QUIT_CHECK_TIMEOUT_MS - 1);
      expect(m.confirmQuit).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1);
      expect(m.confirmQuit).toHaveBeenCalledTimes(1);
      // checking sıfırlandı: ikinci çıkış isteği yeniden denetler.
      m.cb!(3);
      await vi.advanceTimersByTimeAsync(QUIT_CHECK_TIMEOUT_MS);
      expect(a.listRuns).toHaveBeenCalledTimes(2);
      expect(m.confirmQuit).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });
  it("tarayıcıda dinlemez, ack çağrılmaz", () => {
    m.isTauri.mockReturnValue(false);
    render(<QuitGuard api={null} />);
    expect(m.cb).toBeNull();
    expect(m.ackQuitRequest).not.toHaveBeenCalled();
  });
  it("olay gelince hemen ack (denetim bitmeden), olaydaki kimlikle", async () => {
    render(<QuitGuard api={api(() => new Promise(() => {}))} />);
    await request(42);
    expect(m.ackQuitRequest).toHaveBeenCalledTimes(1);
    expect(m.ackQuitRequest).toHaveBeenCalledWith(42);
    expect(m.confirmQuit).not.toHaveBeenCalled();
  });
  it("uyarı açıkken (Vazgeç sonrası da) her yeni istek yeniden ack'lenir ve yeniden sorulur", async () => {
    const a = api(async () => [run("EXECUTING_TASKS")]);
    render(<QuitGuard api={a} />);
    await request();
    expect(await screen.findByText(/1 koşu sürüyor/)).toBeTruthy();
    fireEvent.click(screen.getByText("Vazgeç"));
    expect(screen.queryByRole("dialog")).toBeNull();
    m.cb!(2);
    expect(m.ackQuitRequest).toHaveBeenCalledTimes(2);
    expect(m.ackQuitRequest).toHaveBeenLastCalledWith(2);
    expect(await screen.findByText(/1 koşu sürüyor/)).toBeTruthy();
    expect(a.listRuns).toHaveBeenCalledTimes(2);
    expect(m.confirmQuit).not.toHaveBeenCalled();
  });
  it("denetim sürerken gelen istek de ack'lenir; ack hatası akışı bozmaz", async () => {
    m.ackQuitRequest.mockRejectedValue(new Error("ipc"));
    let resolve!: (v: unknown) => void;
    const a = api(() => new Promise((r) => (resolve = r)));
    render(<QuitGuard api={a} />);
    await request();
    await waitFor(() => expect(a.listRuns).toHaveBeenCalledTimes(1));
    m.cb!(7);
    expect(m.ackQuitRequest).toHaveBeenCalledTimes(2);
    expect(m.ackQuitRequest).toHaveBeenLastCalledWith(7);
    expect(a.listRuns).toHaveBeenCalledTimes(1);
    resolve([]);
    await waitFor(() => expect(m.confirmQuit).toHaveBeenCalledTimes(1));
  });
});

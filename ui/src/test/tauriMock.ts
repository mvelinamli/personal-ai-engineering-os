// Test yardımcısı: Tauri ortamını (`__TAURI_INTERNALS__`, `invoke`, `listen`) taklit eder. Kullanım:
//   const tauri = await vi.hoisted(async () => (await import("../test/tauriMock")).createTauriMock());
//   vi.mock("@tauri-apps/api/core", () => ({ invoke: tauri.invoke }));
//   vi.mock("@tauri-apps/api/event", () => ({ listen: tauri.listen }));
import { vi } from "vitest";

type Handler = (e: { payload: unknown }) => void;

export function createTauriMock() {
  const handlers = new Map<string, Set<Handler>>();
  const commands = new Map<string, (args?: unknown) => unknown>();
  const invoke = vi.fn(async (cmd: string, args?: unknown) => {
    const h = commands.get(cmd);
    if (!h) throw new Error(`komut yok: ${cmd}`);
    return h(args);
  });
  const listen = vi.fn(async (event: string, h: Handler) => {
    let set = handlers.get(event);
    if (!set) handlers.set(event, (set = new Set()));
    set.add(h);
    return () => set.delete(h);
  });
  return {
    invoke,
    listen,
    /** Komut uygulaması (async fonksiyon; reddetmek için throw). */
    on(cmd: string, fn: (args?: unknown) => unknown) {
      commands.set(cmd, fn);
    },
    emit(event: string, payload: unknown) {
      for (const h of handlers.get(event) ?? []) h({ payload });
    },
    listeners(event: string) {
      return handlers.get(event)?.size ?? 0;
    },
    enable() {
      (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};
    },
    reset() {
      delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
      handlers.clear();
      commands.clear();
      invoke.mockClear();
      listen.mockClear();
    },
  };
}

export type TauriMock = ReturnType<typeof createTauriMock>;

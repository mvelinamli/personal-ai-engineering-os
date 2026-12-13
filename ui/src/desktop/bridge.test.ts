import { beforeEach, describe, expect, it, vi } from "vitest";

const t = vi.hoisted(() => ({
  invoke: vi.fn(async () => undefined),
  handler: null as null | ((e: { payload: unknown }) => void),
}));
vi.mock("@tauri-apps/api/core", () => ({ invoke: t.invoke }));
vi.mock("@tauri-apps/api/event", () => ({
  listen: vi.fn(async (_name: string, h: (e: { payload: unknown }) => void) => {
    t.handler = h;
    return () => {};
  }),
}));

import { ackQuitRequest, EVENT_QUIT_REQUESTED, onQuitRequested, quitRequestId } from "./bridge";

beforeEach(() => {
  t.invoke.mockClear();
  t.handler = null;
});

describe("bridge çıkış isteği kimliği", () => {
  it("ack_quit_request kimlikle çağrılır", async () => {
    await ackQuitRequest(9);
    expect(t.invoke).toHaveBeenCalledWith("ack_quit_request", { id: 9 });
  });
  it("olay yükündeki id geri çağrıya geçer", async () => {
    const cb = vi.fn();
    await onQuitRequested(cb);
    expect(EVENT_QUIT_REQUESTED).toBe("aios://quit-requested");
    t.handler!({ payload: { id: 12 } });
    expect(cb).toHaveBeenLastCalledWith(12);
  });
  it("yük yoksa ya da id sayı değilse id=0 (geri uyum)", async () => {
    const cb = vi.fn();
    await onQuitRequested(cb);
    t.handler!({ payload: null });
    expect(cb).toHaveBeenLastCalledWith(0);
    t.handler!({ payload: { id: "5" } });
    expect(cb).toHaveBeenLastCalledWith(0);
    expect(quitRequestId(undefined)).toBe(0);
    expect(quitRequestId({ id: Number.NaN })).toBe(0);
    expect(quitRequestId({ id: 3 })).toBe(3);
  });
});

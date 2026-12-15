import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient, ApiRequestError } from "./api/client";
import type { OSEvent, RunSnapshot } from "./api/types";
import type { WsLike } from "./api/ws";
import { ApiContext, MAX_EVENTS, appendCapped, useLoader, useRunView } from "./hooks";

const snap = (run_id: string, state: RunSnapshot["state"] = "EXECUTING_TASKS"): RunSnapshot => ({
  run_id,
  state,
  request: `istek ${run_id}`,
  base_commit: "abc",
  tasks: [],
  last_seq_id: 0,
  created_at: "2026-12-13T10:00:00Z",
  updated_at: "2026-12-13T10:00:00Z",
});

const ev = (seq: number): OSEvent => ({
  seq_id: seq,
  timestamp: "2026-12-13T10:00:00Z",
  run_id: "A",
  task_id: null,
  event_type: "task.progress",
  payload: { kind: "x" },
});

class FakeSocket implements WsLike {
  onopen: WsLike["onopen"] = null;
  onmessage: WsLike["onmessage"] = null;
  onclose: WsLike["onclose"] = null;
  onerror: WsLike["onerror"] = null;
  closed = false;
  close() {
    this.closed = true;
  }
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

function wrapperFor(client: ApiClient) {
  return ({ children }: { children: ReactNode }) => <ApiContext.Provider value={client}>{children}</ApiContext.Provider>;
}

describe("useLoader", () => {
  it("deps değişince eski data ve error sıfırlanır", async () => {
    const d = deferred<string>();
    const fns: Record<string, () => Promise<string>> = {
      a: () => Promise.reject(new Error("a patladı")),
      b: () => d.promise,
    };
    const { result, rerender } = renderHook(({ k }) => useLoader(fns[k]!, [k]), { initialProps: { k: "a" } });
    await waitFor(() => expect(result.current.error).toBe("a patladı"));
    rerender({ k: "b" });
    expect(result.current.error).toBeNull();
    expect(result.current.data).toBeNull();
    await act(async () => d.resolve("B"));
    expect(result.current.data).toBe("B");
  });

  it("reload() eski veriyi yeni yanıta dek korur (stale-while-revalidate)", async () => {
    const d2 = deferred<string>();
    const calls: Promise<string>[] = [Promise.resolve("v1"), d2.promise];
    let i = 0;
    const fn = () => calls[i++]!;
    const { result } = renderHook(() => useLoader(fn, []));
    await waitFor(() => expect(result.current.data).toBe("v1"));
    act(() => result.current.reload());
    expect(result.current.data).toBe("v1"); // yanıp sönme yok
    await waitFor(() => expect(result.current.loading).toBe(true));
    await act(async () => d2.resolve("v2"));
    expect(result.current.data).toBe("v2");
  });

  it("revalidateKey değişimi yeniden yükler ama veriyi silmez; deps değişimi siler", async () => {
    const d2 = deferred<string>();
    const d3 = deferred<string>();
    const pending = [d2, d3];
    let i = 0;
    const { result, rerender } = renderHook(
      ({ k, rv }) => useLoader(() => (i++ === 0 ? Promise.resolve("v1") : pending.shift()!.promise), [k], rv),
      { initialProps: { k: "a", rv: 0 } },
    );
    await waitFor(() => expect(result.current.data).toBe("v1"));
    rerender({ k: "a", rv: 1 });
    expect(result.current.data).toBe("v1");
    await act(async () => d2.resolve("v2"));
    expect(result.current.data).toBe("v2");
    rerender({ k: "b", rv: 1 });
    expect(result.current.data).toBeNull(); // deps değişti: eski veri atılır
    await act(async () => d3.resolve("v3"));
    expect(result.current.data).toBe("v3");
  });
});

describe("appendCapped", () => {
  it("MAX_EVENTS'i aşınca en eskileri atar", () => {
    const prev = Array.from({ length: MAX_EVENTS }, (_, i) => ev(i + 1));
    const next = appendCapped(prev, [ev(MAX_EVENTS + 1), ev(MAX_EVENTS + 2)]);
    expect(next).toHaveLength(MAX_EVENTS);
    expect(next[0]!.seq_id).toBe(3);
    expect(next.at(-1)!.seq_id).toBe(MAX_EVENTS + 2);
    expect(appendCapped(prev, [])).toBe(prev);
  });
});

describe("useRunView", () => {
  it("koşu değişince havadaki eski snapshot yanıtı yeni koşunun üstüne yazılmaz", async () => {
    const pending: Record<string, ReturnType<typeof deferred<RunSnapshot>>[]> = { A: [], B: [] };
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: vi.fn() });
    client.snapshot = (rid: string) => {
      const d = deferred<RunSnapshot>();
      pending[rid]!.push(d);
      return d.promise;
    };
    const { result, rerender } = renderHook(({ rid }) => useRunView(rid, { createSocket: () => new FakeSocket() }), {
      initialProps: { rid: "A" as string | null },
      wrapper: wrapperFor(client),
    });
    rerender({ rid: "B" });
    await act(async () => pending.B!.forEach((d) => d.resolve(snap("B"))));
    expect(result.current.snapshot?.run_id).toBe("B");
    await act(async () => pending.A!.forEach((d) => d.resolve(snap("A"))));
    expect(result.current.snapshot?.run_id).toBe("B");
  });

  it("INTERRUPTED koşuda WS'i (geçmiş geldikten sonra) kapatır", async () => {
    vi.useFakeTimers();
    try {
      const sockets: FakeSocket[] = [];
      const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: vi.fn() });
      client.snapshot = async (rid: string) => snap(rid, "INTERRUPTED");
      const { result } = renderHook(
        () =>
          useRunView("A", {
            createSocket: () => {
              const s = new FakeSocket();
              sockets.push(s);
              return s;
            },
          }),
        { wrapper: wrapperFor(client) },
      );
      await act(async () => {
        await Promise.resolve();
      });
      expect(result.current.snapshot?.state).toBe("INTERRUPTED");
      expect(sockets[0]!.closed).toBe(false);
      await act(async () => {
        vi.advanceTimersByTime(3500);
      });
      expect(sockets[0]!.closed).toBe(true);
      expect(result.current.status).toBe("stopped");
      expect(result.current.statusDetail).toBe("interrupted");
    } finally {
      vi.useRealTimers();
    }
  });

  it("open olmadan 2 kopuşta snapshot ile yoklar: 404 → dur; yeniden bağlanınca snapshot yenilenir", async () => {
    vi.useFakeTimers();
    try {
      const sockets: FakeSocket[] = [];
      let mode: "ok" | "404" = "ok";
      const calls: string[] = [];
      const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: vi.fn() });
      client.snapshot = async (rid: string) => {
        calls.push(mode);
        if (mode === "404") throw new ApiRequestError(404, "not_found", "yok");
        return snap(rid);
      };
      const { result } = renderHook(
        () =>
          useRunView("A", {
            createSocket: () => {
              const s = new FakeSocket();
              sockets.push(s);
              return s;
            },
          }),
        { wrapper: wrapperFor(client) },
      );
      const drop = async (i: number) =>
        act(async () => {
          sockets[i]!.onclose?.({ code: 1006 } as CloseEvent);
          await vi.advanceTimersByTimeAsync(16_000);
        });
      await act(async () => sockets[0]!.onopen?.(new Event("open")));
      await drop(0);
      const before = calls.length;
      await act(async () => sockets[1]!.onopen?.(new Event("open")));
      expect(calls.length).toBe(before + 1); // yeniden bağlanınca snapshot yenilendi
      mode = "404";
      await drop(1);
      await drop(2);
      expect(result.current.status).toBe("stopped");
      expect(result.current.statusDetail).toBe("unknown_run");
      const n = sockets.length;
      await act(async () => vi.advanceTimersByTimeAsync(60_000));
      expect(sockets.length).toBe(n);
    } finally {
      vi.useRealTimers();
    }
  });
});

import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { ADVISOR_POLL_MS } from "./useAdvisorPending";
import { LabNavButton } from "./LabNavButton";
import { ShellProvider, useShellState } from "./shellState";

function View() {
  return <p data-testid="view">{useShellState().view}</p>;
}

function setup(mutations: unknown[] | "error") {
  const fetchFn = vi.fn(async () => {
    if (mutations === "error") return new Response(JSON.stringify({ code: "x", message: "y" }), { status: 500 });
    return new Response(JSON.stringify({ report_id: "r", mutations }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  const utils = render(
    <ApiContext.Provider value={client}>
      <ShellProvider>
        <LabNavButton className="nav" />
        <View />
      </ShellProvider>
    </ApiContext.Provider>,
  );
  return { fetchFn, ...utils };
}

const flush = () => act(async () => {});

describe("LabNavButton (kehribar nokta)", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("bekleyen öneri varken nokta ve erişilebilir etiket gösterir", async () => {
    setup([{ mutation_id: "m1" }]);
    await flush();
    expect(screen.getByRole("button", { name: "AI Lab — yeni öneri var" })).toBeInTheDocument();
    expect(screen.getByTestId("lab-pending-dot")).toHaveAttribute("aria-hidden", "true");
  });

  it("öneri yokken ya da istek hatalıyken nokta yoktur; ad yalnız 'AI Lab'", async () => {
    const a = setup([]);
    await flush();
    expect(screen.getByRole("button", { name: "AI Lab" })).toBeInTheDocument();
    expect(screen.queryByTestId("lab-pending-dot")).toBeNull();
    a.unmount();
    setup("error");
    await flush();
    expect(screen.queryByTestId("lab-pending-dot")).toBeNull();
  });

  it("tıklayınca Lab görünümüne geçer", async () => {
    setup([]);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "AI Lab" }));
    expect(screen.getByTestId("view")).toHaveTextContent("lab");
    expect(screen.getByRole("button", { name: "AI Lab" })).toHaveAttribute("aria-current", "page");
  });

  it("yoklama seyrektir (>= 60 sn), temizliklidir ve sayfa gizliyken durur", async () => {
    expect(ADVISOR_POLL_MS).toBeGreaterThanOrEqual(60_000);
    const { fetchFn, unmount } = setup([]);
    await flush();
    const first = fetchFn.mock.calls.length;
    expect(first).toBe(1);
    await act(async () => void vi.advanceTimersByTime(ADVISOR_POLL_MS - 1));
    expect(fetchFn.mock.calls.length).toBe(first);
    await act(async () => void vi.advanceTimersByTime(1));
    expect(fetchFn.mock.calls.length).toBe(first + 1);

    // Sayfa gizlenince yoklama durur.
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    const hiddenCount = fetchFn.mock.calls.length;
    await act(async () => void vi.advanceTimersByTime(ADVISOR_POLL_MS * 3));
    expect(fetchFn.mock.calls.length).toBe(hiddenCount);
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });

    // Bileşen kalkınca zamanlayıcı kalmaz.
    unmount();
    const after = fetchFn.mock.calls.length;
    await act(async () => void vi.advanceTimersByTime(ADVISOR_POLL_MS * 3));
    expect(fetchFn.mock.calls.length).toBe(after);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("görünüm değişince bir kez daha bakar (Lab'da uygulanan öneri düşsün)", async () => {
    const { fetchFn } = setup([]);
    await flush();
    const before = fetchFn.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "AI Lab" }));
    await flush();
    expect(fetchFn.mock.calls.length).toBe(before + 1);
  });
});

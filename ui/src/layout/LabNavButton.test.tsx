import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { LabNavButton } from "./LabNavButton";
import { ShellProvider, useShell, useShellState } from "./shellState";

function View() {
  return <p data-testid="view">{useShellState().view}</p>;
}

function Setter({ count }: { count: number }) {
  const { dispatch } = useShell();
  return <button onClick={() => dispatch({ type: "setAdvisorPending", value: count > 0 ? { count, reportId: "r" } : null })}>ayarla</button>;
}

function setup(count = 0) {
  const fetchFn = vi.fn(async () => new Response("{}", { status: 200, headers: { "content-type": "application/json" } }));
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  const utils = render(
    <ApiContext.Provider value={client}>
      <ShellProvider>
        <LabNavButton className="nav" />
        <View />
        <Setter count={count} />
      </ShellProvider>
    </ApiContext.Provider>,
  );
  return { fetchFn, ...utils };
}

describe("LabNavButton (kehribar nokta)", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("kabuktaki bekleyen öneri sayısı > 0 iken nokta ve erişilebilir etiket gösterir", () => {
    setup(2);
    expect(screen.queryByTestId("lab-pending-dot")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "ayarla" }));
    expect(screen.getByRole("button", { name: "AI Lab — yeni öneri var" })).toBeInTheDocument();
    expect(screen.getByTestId("lab-pending-dot")).toHaveAttribute("aria-hidden", "true");
  });

  it("öneri yokken ad yalnız 'AI Lab'; nokta yok", () => {
    setup(0);
    fireEvent.click(screen.getByRole("button", { name: "ayarla" }));
    expect(screen.getByRole("button", { name: "AI Lab" })).toBeInTheDocument();
    expect(screen.queryByTestId("lab-pending-dot")).toBeNull();
  });

  it("tıklayınca Lab görünümüne geçer", () => {
    setup();
    fireEvent.click(screen.getByRole("button", { name: "AI Lab" }));
    expect(screen.getByTestId("view")).toHaveTextContent("lab");
    expect(screen.getByRole("button", { name: "AI Lab" })).toHaveAttribute("aria-current", "page");
  });

  // Eski yoklama testlerinin yerine (M1): yoklama kaldırıldı; davranış artık "hiç çağrılmaz"dır.
  it("render, görünüm değişimi ve zaman geçişi hiçbir ağ isteği (özellikle analiz) göndermez; zamanlayıcı kalmaz", async () => {
    const { fetchFn, unmount } = setup();
    await act(async () => {});
    fireEvent.click(screen.getByRole("button", { name: "AI Lab" }));
    await act(async () => void vi.advanceTimersByTime(10 * 60_000));
    expect(fetchFn).not.toHaveBeenCalled();
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});

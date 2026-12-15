// < 900px'te karar bekleyen BUILD koşusu varken orta alan görünür (plan/merge onayı, ESCALATED erişilebilir kalır).
import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { AppShell } from "./AppShell";
import { ShellProvider } from "./shellState";

const client = new ApiClient({
  baseUrl: "http://x",
  token: () => "t",
  fetch: vi.fn(async () => new Response("[]", { status: 200, headers: { "content-type": "application/json" } })) as unknown as typeof fetch,
});

function setWidth(w: number) {
  act(() => {
    Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: w });
    window.dispatchEvent(new Event("resize"));
  });
}

function setup(centerFirst: boolean) {
  return render(
    <ApiContext.Provider value={client}>
      <ShellProvider>
        <AppShell centerFirst={centerFirst} agent={<p>ajan içeriği</p>}>
          <p>orta içerik</p>
        </AppShell>
      </ShellProvider>
    </ApiContext.Provider>,
  );
}

afterEach(() => setWidth(1440));

describe("AppShell centerFirst (dar pencere)", () => {
  it("centerFirst iken < 900px orta alan görünür, ajan paneli gizlenir", () => {
    setup(true);
    setWidth(850);
    expect(screen.getByTestId("center-region")).not.toHaveClass("hidden");
    expect(screen.getByText("orta içerik")).toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "Ajan paneli" })).toBeNull();
  });

  it("centerFirst yokken eski davranış: yalnız ajan paneli", () => {
    setup(false);
    setWidth(850);
    expect(screen.getByTestId("center-region")).toHaveClass("hidden");
    expect(screen.getByRole("complementary", { name: "Ajan paneli" })).toBeInTheDocument();
  });

  it("geniş pencerede centerFirst etkisizdir", () => {
    setup(true);
    expect(screen.getByTestId("center-region")).not.toHaveClass("hidden");
    expect(screen.getByRole("complementary", { name: "Ajan paneli" })).toBeInTheDocument();
  });
});

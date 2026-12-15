// Ajan paneli kapanınca bağlı kalır (ADR-010 P3): yazılmakta olan mesaj ve WebSocket korunur.
import { act, fireEvent, render, screen } from "@testing-library/react";
import { useEffect, useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { AppShell } from "./AppShell";
import { ShellProvider, useShell, type ShellState } from "./shellState";

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

let mounts = 0;
let unmounts = 0;
function AgentStub() {
  const [text, setText] = useState("");
  useEffect(() => {
    mounts += 1;
    return () => {
      unmounts += 1;
    };
  }, []);
  return <textarea aria-label="yazı" value={text} onChange={(e) => setText(e.target.value)} />;
}

let st: ShellState;
function Probe() {
  st = useShell().state;
  return null;
}

function setup() {
  mounts = 0;
  unmounts = 0;
  const client = new ApiClient({
    baseUrl: "http://x",
    token: () => "t",
    fetch: vi.fn(async (u: string | URL | Request) =>
      String(u).includes("/providers/health") ? json({ server_time: "x", providers: [] }) : json([]),
    ) as typeof fetch,
  });
  return render(
    <ApiContext.Provider value={client}>
      <ShellProvider>
        <AppShell isMac agent={<AgentStub />}>
          <Probe />
        </AppShell>
      </ShellProvider>
    </ApiContext.Provider>,
  );
}

describe("ajan paneli kapanınca bağlı kalır", () => {
  it("⌘L paneli gizler ama yeniden bağlamaz: yazılan metin ve bileşen durumu korunur", () => {
    setup();
    const box = screen.getByLabelText("yazı") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "yarım kalan mesaj" } });
    fireEvent.keyDown(window, { code: "KeyL", key: "l", metaKey: true });
    expect(st.agentOpen).toBe(false);
    // Gizli: erişilebilirlik ağacında yok, ama aynı DOM düğümü yerinde.
    expect(screen.queryByRole("complementary", { name: "Ajan paneli" })).toBeNull();
    const aside = box.closest("aside") as HTMLElement;
    expect(aside).toHaveAttribute("hidden");
    expect(aside).toHaveAttribute("inert");
    expect(box.isConnected).toBe(true);
    fireEvent.keyDown(window, { code: "KeyL", key: "l", metaKey: true });
    expect(st.agentOpen).toBe(true);
    const again = screen.getByLabelText("yazı") as HTMLTextAreaElement;
    expect(again).toBe(box);
    expect(again.value).toBe("yarım kalan mesaj");
    expect(mounts).toBe(1);
    expect(unmounts).toBe(0);
  });

  it("kapalı panelde ayırıcı yok; panel gizliyken F6 döngüsü ajan bölgesini atlar", () => {
    setup();
    fireEvent.keyDown(window, { code: "KeyL", key: "l", metaKey: true });
    expect(screen.queryByRole("separator", { name: "Ajan panelini yeniden boyutlandır" })).toBeNull();
    const main = screen.getByRole("main", { name: "Çalışma alanı" });
    act(() => main.focus());
    fireEvent.keyDown(window, { key: "F6" });
    expect(document.activeElement?.getAttribute("data-region")).not.toBe("agent");
    expect(document.activeElement?.closest("[hidden]")).toBeNull();
  });
});

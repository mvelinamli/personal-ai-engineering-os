import { act, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import type { RunView } from "../hooks";
import { ShellProvider, useShell, type ShellAction, type ShellState } from "../layout/shellState";
import { RunSubTabs } from "./RunSubTabs";

vi.mock("./inspector/DagInspector", () => ({ DagInspector: () => <p>dag içeriği</p> }));
vi.mock("./inspector/DiffInspector", () => ({
  DiffInspector: ({ runId }: { runId: string | null }) => <p>diff içeriği {runId}</p>,
}));

let dispatchRef: (a: ShellAction) => void = () => {};
let stateRef: ShellState;
function Capture() {
  const { state, dispatch } = useShell();
  dispatchRef = dispatch;
  stateRef = state;
  return null;
}

const VIEW = {} as RunView;

function setup(initial?: Partial<ShellState>, extra?: ReactNode) {
  return render(
    <ShellProvider {...(initial ? { initial } : {})}>
      <Capture />
      <RunSubTabs runId="R1" view={VIEW} />
      {extra}
    </ShellProvider>,
  );
}

describe("RunSubTabs (eski müfettiş çekmecesinin yeri, ADR-010 D11)", () => {
  it("dört alt sekme sırayla görünür; varsayılan Görev grafiği", () => {
    setup();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual([
      "Görev grafiği",
      "Değişiklikler",
      "AST dilimi",
      "Karar Defteri",
    ]);
    expect(screen.getByRole("tab", { name: "Görev grafiği" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("dag içeriği");
  });

  it("Değişiklikler sekmesi koşunun diff içeriğini gösterir", () => {
    setup();
    fireEvent.click(screen.getByRole("tab", { name: "Değişiklikler" }));
    expect(stateRef.runSubTab).toBe("changes");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("diff içeriği R1");
  });

  it("kabuk durumu (runSubTab) sekmeyi sürer; ⌘I benzeri setRunSubTab 'changes' açar", () => {
    setup();
    act(() => dispatchRef({ type: "setRunSubTab", tab: "changes" }));
    expect(screen.getByRole("tab", { name: "Değişiklikler" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("diff içeriği");
  });

  it("AST dilimi 'yakında' gösterir", () => {
    setup({ runSubTab: "ast" });
    expect(screen.getByRole("tabpanel")).toHaveTextContent("AST dilimi görünümü yakında gelecek.");
  });

  it("Karar Defteri sekmesi yalnız oturumda dolduğunu açıklar", () => {
    setup({ runSubTab: "ledger" });
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Karar Defteri yalnızca");
  });

  it("ok tuşları döngüsel geçer ve odağı taşır; Home/End uçlara gider", () => {
    setup({ runSubTab: "ledger" });
    fireEvent.keyDown(screen.getByRole("tab", { name: "Karar Defteri" }), { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Görev grafiği" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Görev grafiği" })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole("tab", { name: "Görev grafiği" }), { key: "ArrowLeft" });
    expect(stateRef.runSubTab).toBe("ledger");
    fireEvent.keyDown(screen.getByRole("tab", { name: "Karar Defteri" }), { key: "Home" });
    expect(stateRef.runSubTab).toBe("graph");
    fireEvent.keyDown(screen.getByRole("tab", { name: "Görev grafiği" }), { key: "End" });
    expect(stateRef.runSubTab).toBe("ledger");
  });

  it("yalnız etkin sekme tab sırasındadır (roving tabindex); panel etkin sekmeye bağlıdır", () => {
    setup({ runSubTab: "changes" });
    expect(screen.getByRole("tab", { name: "Değişiklikler" })).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("tab", { name: "Görev grafiği" })).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", screen.getByRole("tab", { name: "Değişiklikler" }).id);
  });

  it("ilgisiz tuşlar sekmeyi değiştirmez", () => {
    setup();
    fireEvent.keyDown(screen.getByRole("tab", { name: "Görev grafiği" }), { key: "a" });
    expect(stateRef.runSubTab).toBe("graph");
  });
});

import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ShellProvider, useShell } from "../../layout/shellState";
import { useEnglish } from "../../test/en";
import { ModeSelector } from "./ModeSelector";

let mode = "";
function Probe() {
  mode = useShell().state.mode;
  return null;
}
const setup = () =>
  render(
    <ShellProvider>
      <Probe />
      <ModeSelector />
    </ShellProvider>,
  );

describe("ModeSelector (tr)", () => {
  it("Türkçe adlar (Sor/Tasarla/İnşa); basılı mod kabuk modudur; tıklama modu değiştirir", () => {
    setup();
    const group = screen.getByRole("group", { name: "Çalışma modu" });
    expect(within(group).getAllByRole("button").map((b) => b.textContent)).toEqual(["Sor", "Tasarla", "İnşa"]);
    expect(within(group).getByRole("button", { name: "İnşa" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(within(group).getByRole("button", { name: "Tasarla" }));
    expect(mode).toBe("design");
    expect(within(group).getByRole("button", { name: "Tasarla" })).toHaveAttribute("aria-pressed", "true");
  });
});

describe("ModeSelector (en)", () => {
  useEnglish();
  it("İngilizce adlar Ask/Design/Build", () => {
    setup();
    const group = screen.getByRole("group", { name: "Work mode" });
    expect(within(group).getAllByRole("button").map((b) => b.textContent)).toEqual(["Ask", "Design", "Build"]);
  });
});

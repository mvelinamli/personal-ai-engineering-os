import { describe, expect, it } from "vitest";
import { initialShellState, shellReducer, type ShellAction, type ShellState } from "./shellState";

const withRequest = (over: Partial<ShellState> = {}) => initialShellState({ deleteProjectRequest: "P", ...over });
const apply = (s: ShellState, ...actions: ShellAction[]) => actions.reduce(shellReducer, s);

describe("shellReducer: bekleyen proje silme isteği", () => {
  it("Build ekranındayken istek korunur (aynı görünüm/mod yeniden ayarlansa da)", () => {
    const s = withRequest();
    expect(apply(s, { type: "setMode", mode: "build" }).deleteProjectRequest).toBe("P");
    expect(apply(s, { type: "setView", view: "workspace" }).deleteProjectRequest).toBe("P");
  });

  it("başka görünüme geçince düşer", () => {
    for (const view of ["lab", "settings", "session"] as const)
      expect(apply(withRequest(), { type: "setView", view }).deleteProjectRequest).toBeNull();
  });

  it("Ask/Design moduna geçince düşer", () => {
    expect(apply(withRequest(), { type: "setMode", mode: "ask" }).deleteProjectRequest).toBeNull();
    expect(apply(withRequest(), { type: "setMode", mode: "design" }).deleteProjectRequest).toBeNull();
  });

  it("oturum açınca düşer; Cmd+K sırası (görünüm → mod → istek) isteği korur", () => {
    expect(apply(withRequest(), { type: "openSession", mode: "design", id: "d1" }).deleteProjectRequest).toBeNull();
    const s = apply(
      initialShellState({ view: "session", mode: "design" }),
      { type: "setProject", projectId: "P" },
      { type: "setView", view: "workspace" },
      { type: "setMode", mode: "build" },
      { type: "requestDeleteProject", projectId: "P" },
    );
    expect(s.deleteProjectRequest).toBe("P");
  });

  it("istek yokken diğer durum alanlarını değiştirmez (aynı nesne korunur)", () => {
    const s = initialShellState();
    expect(apply(s, { type: "setView", view: "workspace" })).toEqual(s);
  });
});

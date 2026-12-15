import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { ShellProvider, type EditorTab, type ShellState } from "../../layout/shellState";
import { ContextChip, suggestionFor } from "./ContextChip";

const run: EditorTab = { id: "run:r1", kind: "run", title: "Kayıt ekle", ref: { projectId: "p", runId: "r1" } };
const file: EditorTab = { id: "file:p:a.ts", kind: "file", title: "a.ts", ref: { projectId: "p", path: "src/a.ts" } };
const proj: EditorTab = { id: "project:p", kind: "project", title: "demo", ref: { projectId: "p" } };

describe("suggestionFor", () => {
  it("koşu, dosya ve spec sekmeleri önerilir; proje/lab/ayar sekmeleri ve boşluk önerilmez", () => {
    expect(suggestionFor(run)).toMatchObject({ kind: "run", insert: "@run:r1" });
    expect(suggestionFor(file)).toMatchObject({ kind: "file", insert: "@file:src/a.ts" });
    expect(suggestionFor({ id: "spec:s1", kind: "spec", title: "Spec", ref: { sessionId: "s1" } })).toMatchObject({ insert: "@spec:s1" });
    expect(suggestionFor(proj)).toBeNull();
    expect(suggestionFor(null)).toBeNull();
  });
});

function Harness({ initial }: { initial: Partial<ShellState> }) {
  const [text, setText] = useState("");
  return (
    <ShellProvider initial={initial}>
      <ContextChip text={text} onInsert={(i) => setText(`${text}${i} `)} />
      <output data-testid="msg">{text}</output>
    </ShellProvider>
  );
}

describe("ContextChip", () => {
  it("etkin koşu sekmesini önerir; otomatik eklemez; tıklayınca mesaja eklenir ve çip kaybolur", () => {
    render(<Harness initial={{ tabs: [run], activeTabId: "run:r1", view: "workspace" }} />);
    const chip = screen.getByTestId("context-chip");
    expect(chip).toHaveTextContent("Koşu: Kayıt ekle");
    expect(screen.getByTestId("msg")).toHaveTextContent("");
    fireEvent.click(chip);
    expect(screen.getByTestId("msg")).toHaveTextContent("@run:r1");
    expect(screen.queryByTestId("context-chip")).toBeNull();
  });

  it("dosya sekmesi önerilir; etkin sekme yoksa ya da başka görünümdeyken çip çıkmaz", () => {
    const { unmount } = render(<Harness initial={{ tabs: [file], activeTabId: "file:p:a.ts", view: "workspace" }} />);
    expect(screen.getByTestId("context-chip")).toHaveTextContent("Dosya: src/a.ts");
    unmount();
    const second = render(<Harness initial={{ tabs: [file], activeTabId: null }} />);
    expect(screen.queryByTestId("context-chip")).toBeNull();
    second.unmount();
    render(<Harness initial={{ tabs: [file], activeTabId: "file:p:a.ts", view: "lab" }} />);
    expect(screen.queryByTestId("context-chip")).toBeNull();
  });
});

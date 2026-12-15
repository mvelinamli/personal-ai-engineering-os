import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { useEffect, useState, type ReactNode } from "react";
import { describe, expect, it } from "vitest";
import { ConfirmDialog } from "./ConfirmDialog";
import { InspectorContentProvider, InspectorDrawer, useInspectorContent } from "./InspectorDrawer";
import { ShellProvider, useShell, type ShellAction, type ShellState } from "../layout/shellState";

let dispatchRef: (a: ShellAction) => void = () => {};
let stateRef: ShellState;
function Capture() {
  const { state, dispatch } = useShell();
  dispatchRef = dispatch;
  stateRef = state;
  return null;
}

function Provider({ children, initial }: { children?: ReactNode; initial?: Partial<ShellState> }) {
  return (
    <ShellProvider {...(initial ? { initial } : {})}>
      <InspectorContentProvider>
        <Capture />
        <button>tetikleyici</button>
        {children}
        <InspectorDrawer />
      </InspectorContentProvider>
    </ShellProvider>
  );
}

const drawer = () => screen.queryByRole("complementary", { name: "Müfettiş çekmecesi" });

describe("InspectorDrawer", () => {
  it("kapalıyken DOM'da yoktur; Cmd+I benzeri toggle ile açılıp kapanır", () => {
    render(<Provider />);
    expect(drawer()).toBeNull();
    act(() => dispatchRef({ type: "toggleInspector" }));
    expect(drawer()).toBeInTheDocument();
    act(() => dispatchRef({ type: "toggleInspector" }));
    expect(drawer()).toBeNull();
  });

  it("dört sekme; openInspector sekmeyi ve hedefi ayarlar; sekme tıklaması/ok tuşları değiştirir", () => {
    render(<Provider />);
    act(() => dispatchRef({ type: "openInspector", tab: "dag", target: { kind: "run", runId: "R1" } }));
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["Diff", "DAG", "Karar Defteri", "AST Dilimi"]);
    expect(screen.getByRole("tab", { name: "DAG" })).toHaveAttribute("aria-selected", "true");
    expect(stateRef.inspectorTarget).toEqual({ kind: "run", runId: "R1" });
    fireEvent.click(screen.getByRole("tab", { name: "AST Dilimi" }));
    expect(stateRef.inspectorTab).toBe("ast");
    // ok tuşu bir sonrakine (döngüsel) geçer ve odağı taşır
    fireEvent.keyDown(screen.getByRole("tab", { name: "AST Dilimi" }), { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Diff" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Diff" })).toHaveFocus();
    // hedef verilmeyen açılış önceki hedefi korur
    act(() => dispatchRef({ type: "openInspector", tab: "diff" }));
    expect(stateRef.inspectorTarget).toEqual({ kind: "run", runId: "R1" });
  });

  it("içerik sağlanmayan sekmelerde boş durum; AST dilimi için API yoksa açıklama gösterir", () => {
    render(<Provider />);
    act(() => dispatchRef({ type: "openInspector", tab: "ast" }));
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Bu koşu için bağlam dilimi yok.");
    fireEvent.click(screen.getByRole("tab", { name: "Karar Defteri" }));
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Karar Defteri yalnızca");
  });

  it("useInspectorContent: ekranlar sekme içeriği kaydeder; ekran kalkınca içerik silinir", () => {
    function Screen() {
      useInspectorContent("ledger", <p>defter içeriği</p>);
      return null;
    }
    function Host() {
      const [on, setOn] = useState(true);
      useEffect(() => {
        toggle = () => setOn((v) => !v);
      }, []);
      return on ? <Screen /> : null;
    }
    let toggle = () => {};
    render(
      <Provider>
        <Host />
      </Provider>,
    );
    act(() => dispatchRef({ type: "openInspector", tab: "ledger" }));
    expect(screen.getByRole("tabpanel")).toHaveTextContent("defter içeriği");
    act(() => toggle());
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Karar Defteri yalnızca");
    act(() => toggle());
    expect(screen.getByRole("tabpanel")).toHaveTextContent("defter içeriği");
  });

  it("Esc kapatır ve odak tetikleyiciye döner; açılışta odak etkin sekmededir", () => {
    render(<Provider />);
    screen.getByRole("button", { name: "tetikleyici" }).focus();
    act(() => dispatchRef({ type: "openInspector", tab: "diff" }));
    expect(screen.getByRole("tab", { name: "Diff" })).toHaveFocus();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    expect(drawer()).toBeNull();
    expect(stateRef.inspectorOpen).toBe(false);
    expect(screen.getByRole("button", { name: "tetikleyici" })).toHaveFocus();
  });

  it("kapat düğmesi çekmeceyi kapatır", () => {
    render(<Provider />);
    act(() => dispatchRef({ type: "openInspector", tab: "diff" }));
    fireEvent.click(screen.getByRole("button", { name: "Çekmeceyi kapat" }));
    expect(drawer()).toBeNull();
  });

  it("Esc yığını: açık onay kutusu varken Esc önce kutuyu kapatır, ikinci Esc çekmeceyi", () => {
    function WithConfirm() {
      const [open, setOpen] = useState(true);
      return open ? (
        <ConfirmDialog title="Emin misin" confirmLabel="Evet" onConfirm={() => {}} onCancel={() => setOpen(false)}>
          <p>gövde</p>
        </ConfirmDialog>
      ) : null;
    }
    render(<Provider />);
    act(() => dispatchRef({ type: "openInspector", tab: "diff" }));
    // çekmece açıkken onay kutusu sonradan açıldı
    const { unmount } = render(<WithConfirm />);
    const dlg = screen.getByRole("dialog", { name: "Emin misin" });
    fireEvent.keyDown(within(dlg).getByRole("button", { name: "Vazgeç" }), { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Emin misin" })).toBeNull();
    expect(drawer()).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(drawer()).toBeNull();
    unmount();
  });

  it("Esc yığını: çekmece SONRADAN açılsa da onay kutusu (modal) üstte kalır", () => {
    function WithConfirm() {
      const [open, setOpen] = useState(true);
      return open ? (
        <ConfirmDialog title="Emin misin" confirmLabel="Evet" onConfirm={() => {}} onCancel={() => setOpen(false)}>
          <p>gövde</p>
        </ConfirmDialog>
      ) : null;
    }
    render(
      <Provider>
        <WithConfirm />
      </Provider>,
    );
    act(() => dispatchRef({ type: "openInspector", tab: "diff" }));
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Emin misin" })).toBeNull();
    expect(drawer()).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(drawer()).toBeNull();
  });
});

describe("InspectorDrawer hedefi", () => {
  function Screen() {
    useInspectorContent("diff", <p>diff içeriği</p>);
    useInspectorContent("ledger", <p>defter içeriği</p>);
    return null;
  }

  it("başlıkta hedef etiketi gösterilir; hedef aktif koşuyla uyuşuyorsa içerik görünür", () => {
    render(
      <Provider initial={{ activeRunId: "R1" }}>
        <Screen />
      </Provider>,
    );
    act(() => dispatchRef({ type: "openInspector", tab: "diff", target: { kind: "run", runId: "R1" } }));
    expect(screen.getByTestId("inspector-target")).toHaveTextContent("Koşu R1");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("diff içeriği");
  });

  it("hedef aktif koşuyla uyuşmuyorsa Diff/DAG içeriği yerine boş durum gösterilir", () => {
    render(
      <Provider initial={{ activeRunId: "R2" }}>
        <Screen />
      </Provider>,
    );
    act(() => dispatchRef({ type: "openInspector", tab: "diff", target: { kind: "run", runId: "R1" } }));
    expect(screen.getByRole("tabpanel")).not.toHaveTextContent("diff içeriği");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("başka bir koşuya/oturuma işaret ediyor");
  });

  it("Karar Defteri oturum hedefi ister: oturum hedefi + seçili oturum → içerik; koşu hedefi → boş durum", () => {
    render(
      <Provider initial={{ selectedSession: { ask: null, design: "S1" } }}>
        <Screen />
      </Provider>,
    );
    act(() => dispatchRef({ type: "openInspector", tab: "ledger", target: { kind: "session", sessionId: "S1" } }));
    expect(screen.getByTestId("inspector-target")).toHaveTextContent("Oturum S1");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("defter içeriği");
    act(() => dispatchRef({ type: "openInspector", tab: "ledger", target: { kind: "run", runId: "R1" } }));
    expect(screen.getByRole("tabpanel")).not.toHaveTextContent("defter içeriği");
  });

  it("hedef yoksa (null) aktif bağlam varsayılır ve içerik görünür", () => {
    render(
      <Provider>
        <Screen />
      </Provider>,
    );
    act(() => dispatchRef({ type: "openInspector", tab: "diff" }));
    expect(screen.queryByTestId("inspector-target")).toBeNull();
    expect(screen.getByRole("tabpanel")).toHaveTextContent("diff içeriği");
  });

  it("çekmece kapalıyken içerik güncellemeleri sağlayıcıyı/çekmeceyi yeniden çizmez (depo aboneliği yok)", () => {
    let renders = 0;
    function Counter() {
      renders++;
      return null;
    }
    let setN: (n: number) => void = () => {};
    function Host() {
      const [n, set] = useState(0);
      setN = set;
      useInspectorContent("diff", <p>içerik {n}</p>);
      return <Counter />;
    }
    render(
      <Provider>
        <Host />
      </Provider>,
    );
    const before = renders;
    act(() => setN(1));
    act(() => setN(2));
    // yalnız Host'un kendi yeniden çizimi (2); ek zincirleme yeniden çizim yok
    expect(renders - before).toBe(2);
    act(() => dispatchRef({ type: "openInspector", tab: "diff" }));
    expect(screen.getByRole("tabpanel")).toHaveTextContent("içerik 2");
    act(() => setN(3));
    expect(screen.getByRole("tabpanel")).toHaveTextContent("içerik 3");
  });
});

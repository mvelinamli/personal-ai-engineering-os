// "Dosyaya git": arama, klavye, sekme açma, proje yok durumu.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { ShellProvider, useShell, type ShellState } from "../layout/shellState";
import { expectEnglishUi, useEnglish } from "../test/en";
import { QuickOpen } from "./QuickOpen";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

let st: ShellState;
function Probe() {
  st = useShell().state;
  return null;
}

function setup(projectId: string | null, files: (q: string) => Response = () => json(200, { paths: [], truncated: false })) {
  const urls: URL[] = [];
  const f = vi.fn(async (url: string | URL | Request) => {
    const u = new URL(String(url));
    urls.push(u);
    if (u.pathname === "/api/projects/p1/files") return files(u.searchParams.get("query") ?? "");
    return json(404, { code: "x", message: "x" });
  });
  const api = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
  const onClose = vi.fn();
  render(
    <ApiContext.Provider value={api}>
      <ShellProvider initial={{ activeProjectId: projectId, view: "lab" }}>
        <QuickOpen onClose={onClose} />
        <Probe />
      </ShellProvider>
    </ApiContext.Provider>,
  );
  return { urls, onClose };
}

const PATHS = ["src/app.ts", "src/lib/util.ts", "README.md"];
const ok = (q: string) => json(200, { paths: q ? PATHS.filter((p) => p.includes(q)) : PATHS, truncated: false });

describe("QuickOpen", () => {
  it("dosyaları listeler, yazınca arar, Enter seçileni dosya sekmesi olarak açar", async () => {
    const { urls, onClose } = setup("p1", ok);
    const box = screen.getByRole("combobox", { name: "Dosyaya git" });
    await screen.findByRole("option", { name: /src\/app\.ts/ });
    fireEvent.change(box, { target: { value: "util" } });
    await waitFor(() => expect(screen.getAllByRole("option")).toHaveLength(1));
    expect(urls.at(-1)?.searchParams.get("query")).toBe("util");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(st.tabs.map((t) => t.id)).toEqual(["file:p1:src/lib/util.ts"]);
    expect(st.tabs[0]?.preview).toBe(false);
    expect(st.view).toBe("workspace");
    expect(onClose).toHaveBeenCalled();
  });

  it("aşağı ok sonraki sonucu seçer; tıklama açar", async () => {
    setup("p1", ok);
    const box = screen.getByRole("combobox");
    await screen.findByRole("option", { name: /README/ });
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true");
    fireEvent.click(screen.getByRole("option", { name: /README\.md/ }));
    expect(st.activeTabId).toBe("file:p1:README.md");
  });

  it("eşleşme yoksa boş durum; hata uyarı olarak gösterilir", async () => {
    setup("p1", () => json(200, { paths: [], truncated: false }));
    expect(await screen.findByText("Eşleşen dosya yok.")).toBeInTheDocument();
  });

  it("hata durumu", async () => {
    setup("p1", () => json(500, { code: "internal_error", message: "boom" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Dosyalar listelenemedi");
  });

  it("proje seçili değilse yönlendirir ve istek atmaz", () => {
    const { urls } = setup(null);
    expect(screen.getByText("Dosyalarını açmak için önce bir proje seçin.")).toBeInTheDocument();
    expect(urls).toHaveLength(0);
  });

  it("proje yokken odaklı 'Kapat' düğmesi vardır ve kapatır", () => {
    const { onClose } = setup(null);
    const btn = screen.getByRole("button", { name: "Kapat" });
    expect(btn).toHaveFocus();
    fireEvent.click(btn);
    expect(onClose).toHaveBeenCalled();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("Esc kapatır", async () => {
    const { onClose } = setup("p1", ok);
    await screen.findByRole("option", { name: /README/ });
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});

describe("QuickOpen (EN)", () => {
  useEnglish();
  it("İngilizce metinler", async () => {
    setup("p1", ok);
    await screen.findByRole("option", { name: /README/ });
    expect(screen.getByPlaceholderText("Type a file name…")).toBeInTheDocument();
    expectEnglishUi();
  });
});

// Gezgin dosya ağacı: tembel yükleme, klavye, aria, sekme açma, hata/boş/kesik durumlar.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { expectEnglishUi, useEnglish } from "../test/en";
import { FileTree } from "./FileTree";
import { ShellProvider, useShell, type ShellState } from "./shellState";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const dir = (name: string, path = name) => ({ name, path, kind: "dir" });
const file = (name: string, path = name) => ({ name, path, kind: "file", size: 10 });

function client(tree: (path: string) => Response) {
  const calls: string[] = [];
  const f = vi.fn(async (url: string | URL | Request) => {
    const u = new URL(String(url));
    calls.push(u.pathname + u.search);
    if (u.pathname === "/api/projects/p1/tree") return tree(u.searchParams.get("path") ?? "");
    return json(404, { code: "x", message: "x" });
  });
  return { api: new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch }), calls };
}

let st: ShellState;
function Probe() {
  st = useShell().state;
  return null;
}
function setup(tree: (path: string) => Response) {
  const c = client(tree);
  render(
    <ApiContext.Provider value={c.api}>
      <ShellProvider initial={{ activeProjectId: "p1" }}>
        <FileTree projectId="p1" projectName="demo" />
        <Probe />
      </ShellProvider>
    </ApiContext.Provider>,
  );
  return c;
}

const TREE: Record<string, unknown> = {
  "": { path: "", entries: [dir("src"), dir("docs"), file("README.md")], truncated: false },
  src: { path: "src", entries: [dir("ui", "src/ui"), file("a.ts", "src/a.ts")], truncated: false },
  "src/ui": { path: "src/ui", entries: [file("b.tsx", "src/ui/b.tsx")], truncated: false },
  docs: { path: "docs", entries: [], truncated: false },
};
const ok = (p: string) => json(200, TREE[p] ?? { path: p, entries: [], truncated: false });

describe("FileTree", () => {
  it("kökü yükler; role=tree/treeitem, aria-expanded ve aria-level doğru", async () => {
    const { calls } = setup(ok);
    const tree = await screen.findByRole("tree", { name: "demo dosyaları" });
    const items = within(tree).getAllByRole("treeitem");
    expect(items.map((i) => i.textContent)).toEqual(["▸src", "▸docs", "README.md"]);
    expect(items[0]).toHaveAttribute("aria-expanded", "false");
    expect(items[2]).not.toHaveAttribute("aria-expanded");
    expect(items[0]).toHaveAttribute("aria-level", "1");
    expect(calls).toHaveLength(1);
  });

  it("klasöre tıklayınca yalnız o dizin tembel yüklenir; ikinci tık kapatır, yeniden açınca yeniden yüklemez", async () => {
    const { calls } = setup(ok);
    const src = (await screen.findAllByRole("treeitem"))[0]!;
    fireEvent.click(within(src).getByText("src"));
    expect(await screen.findByText("a.ts")).toBeInTheDocument();
    expect(src).toHaveAttribute("aria-expanded", "true");
    expect(calls.some((c) => c.includes("path=src"))).toBe(true);
    expect(screen.getByText("a.ts").closest("[role=treeitem]")).toHaveAttribute("aria-level", "2");
    fireEvent.click(within(src).getAllByText("src")[0]!);
    expect(screen.queryByText("a.ts")).toBeNull();
    fireEvent.click(within(src).getAllByText("src")[0]!);
    expect(await screen.findByText("a.ts")).toBeInTheDocument();
    expect(calls.filter((c) => c.includes("path=src") && !c.includes("src%2F"))).toHaveLength(1);
  });

  it("tek tık ön izleme, çift tık kalıcı dosya sekmesi açar", async () => {
    setup(ok);
    const readme = (await screen.findAllByRole("treeitem"))[2]!;
    fireEvent.click(within(readme).getByText("README.md"));
    expect(st.activeTabId).toBe("file:p1:README.md");
    expect(st.tabs[0]).toMatchObject({ kind: "file", title: "README.md", preview: true, ref: { projectId: "p1", path: "README.md" } });
    fireEvent.doubleClick(within(readme).getByText("README.md"));
    expect(st.tabs[0]?.preview).toBe(false);
  });

  it("klavye: ↓↑ gezinir, → açar / ilk çocuğa, ← kapatır / ebeveyne, Enter dosyayı kalıcı açar", async () => {
    setup(ok);
    const tree = await screen.findByRole("tree");
    const at = () => document.activeElement?.getAttribute("data-path");
    const first = screen.getAllByRole("treeitem")[0]!;
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowRight" });
    await screen.findByText("a.ts");
    fireEvent.keyDown(first, { key: "ArrowRight" });
    await waitFor(() => expect(at()).toBe("src/ui"));
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    await waitFor(() => expect(at()).toBe("src/a.ts"));
    fireEvent.keyDown(document.activeElement!, { key: "ArrowLeft" });
    await waitFor(() => expect(at()).toBe("src"));
    fireEvent.keyDown(document.activeElement!, { key: "End" });
    await waitFor(() => expect(at()).toBe("README.md"));
    fireEvent.keyDown(document.activeElement!, { key: "Enter" });
    expect(st.tabs[0]).toMatchObject({ id: "file:p1:README.md", preview: false });
    fireEvent.keyDown(document.activeElement!, { key: "Home" });
    await waitFor(() => expect(at()).toBe("src"));
    fireEvent.keyDown(document.activeElement!, { key: "ArrowLeft" });
    expect(screen.queryByText("a.ts")).toBeNull();
    expect(tree).toBeInTheDocument();
    // Gezinme tek sekme duraklı (roving tabindex).
    expect(screen.getAllByRole("treeitem").filter((i) => i.tabIndex === 0)).toHaveLength(1);
  });

  it("boş kök, kesik liste ve hata durumları (tekrar dene dahil)", async () => {
    let fail = true;
    const { calls } = setup((p) =>
      fail ? json(400, { code: "invalid_path", message: "bad" }) : json(200, { path: p, entries: [file("x")], truncated: true }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("Yüklenemedi");
    expect(screen.getByRole("alert")).toHaveTextContent("invalid_path");
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Tekrar dene" }));
    expect(await screen.findByText("Liste kesildi; tüm girdiler gösterilmiyor.")).toBeInTheDocument();
    expect(calls).toHaveLength(2);
  });

  it("boş klasör bilgisi", async () => {
    setup(() => json(200, { path: "", entries: [], truncated: false }));
    expect(await screen.findByText("Bu klasör boş.")).toBeInTheDocument();
  });

  it("alt dizin hatası yalnız o dizinde görünür", async () => {
    setup((p) => (p === "" ? json(200, TREE[""]) : json(404, { code: "not_found", message: "yok" })));
    fireEvent.click(within((await screen.findAllByRole("treeitem"))[0]!).getByText("src"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Yüklenemedi");
    expect(screen.getAllByRole("treeitem")).toHaveLength(3);
  });

  it("geçersiz yanıt gövdesi (entries yok) çökertmez", async () => {
    setup(() => json(200, []));
    expect(await screen.findByText("Bu klasör boş.")).toBeInTheDocument();
  });
});

describe("FileTree (en)", () => {
  useEnglish();
  it("İngilizce metinler", async () => {
    setup(() => json(200, { path: "", entries: [], truncated: false }));
    await screen.findByText("This folder is empty.");
    expectEnglishUi();
  });
});

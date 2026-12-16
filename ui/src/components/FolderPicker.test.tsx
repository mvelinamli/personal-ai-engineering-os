// Klasör seçici: gezinme, klavye, gizli klasörler, hatalar, elle yol yedeği.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { expectEnglishUi, useEnglish } from "../test/en";
import { FolderPicker, type PickedFolder } from "./FolderPicker";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const HOME = "/home/u";
const ent = (name: string, parent = HOME, over: Record<string, unknown> = {}) => ({
  name,
  path: `${parent}/${name}`,
  is_git_repo: false,
  is_registered: false,
  ...over,
});
function listing(path: string, entries: unknown[], over: Record<string, unknown> = {}) {
  const parts = path === HOME ? [] : path.slice(HOME.length + 1).split("/");
  let cur = HOME;
  return {
    path,
    parent: path === HOME ? null : path.slice(0, path.lastIndexOf("/")),
    home: HOME,
    breadcrumbs: [{ name: "~", path: HOME }, ...parts.map((p) => ({ name: p, path: (cur = `${cur}/${p}`) }))],
    entries,
    truncated: false,
    is_git_repo: false,
    is_registered: false,
    ...over,
  };
}

const TREE: Record<string, unknown> = {
  [HOME]: listing(HOME, [ent("code"), ent("docs")]),
  [`${HOME}/code`]: listing(`${HOME}/code`, [ent("api", `${HOME}/code`, { is_git_repo: true }), ent("old", `${HOME}/code`, { is_git_repo: true, is_registered: true })]),
  [`${HOME}/code/api`]: listing(`${HOME}/code/api`, [], { is_git_repo: true }),
};

function setup(over: { onSelect?: (f: PickedFolder) => void; initialPath?: string } = {}) {
  const urls: URL[] = [];
  const f = vi.fn(async (url: string | URL | Request) => {
    const u = new URL(String(url));
    urls.push(u);
    if (u.pathname !== "/api/fs/dirs") return json(404, { code: "x", message: "x" });
    const p = u.searchParams.get("path") ?? HOME;
    if (p === "/etc") return json(403, { code: "path_outside_home", message: "m" });
    if (u.searchParams.get("show_hidden") === "true" && p === HOME)
      return json(200, listing(HOME, [ent(".config"), ent("code"), ent("docs")]));
    const l = TREE[p];
    return l ? json(200, l) : json(404, { code: "not_found", message: "m" });
  });
  const api = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
  const onSelect = over.onSelect ?? vi.fn();
  const onCancel = vi.fn();
  render(
    <ApiContext.Provider value={api}>
      <FolderPicker initialPath={over.initialPath} onSelect={onSelect} onCancel={onCancel} />
    </ApiContext.Provider>,
  );
  return { urls, onSelect, onCancel };
}

describe("FolderPicker", () => {
  it("ev dizinini listeler; çift tık açar; git ve ekli rozetleri; Bu klasörü seç", async () => {
    const { onSelect } = setup();
    const list = await screen.findByRole("listbox", { name: "Klasörler" });
    expect(within(list).getAllByRole("option").map((o) => o.textContent)).toEqual(["code", "docs"]);
    fireEvent.doubleClick(within(list).getByRole("option", { name: "code" }));
    await screen.findByRole("option", { name: /api/ });
    expect(screen.getByRole("option", { name: /old/ })).toHaveTextContent("ekli");
    expect(screen.getByRole("option", { name: /api/ })).toHaveTextContent("git");
    fireEvent.doubleClick(screen.getByRole("option", { name: /api/ }));
    await screen.findByText("Burada alt klasör yok.");
    expect(screen.getByRole("status")).toHaveTextContent("Bu klasör bir git deposu.");
    fireEvent.click(screen.getByRole("button", { name: "Bu klasörü seç" }));
    expect(onSelect).toHaveBeenCalledWith({ path: `${HOME}/code/api`, name: "api", isGitRepo: true, isRegistered: false });
  });

  it("klavye: aşağı ok + Enter açar, Backspace yukarı çıkar", async () => {
    setup();
    const list = await screen.findByRole("listbox", { name: "Klasörler" });
    await waitFor(() => expect(list).toHaveFocus());
    fireEvent.keyDown(list, { key: "ArrowDown" });
    expect(within(list).getByRole("option", { name: "docs" })).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(list, { key: "ArrowUp" });
    fireEvent.keyDown(list, { key: "Enter" });
    await screen.findByRole("option", { name: /api/ });
    fireEvent.keyDown(screen.getByRole("listbox"), { key: "Backspace" });
    await waitFor(() => expect(screen.getByRole("option", { name: "docs" })).toBeInTheDocument());
  });

  it("Yukarı düğmesi ve yol parçaları; ev dizininde Yukarı devre dışı", async () => {
    setup({ initialPath: `${HOME}/code` });
    await screen.findByRole("option", { name: /api/ });
    const nav = screen.getByRole("navigation", { name: "Klasör yolu" });
    expect(within(nav).getAllByRole("button").map((b) => b.textContent)).toEqual(["~", "code"]);
    fireEvent.click(screen.getByRole("button", { name: "Üst klasöre git" }));
    await screen.findByRole("option", { name: "docs" });
    expect(screen.getByRole("button", { name: "Üst klasöre git" })).toBeDisabled();
  });

  it("gizli klasörleri göster işareti show_hidden ister", async () => {
    const { urls } = setup();
    await screen.findByRole("option", { name: "code" });
    fireEvent.click(screen.getByRole("checkbox", { name: "Gizli klasörleri göster" }));
    await screen.findByRole("option", { name: ".config" });
    expect(urls.at(-1)?.searchParams.get("show_hidden")).toBe("true");
  });

  it("gelişmiş: elle yol → Git; ev dışı yol anlaşılır hata verir", async () => {
    setup();
    await screen.findByRole("option", { name: "code" });
    fireEvent.click(screen.getByRole("button", { name: "Bunun yerine yol yaz" }));
    const box = screen.getByRole("textbox", { name: "Mutlak yol" });
    fireEvent.change(box, { target: { value: "/etc" } });
    fireEvent.click(screen.getByRole("button", { name: "Git" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Yalnızca ev dizininizin içindeki klasörlere");
    fireEvent.change(box, { target: { value: `${HOME}/code` } });
    fireEvent.click(screen.getByRole("button", { name: "Git" }));
    await screen.findByRole("option", { name: /api/ });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("geçersiz açılış yolunda ev dizinine düşer; Esc ve Vazgeç iptal eder", async () => {
    const { onCancel, urls } = setup({ initialPath: "/gone" });
    await screen.findByRole("option", { name: "docs" });
    expect(urls.map((u) => u.searchParams.get("path"))).toEqual(["/gone", null]);
    fireEvent.click(screen.getByRole("button", { name: "Vazgeç" }));
    expect(onCancel).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(2);
  });
});

describe("FolderPicker (EN)", () => {
  useEnglish();
  it("İngilizce arayüzde Türkçe harf ve ham anahtar yok", async () => {
    setup();
    await screen.findByRole("listbox", { name: "Folders" });
    fireEvent.click(screen.getByRole("button", { name: "Type a path instead" }));
    expect(screen.getByRole("button", { name: "Select this folder" })).toBeInTheDocument();
    expectEnglishUi();
  });
});

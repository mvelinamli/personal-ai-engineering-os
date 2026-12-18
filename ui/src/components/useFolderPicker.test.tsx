// useFolderPicker: Tauri'de yerel pencere (plugin-dialog), tarayıcıda FolderPicker modali yedeği.
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { useEnglish } from "../test/en";
import { useFolderPicker } from "./useFolderPicker";

const m = vi.hoisted(() => ({ open: vi.fn(), isTauri: vi.fn(() => true) }));
vi.mock("@tauri-apps/plugin-dialog", () => ({ open: m.open }));
vi.mock("../desktop/bridge", () => ({ isTauri: m.isTauri }));

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

const listing = (path: string, over: Record<string, unknown> = {}) => ({
  path,
  parent: null,
  home: "/home/u",
  breadcrumbs: [{ name: "~", path: "/home/u" }],
  entries: [],
  truncated: false,
  is_git_repo: false,
  is_registered: false,
  ...over,
});

function Probe({ onSelect, initial = "/home/u/code" }: { onSelect: (f: unknown) => void; initial?: string | undefined }) {
  const { browse, modal } = useFolderPicker(onSelect);
  return (
    <>
      <button onClick={() => browse(initial)}>go</button>
      {modal}
    </>
  );
}

function setup(onSelect = vi.fn(), fetchImpl?: (url: string) => Response | Promise<Response>, initial?: string) {
  const fetchFn = vi.fn(async (url: string | URL | Request) => (fetchImpl ? fetchImpl(String(url)) : json(listing("/home/u"))));
  const api = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as unknown as typeof fetch });
  const view = render(
    <ApiContext.Provider value={api}>
      <Probe onSelect={onSelect} {...(initial !== undefined ? { initial } : {})} />
    </ApiContext.Provider>,
  );
  return { onSelect, fetchFn, view };
}

describe("useFolderPicker", () => {
  useEnglish();
  beforeEach(() => {
    m.open.mockReset();
    m.isTauri.mockReturnValue(true);
  });

  it("Tauri: yerel pencere açılır, seçilen yol git bilgisiyle döner", async () => {
    m.open.mockResolvedValue("/home/u/code/api");
    const { onSelect } = setup(vi.fn(), () => json(listing("/home/u/code/api", { is_git_repo: true })));
    fireEvent.click(screen.getByText("go"));
    await waitFor(() => expect(onSelect).toHaveBeenCalled());
    expect(m.open).toHaveBeenCalledWith({ directory: true, multiple: false, defaultPath: "/home/u/code" });
    expect(onSelect).toHaveBeenCalledWith({ path: "/home/u/code/api", name: "api", isGitRepo: true, isRegistered: false });
    expect(screen.queryByTestId("folder-picker")).toBeNull();
  });

  it("Tauri: iptal (null) → seçim yok, modal yok", async () => {
    m.open.mockResolvedValue(null);
    const { onSelect, fetchFn } = setup();
    await act(async () => {
      fireEvent.click(screen.getByText("go"));
    });
    expect(m.open).toHaveBeenCalled();
    expect(onSelect).not.toHaveBeenCalled();
    expect(fetchFn).not.toHaveBeenCalled();
    expect(screen.queryByTestId("folder-picker")).toBeNull();
  });

  it("Tauri: git bilgisi alınamazsa yine de yol döner (bilgi bilinmiyor = null)", async () => {
    m.open.mockResolvedValue("/tmp/x");
    const { onSelect } = setup(vi.fn(), () => new Response(JSON.stringify({ code: "path_outside_home", message: "x" }), { status: 400 }));
    fireEvent.click(screen.getByText("go"));
    await waitFor(() => expect(onSelect).toHaveBeenCalledWith({ path: "/tmp/x", name: "x", isGitRepo: null, isRegistered: null }));
  });

  it("Tauri: open fırlatırsa FolderPicker modal yedeğine geçilir", async () => {
    m.open.mockRejectedValue(new Error("no dialog"));
    const { onSelect } = setup();
    fireEvent.click(screen.getByText("go"));
    expect(await screen.findByTestId("folder-picker")).toBeTruthy();
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("defaultPath: göreli yol veya yoksa anahtar hiç gönderilmez", async () => {
    m.open.mockResolvedValue(null);
    setup(vi.fn(), undefined, "code/rel");
    await act(async () => {
      fireEvent.click(screen.getByText("go"));
    });
    expect(m.open).toHaveBeenCalledWith({ directory: true, multiple: false });
    expect(Object.keys(m.open.mock.calls[0]![0])).not.toContain("defaultPath");
  });

  it("Windows yolu: ad doğru çıkar, defaultPath iletilir", async () => {
    m.open.mockResolvedValue("C:\\Users\\u\\proje");
    const { onSelect } = setup(vi.fn(), undefined, "C:\\Users\\u");
    fireEvent.click(screen.getByText("go"));
    await waitFor(() => expect(onSelect).toHaveBeenCalled());
    expect(m.open).toHaveBeenCalledWith({ directory: true, multiple: false, defaultPath: "C:\\Users\\u" });
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ path: "C:\\Users\\u\\proje", name: "proje" }));
  });

  it("çift browse çağrısında tek open açılır", async () => {
    let resolve!: (v: string | null) => void;
    m.open.mockReturnValue(new Promise<string | null>((r) => (resolve = r)));
    setup();
    fireEvent.click(screen.getByText("go"));
    fireEvent.click(screen.getByText("go"));
    expect(m.open).toHaveBeenCalledTimes(1);
    await act(async () => resolve(null));
    fireEvent.click(screen.getByText("go")); // pencere kapanınca yeniden açılabilir
    expect(m.open).toHaveBeenCalledTimes(2);
  });

  it("unmount sonrası onSelect çağrılmaz", async () => {
    let resolve!: (v: string | null) => void;
    m.open.mockReturnValue(new Promise<string | null>((r) => (resolve = r)));
    const { onSelect, view } = setup();
    fireEvent.click(screen.getByText("go"));
    view.unmount();
    await act(async () => resolve("/home/u/code/api"));
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("Tarayıcı: yerel pencere çağrılmaz, FolderPicker modali açılır ve seçim döner", async () => {
    m.isTauri.mockReturnValue(false);
    const { onSelect } = setup();
    fireEvent.click(screen.getByText("go"));
    expect(await screen.findByTestId("folder-picker")).toBeTruthy();
    expect(m.open).not.toHaveBeenCalled();
    const select = screen.getByRole("button", { name: "Select this folder" });
    await waitFor(() => expect((select as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(select);
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ path: "/home/u" }));
    expect(screen.queryByTestId("folder-picker")).toBeNull();
  });
});

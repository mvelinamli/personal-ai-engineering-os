// Salt okunur dosya görüntüleyici: metin, ikili, kesik, hata durumları, satıra kaydırma, başlığı yoldan alma.
import { render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import { ApiContext } from "../../hooks";
import { ShellProvider, useShell, type EditorTab, type ShellState } from "../../layout/shellState";
import { fileTab } from "../../layout/tabs";
import { expectEnglishUi, useEnglish } from "../../test/en";
import { FileView } from "./FileView";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

let st: ShellState;
function Probe() {
  st = useShell().state;
  return null;
}

function setup(res: () => Response, tab: EditorTab = fileTab("p1", "src/a.ts")) {
  const urls: string[] = [];
  const f = vi.fn(async (url: string | URL | Request) => {
    urls.push(String(url));
    return res();
  });
  const api = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
  render(
    <ApiContext.Provider value={api}>
      <ShellProvider initial={{ tabs: [tab], activeTabId: tab.id }}>
        <FileView tab={tab} />
        <Probe />
      </ShellProvider>
    </ApiContext.Provider>,
  );
  return urls;
}

const FILE = (over: Record<string, unknown> = {}) => ({ path: "src/a.ts", size: 20, binary: false, content: "one\ntwo\n\nfour\n", truncated: false, ...over });

describe("FileView", () => {
  it("metni satır numaralarıyla, salt okunur olarak gösterir (sondaki boş satır sayılmaz)", async () => {
    const urls = setup(() => json(200, FILE()));
    const region = await screen.findByRole("region", { name: "src/a.ts içeriği" });
    expect(urls[0]).toBe("http://x/api/projects/p1/file?path=src%2Fa.ts");
    expect(region.querySelectorAll("[data-line]")).toHaveLength(4);
    expect(within(region.querySelector('[data-line="4"]') as HTMLElement).getByText("four")).toBeInTheDocument();
    expect(screen.getByText("Salt okunur")).toBeInTheDocument();
    expect(screen.getByText("4 satır")).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("ref.line varsa o satırı vurgular ve görünüme kaydırır", async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    setup(() => json(200, FILE()), fileTab("p1", "src/a.ts", { line: 2 }));
    const region = await screen.findByRole("region");
    expect(region.querySelector('[data-line="2"]')).toHaveAttribute("aria-current", "location");
    expect(region.querySelector('[data-line="1"]')).not.toHaveAttribute("aria-current");
    expect(scroll).toHaveBeenCalled();
  });

  it("ikili dosyada bildirim gösterir, içerik göstermez", async () => {
    setup(() => json(200, FILE({ binary: true, content: null, size: 2048 })));
    expect(await screen.findByText("Bu bir ikili dosya (2048 bayt); gösterilemiyor.")).toBeInTheDocument();
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("kesik dosyada uyarı ve ilk bölüm", async () => {
    setup(() => json(200, FILE({ truncated: true, size: 5000000 })));
    expect(await screen.findByRole("status")).toHaveTextContent("5000000 bayt");
    expect(screen.getByRole("region")).toBeInTheDocument();
  });

  it("boş dosya", async () => {
    setup(() => json(200, FILE({ content: "", size: 0 })));
    expect(await screen.findByText("Dosya boş.")).toBeInTheDocument();
  });

  it.each([
    ["invalid_path", "Hedef yol geçersiz"],
    ["symlink_rejected", "Sembolik bağlantılar izlenmez"],
    ["not_found", "Dosya bulunamadı; taşınmış"],
    ["not_a_file", "Yol bir dosya değil"],
  ])("hata kodu %s anlaşılır gösterilir", async (code, text) => {
    setup(() => json(code === "not_found" ? 404 : 400, { code, message: "ham" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("geri yüklenen sekme başlığını yoldan alır", async () => {
    const tab: EditorTab = { id: "file:p1:src/ui/App.tsx", kind: "file", title: "App.tsx:x", ref: { projectId: "p1", path: "src/ui/App.tsx" } };
    setup(() => json(200, FILE({ path: "src/ui/App.tsx" })), tab);
    await waitFor(() => expect(st.tabs[0]?.title).toBe("App.tsx"));
  });
});

describe("FileView (en)", () => {
  useEnglish();
  it("İngilizce metinler", async () => {
    setup(() => json(200, FILE({ binary: true, content: null })));
    await screen.findByText(/binary file/);
    expectEnglishUi();
  });
});

import { describe, expect, it } from "vitest";
import { parseInline, parseMarkdown } from "./markdown";

describe("parseMarkdown", () => {
  it("başlık, paragraf, listeler, alıntı ve yatay çizgi", () => {
    const b = parseMarkdown("# Başlık\nbir\niki\n\n- a\n- b\n\n1. x\n2) y\n\n> alıntı\n\n---");
    expect(b.map((x) => x.kind)).toEqual(["heading", "para", "list", "list", "quote", "hr"]);
    expect(b[0]).toEqual({ kind: "heading", level: 1, text: "Başlık" });
    expect(b[1]).toEqual({ kind: "para", text: "bir\niki" });
    expect(b[2]).toEqual({ kind: "list", ordered: false, items: ["a", "b"] });
    expect(b[3]).toEqual({ kind: "list", ordered: true, items: ["x", "y"] });
  });

  it("çitli kod bloğu dili ve içeriği korunur; kapanmamış blok closed=false", () => {
    const b = parseMarkdown("önce\n```ts\nconst a = 1;\n\n# yorum değil\n```\nsonra");
    expect(b[1]).toEqual({ kind: "code", lang: "ts", code: "const a = 1;\n\n# yorum değil", closed: true });
    expect(b[2]).toEqual({ kind: "para", text: "sonra" });
    expect(parseMarkdown("```\nyarım")[0]).toMatchObject({ kind: "code", closed: false, code: "yarım" });
  });

  it("4 backtick'li aios-task bloğu görev olur; içteki ``` kod bloğu tanımda kalır", () => {
    const text = "Tamam.\n\n````aios-task\n# Giriş sayfasını düzelt\nAdımlar:\n```python\nprint(1)\n```\n````\nSon.";
    const b = parseMarkdown(text);
    expect(b.map((x) => x.kind)).toEqual(["para", "task", "para"]);
    expect(b[1]).toEqual({
      kind: "task",
      title: "Giriş sayfasını düzelt",
      body: "Adımlar:\n```python\nprint(1)\n```",
      closed: true,
    });
  });

  it("3 backtick'li dış çitte bilgi dizgeli iç blok izlenir (iç kapanış dışı kapatmaz)", () => {
    const b = parseMarkdown("```aios-task\nTitle: Testleri ekle\n```ts\nx()\n```\nbitti\n```");
    expect(b).toEqual([{ kind: "task", title: "Testleri ekle", body: "```ts\nx()\n```\nbitti", closed: true }]);
  });

  it("akış sürerken kapanmamış görev bloğu closed=false", () => {
    expect(parseMarkdown("````aios-task\nYarım görev\nde")[0]).toEqual({ kind: "task", title: "Yarım görev", body: "de", closed: false });
  });
});

describe("parseInline", () => {
  it("kod, kalın, eğik ve bağlantı", () => {
    expect(parseInline("a `b*c` **d `x`** *e* [f](https://x.y)")).toEqual([
      { k: "text", v: "a " },
      { k: "code", v: "b*c" },
      { k: "text", v: " " },
      { k: "strong", c: [{ k: "text", v: "d " }, { k: "code", v: "x" }] },
      { k: "text", v: " " },
      { k: "em", c: [{ k: "text", v: "e" }] },
      { k: "text", v: " " },
      { k: "link", c: [{ k: "text", v: "f" }], href: "https://x.y" },
    ]);
  });

  it("biçimsiz metin tek düğümdür; HTML yorumlanmaz", () => {
    expect(parseInline("<b>x</b>")).toEqual([{ k: "text", v: "<b>x</b>" }]);
  });
});

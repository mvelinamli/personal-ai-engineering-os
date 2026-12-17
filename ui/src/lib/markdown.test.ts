import { describe, expect, it } from "vitest";
import { MAX_LINE_CHARS, parseInline, parseMarkdown, taskProposalFromBlocks } from "./markdown";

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

// --- P2-F M1: ReDoS / süre sınırı -----------------------------------------------------------------

/** Patolojik girdiler: eski düzenli ifadeler kübik/karesel geri izliyordu (89 sn'ye kadar). */
function timed(fn: () => unknown): number {
  const t0 = performance.now();
  fn();
  return performance.now() - t0;
}

describe("M1: doğrusal ayrıştırma (süre sınırlı)", () => {
  const under = MAX_LINE_CHARS - 10; // satır sınırının altında: blok desenleri gerçekten çalışır
  const cases: [string, string][] = [
    ["satır içi kod: eşsiz uzun backtick koşusu", "x" + "`".repeat(10_000) + "a"],
    ["satır içi kod: değişen koşu uzunlukları", "``a`".repeat(5_000)],
    ["satır içi kod: tek backtick'ler", "`a ".repeat(6_000)],
    ["başlık sonu", "# a" + " #".repeat(Math.floor(under / 2) - 2) + "x"],
    ["çit açılışı (backtick, bilgi dizgesinde backtick)", "```" + " a".repeat(Math.floor(under / 2) - 2) + "`"],
    ["çit açılışı (tilde)", "~~~" + " a".repeat(Math.floor(under / 2) - 2) + "\u2028"],
    ["liste + satır ayırıcı", "- " + " ".repeat(under - 4) + "\u2028"],
    ["yatay çizgi benzeri", "- ".repeat(Math.floor(under / 2) - 1) + "x"],
    ["açık köşeli ayraçlar", "[".repeat(under)],
    ["bağlantı hedefi kapanmıyor", "[a](".repeat(Math.floor(under / 4))],
    ["kalın açılışları", "**a".repeat(Math.floor(under / 3))],
    ["eğik açılışları", "*a ".repeat(Math.floor(under / 3))],
    ["alt çizgiler", "_".repeat(under)],
    ["iç içe kalın/bağlantı", "**[*a*](b) ".repeat(Math.floor(under / 12))],
    ["çok satırlı paragraf (satır içi tek parça)", ("`".repeat(3) + "x\n").repeat(1) + "a`".repeat(20_000)],
  ];
  for (const [name, input] of cases) {
    it(`${name} < 200 ms`, () => {
      const ms = timed(() => {
        for (const b of parseMarkdown(input)) {
          if (b.kind === "para" || b.kind === "heading" || b.kind === "quote") parseInline(b.text);
          if (b.kind === "list") b.items.forEach((x) => parseInline(x));
        }
        parseInline(input);
      });
      expect(ms).toBeLessThan(200);
    });
  }

  it("20 000 karakteri aşan satır düz metin paragrafıdır (yapı ve satır içi biçim yok)", () => {
    const long = "# " + "**a** ".repeat(4_000);
    expect(long.length).toBeGreaterThan(MAX_LINE_CHARS);
    const b = parseMarkdown(`önce\n${long}\nsonra`);
    expect(b.map((x) => x.kind)).toEqual(["para", "para", "para"]);
    expect(b[1]).toEqual({ kind: "para", text: long, plain: true });
  });
});

describe("M1: davranış korunur", () => {
  it("satır içi kod koşu uzunluğuyla eşleşir; eşsiz koşu düz metindir; tek boşluk kırpılır", () => {
    expect(parseInline("a ``b`c`` d")).toEqual([
      { k: "text", v: "a " },
      { k: "code", v: "b`c" },
      { k: "text", v: " d" },
    ]);
    expect(parseInline("``x`")).toEqual([{ k: "text", v: "``x`" }]);
    expect(parseInline("`` `a` ``")).toEqual([{ k: "code", v: "`a`" }]);
  });

  it("başlık sonundaki # dizisi ve boşluklar atılır", () => {
    expect(parseMarkdown("## Başlık ##  ")[0]).toEqual({ kind: "heading", level: 2, text: "Başlık" });
    expect(parseMarkdown("####### yedi")[0]).toEqual({ kind: "para", text: "####### yedi" });
  });

  it("yatay çizgi: aynı karakterden en az üç, arada boşluk olabilir", () => {
    expect(parseMarkdown("- - -")[0]).toEqual({ kind: "hr" });
    expect(parseMarkdown("***")[0]).toEqual({ kind: "hr" });
    expect(parseMarkdown("-*-")[0]).not.toEqual({ kind: "hr" });
  });

  it("çit bilgi dizgesi: ilk sözcük dil; backtick çitinde backtick varsa çit değildir", () => {
    expect(parseMarkdown("```  ts başlık=1\nx\n```")[0]).toEqual({ kind: "code", lang: "ts", code: "x", closed: true });
    expect(parseMarkdown("```a`b\nx")[0]).toEqual({ kind: "para", text: "```a`b\nx" });
    expect(parseMarkdown("~~~a`b\nx\n~~~")[0]).toEqual({ kind: "code", lang: "a`b", code: "x", closed: true });
  });

  it("bağlantı: hedefte boşluk ya da metinde satır sonu varsa bağlantı değil; javascript: yalnız metin hedefidir", () => {
    expect(parseInline("[a](b c)")).toEqual([{ k: "text", v: "[a](b c)" }]);
    expect(parseInline("[a\nb](c)")).toEqual([{ k: "text", v: "[a\nb](c)" }]);
    expect(parseInline("[x](javascript:alert(1))")).toEqual([
      { k: "link", c: [{ k: "text", v: "x" }], href: "javascript:alert(1" },
      { k: "text", v: ")" },
    ]);
  });

  it("liste, girintili çit satırıyla kesilir (görev bloğu listenin devamı sayılmaz)", () => {
    const b = parseMarkdown("- madde\n  ````aios-task\n  Başlık\n  Tanım\n  ````");
    expect(b.map((x) => x.kind)).toEqual(["list", "task"]);
    expect(b[1]).toEqual({ kind: "task", title: "Başlık", body: "Tanım", closed: true });
  });
});

// --- P2-F m7: daemon `session/task_proposal.parse_task_block` ile parite --------------------------
// Aynı sabit liste daemon/tests/session/test_task_proposal.py `PARITY_CASES` içinde de vardır; iki taraf
// aynı sonucu bekler ([başlık, tanım] ya da null).
const PARITY_CASES: [string, [string, string] | null][] = [
  ["Tamam.\n\n````aios-task\n# Giriş sayfasını düzelt\nAdımlar:\n```python\nprint(1)\n```\n````\nSon.", ["Giriş sayfasını düzelt", "Adımlar:\n```python\nprint(1)\n```"]],
  ["```aios-task\nTitle: Testleri ekle\n```ts\nx()\n```\nbitti\n```", ["Testleri ekle", "```ts\nx()\n```\nbitti"]],
  ["```markdown\n```aios-task\nÖrnek\nTanım\n```\n```", null],
  ["`````markdown\n````aios-task\nÖrnek\nTanım\n````\n`````", null],
  ["~~~\n````aios-task\nÖrnek\nTanım\n````\n~~~", null],
  ["```md\n````aios-task\nÖrnek\nTanım\n````\n```\n\n````aios-task\nGerçek\nYapılacak iş\n````", null],
  ["`````md\n````aios-task\nÖrnek\nTanım\n````\n`````\n\n````aios-task\nGerçek\nYapılacak iş\n````", ["Gerçek", "Yapılacak iş"]],
  ["````aios-task\nYarım\ntanım", null],
  ["````aios-task\nBir\nilk\n````\n```\nkapanmamış kod", ["Bir", "ilk"]],
  ["````aios-task\nBir\nilk\n````\n````aios-task\nİki\nikinci\n````", ["İki", "ikinci"]],
  ["````aios-task\nBir\nilk\n````\n````aios-task\nİki", null],
  ["````aios-task\nYalnız başlık\n````", null],
  ["```aios-task\nBaşlık: T\nR\n```\nsonra\n```", ["T", "R"]],
  ["- madde\n  ````aios-task\n  Girintili\n  tanım\n  ````", ["Girintili", "tanım"]],
  ["```a`b\n````aios-task\nBilgi\ndizgesi\n````", ["Bilgi", "dizgesi"]],
  ["> ````aios-task\n> Alıntı\n> tanım\n> ````", null],
  ["    ````aios-task\n    Dört boşluk\n    tanım\n    ````", null],
  ["````AIOS-TASK\nBüyük harf\ntanım\n````", ["Büyük harf", "tanım"]],
];

describe("m7: aios-task paritesi (daemon ile aynı girdiler)", () => {
  for (const [input, expected] of PARITY_CASES) {
    it(JSON.stringify(input).slice(0, 60), () => {
      const got = taskProposalFromBlocks(parseMarkdown(input));
      expect(got ? [got.title, got.request] : null).toEqual(expected);
    });
  }
});

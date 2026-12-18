"""Varsayılan yönlendirme bölgesi üreticisi (ADR-011 değişikliği, 2026-12-16).

Saf modül: I/O yok, LLM yok, saat/rastgelelik yok. ``routing_policy.yaml`` şablonundaki
``# >>> aios:default-verifiers`` ... ``# <<< aios:default-verifiers`` bölgesini, bağlanan
sağlayıcılara göre yeniden üretir: doğrulayıcı zincirinde Codex ilk, Antigravity (``agy``) ikinci,
Claude son çare; mimar birincil Claude opus, Antigravity (bağlıysa) yedek
(mimar istemleri büyüktür; agy istemi argv'den alır, 100 KB üstü yedeğe düşer). Yalnız ``providers``
içinde adı geçen sağlayıcılar yazılır; böylece üretilen politika her zaman aynı kurulumun
yapılandırmasıyla doğrulanır (``validate_cross``). ``providers`` boşsa çıktı şablonun kendi
bölgesiyle birebir aynıdır (yalnız Claude).
"""

from collections.abc import Collection

ANTIGRAVITY = "antigravity_cli"
CODEX = "codex_cli"
CLAUDE = "claude_cli"
BEGIN = "  # >>> aios:default-verifiers"
END = "  # <<< aios:default-verifiers"


def _ref(provider: str, model: str) -> str:
    return f'{{ provider: "{provider}", model: "{model}" }}'


def _chain(name: str, refs: list[str]) -> list[str]:
    return [f"  {name}:", "    candidates:", *(f"      - {r}" for r in refs)]


def render_region(providers: Collection[str], header: list[str]) -> str:
    """Bölge metni (BEGIN/END dahil). ``header`` şablondaki açıklama satırlarıdır."""
    agy = ANTIGRAVITY in providers
    codex = CODEX in providers
    architect = [_ref(CLAUDE, "opus"), _ref(ANTIGRAVITY, "pro")] if agy else [_ref(CLAUDE, "opus")]
    full = [
        *([_ref(CODEX, "default")] if codex else []),
        *([_ref(ANTIGRAVITY, "pro")] if agy else []),
        _ref(CLAUDE, "opus"),
    ]
    light = [
        *([_ref(CODEX, "default")] if codex else []),
        *([_ref(ANTIGRAVITY, "flash")] if agy else []),
        _ref(CLAUDE, "haiku"),
    ]
    lines = [BEGIN, *header, "  architect_wide_context:", f"    primary: {architect[0]}"]
    lines += [f"    fallback: [{', '.join(architect[1:])}]", "    context_budget_chars: 400000"]
    lines += _chain("verifier_light", light)
    lines += _chain("verifier_full", full)
    lines.append(END)
    return "\n".join(lines) + "\n"


def render_routing_policy(template: str, providers: Collection[str]) -> str:
    """Şablondaki varsayılan bölgeyi ``providers``'a göre yeniden yazar; bölge yoksa aynen döner."""
    start = template.find(BEGIN)
    end = template.find(END)
    if start < 0 or end < start:
        return template
    end_line = template.find("\n", end)
    stop = len(template) if end_line < 0 else end_line + 1
    region = template[start:stop].splitlines()
    header = [ln for ln in region[1:-1] if ln.lstrip().startswith("#")]
    rendered = render_region(providers, header)
    if "\r\n" in template:  # Windows'ta CRLF'li şablon: bölge de aynı satır sonunu korusun
        rendered = rendered.replace("\r\n", "\n").replace("\n", "\r\n")
    return template[:start] + rendered + template[stop:]

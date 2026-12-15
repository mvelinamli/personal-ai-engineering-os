from aios_daemon.session.ask_hints import (
    compose_prompt,
    extract_candidates,
    filter_protected,
    matches_protected,
    select_context_files,
)

FILES = ["src/a.py", "src/slicer.py", "src/pkg/util.py", "README.md", ".aios/context.md"]
SYMS = {"src/a.py": ["Alpha", "run_task"], "src/pkg/util.py": ["helper_fn"]}


def test_extract_paths_and_symbols() -> None:
    h = extract_candidates("Neden `run_task` ve ReadOnlyGuard, src/slicer.py içinde fail_fast?")
    assert "src/slicer.py" in h.paths
    assert {"run_task", "ReadOnlyGuard", "fail_fast"} <= set(h.symbols)


def test_select_by_path_symbol_and_stem() -> None:
    assert select_context_files("slicer.py ne yapar?", FILES, SYMS) == ["src/slicer.py"]
    assert select_context_files("run_task nerede?", FILES, SYMS) == ["src/a.py"]
    assert select_context_files("`helper_fn` kim çağırıyor", FILES, SYMS) == ["src/pkg/util.py"]
    # yol puanı sembolden büyük; sıra deterministik
    out = select_context_files("src/pkg/util.py ve run_task", FILES, SYMS)
    assert out == ["src/pkg/util.py", "src/a.py"]


def test_fallback_and_prior() -> None:
    assert select_context_files("genel soru", FILES, SYMS, fallback_file=".aios/context.md") == [
        ".aios/context.md"
    ]
    assert select_context_files("genel soru", FILES, SYMS) == []
    out = select_context_files(
        "slicer.py", FILES, SYMS, prior_referenced=["src/a.py", "yok.py", "src/slicer.py"]
    )
    assert out == ["src/slicer.py", "src/a.py"]  # yalnız dosya listesindekiler, tekrarsız


def test_max_files_and_prior_cap() -> None:
    files = [f"m{i}.py" for i in range(12)]
    q = " ".join(f"m{i}.py" for i in range(12))
    assert len(select_context_files(q, files, {}, max_files=3)) == 3
    out = select_context_files("x", files, {}, prior_referenced=files, max_prior=2)
    assert out == ["m0.py", "m1.py"]


def test_protected_matching() -> None:
    pats = [".env*", "secrets/**", "config/prod.yaml"]
    assert matches_protected(".env.local", pats)
    assert matches_protected("apps/web/.ENV", pats)
    assert matches_protected("secrets/a/b.txt", pats)
    assert matches_protected("config/prod.yaml", pats)
    assert not matches_protected("src/envelope.py", pats)
    assert not matches_protected("other/config/prod.yaml", pats)
    assert filter_protected(["a.py", ".env"], pats) == ["a.py"]
    assert matches_protected("build/out.js", ["build/"])


def test_compose_prompt_history_budget() -> None:
    hist = [("user", "eski" * 100), ("assistant", "yeni")]
    p = compose_prompt("Soru?", "SLICE", hist, history_chars=50)
    assert "yeni" in p and "eskieski" not in p
    assert p.index("SLICE") < p.index("Soru?")
    assert "## Depo bağlamı" not in compose_prompt("S", "  ", ())

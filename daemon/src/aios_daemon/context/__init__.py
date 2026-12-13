"""AST bağlam dilimleyici (Faz 6A, ADR-004).

Katman: yalnızca `contracts/`, `osutil/` ve tree-sitter kullanır; LLM çağrısı yok (0 token).
`core/` buradan import edebilir; `context/` hiçbir üst katmanı import etmez.
"""

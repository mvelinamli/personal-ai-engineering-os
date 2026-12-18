"""`render_routing_policy`: LF şablonu değişmez davranır; CRLF şablonda satır sonu korunur."""

from __future__ import annotations

import re

from aios_daemon.system.routing_defaults import BEGIN, END, render_routing_policy

_BODY = ["# üst", BEGIN, "  # açıklama", "  old: 1", END, "# alt"]


def test_lf_template_has_no_cr() -> None:
    out = render_routing_policy("\n".join(_BODY) + "\n", {"claude"})
    assert "\r" not in out
    assert out.startswith("# üst\n") and out.endswith(END + "\n# alt\n")
    assert "old: 1" not in out and "architect_wide_context:" in out


def test_crlf_template_has_only_crlf() -> None:
    out = render_routing_policy("\r\n".join(_BODY) + "\r\n", {"claude", "codex"})
    assert "\r\r\n" not in out
    assert not re.search(r"(?<!\r)\n", out)
    assert "architect_wide_context:" in out and "old: 1" not in out
    assert out.startswith("# üst\r\n") and out.endswith(END + "\r\n# alt\r\n")

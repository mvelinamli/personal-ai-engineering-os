from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.drivers.base import (
    apply_schema_check,
    classify_error_text,
    extract_json,
    missing_required,
)
from aios_daemon.drivers.mock import mock_result


def _req(schema: dict[str, Any] | None = None) -> InvokeRequest:
    return InvokeRequest(prompt="p", workdir=Path("."), mode="text_only", output_schema=schema)


def test_extract_whole() -> None:
    assert extract_json(' {"a": 1} ') == {"a": 1}


def test_extract_fenced() -> None:
    assert extract_json('Sonuç:\n```json\n{"a": 2}\n```\nbitti') == {"a": 2}
    assert extract_json('x\n```\n{"a": 3}\n```') == {"a": 3}


def test_extract_in_prose() -> None:
    assert extract_json('Tamam, işte: {"a": {"b": 1}} umarım olur') == {"a": {"b": 1}}


def test_extract_braces_in_string() -> None:
    text = r'önce {"s": "x } y { \" }", "n": 1} sonra'
    assert extract_json(text) == {"s": 'x } y { " }', "n": 1}


def test_extract_list_root_none() -> None:
    assert extract_json("[1, 2, 3]") is None
    assert extract_json("hiç json yok") is None


def test_missing_required() -> None:
    schema = {"required": ["a", "b"]}
    assert missing_required(schema, {"a": 1}) == ["b"]
    assert missing_required({}, {}) == []


@pytest.mark.parametrize(
    "text",
    ["Rate limit exceeded", "usage limit reached", "HTTP 429", "Too Many Requests", "quota"],
)
def test_classify_quota(text: str) -> None:
    assert classify_error_text(text) == "quota_limit"


@pytest.mark.parametrize("text", ["Not logged in", "please /login", "401 error", "Unauthorized"])
def test_classify_auth(text: str) -> None:
    assert classify_error_text(text) == "auth_error"


def test_classify_none_and_no_false_positive() -> None:
    assert classify_error_text("her şey yolunda") is None
    assert classify_error_text("4290 satır işlendi, 1401 dosya") is None


def test_classify_quota_before_auth() -> None:
    assert classify_error_text("unauthorized: rate limit") == "quota_limit"


def test_schema_check_no_schema_returns_same() -> None:
    r = mock_result("m", {"a": 1})
    assert apply_schema_check(r, _req()) is r


def test_schema_check_failures() -> None:
    schema = {"required": ["a"]}
    bad = mock_result("m", None).model_copy(update={"raw_output": "json yok"})
    out = apply_schema_check(bad, _req(schema))
    assert out.error_kind == "schema_error" and out.error_detail
    out = apply_schema_check(mock_result("m", {"b": 1}), _req(schema))
    assert out.error_kind == "schema_error" and "a" in out.error_detail


def test_schema_check_success_fills_parsed() -> None:
    r = mock_result("m", None).model_copy(update={"raw_output": 'x {"a": 1} y'})
    out = apply_schema_check(r, _req({"required": ["a"]}))
    assert out.ok and out.parsed_json == {"a": 1}
    assert r.parsed_json is None

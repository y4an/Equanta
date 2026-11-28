import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from conftest import DEFAULT
from equanta.models import FIELDS
from equanta.web.reader import NOT_A_LISTING, SCHEMA, ReaderError, read_fields

CFG = DEFAULT.online
MARKER = "ZXQ-PLANTED-MARKER-9917"


def _reply(fields=None, is_listing=True, stop_reason="end_turn", text=None):
    if text is None:
        full = {f: {"value": "", "quote": ""} for f in FIELDS}
        full.update(fields or {})
        text = json.dumps({"is_listing": is_listing, "fields": full})
    return SimpleNamespace(
        stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)]
    )


def _client(reply=None, error=None):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        if error:
            raise error
        return reply

    return SimpleNamespace(messages=SimpleNamespace(create=create)), calls


def test_reads_fields_and_quotes():
    client, _ = _client(
        _reply(
            {
                "name": {"value": "Coffee Cart", "quote": "Coffee Cart for sale"},
                "asking_price": {"value": "$600,000", "quote": "Asking Price: $600,000"},
            }
        )
    )
    fields, quotes = read_fields("page", "https://x.test/a", client, CFG)
    assert fields == {"name": "Coffee Cart", "asking_price": "$600,000"}
    assert quotes == {
        "name": "Coffee Cart for sale",
        "asking_price": "Asking Price: $600,000",
    }


def test_whitespace_only_values_dropped():
    client, _ = _client(_reply({"name": {"value": "  ", "quote": "x"}}))
    assert read_fields("page", "u", client, CFG) == ({}, {})


def test_request_shape():
    client, calls = _client(_reply())
    read_fields("page", "https://x.test/a", client, CFG)
    (kw,) = calls
    assert kw["model"] == "claude-haiku-5-5"
    assert kw["max_tokens"] == CFG.reader_max_tokens
    assert kw["output_config"] == {"format": {"type": "json_schema", "schema": SCHEMA}}
    for banned in ("temperature", "top_p", "top_k", "thinking"):
        assert banned not in kw
    assert kw["messages"][-1]["role"] == "user"
    assert "https://x.test/a" in kw["messages"][-1]["content"]


def _page_of(content):
    return content.split("<page>", 1)[1].rsplit("</page>", 1)[0]


def test_page_text_trimmed():
    client, calls = _client(_reply())
    read_fields("a" * 250_000, "u", client, CFG)
    page = _page_of(calls[0]["messages"][-1]["content"])
    assert 0 < len(page.strip("\n")) <= CFG.page_text_max_chars


@pytest.mark.parametrize(
    "reply",
    [
        _reply(stop_reason="refusal"),
        _reply(stop_reason="max_tokens"),
        _reply(text="not json " + MARKER),
        _reply(text=json.dumps(["list", MARKER])),
        _reply(text=json.dumps({"is_listing": True})),
        _reply(is_listing=False),
        SimpleNamespace(stop_reason="end_turn", content=[]),
    ],
)
def test_failures(reply):
    client, _ = _client(reply)
    with pytest.raises(ReaderError) as exc:
        read_fields("page " + MARKER, "https://x.test/" + MARKER, client, CFG)
    assert MARKER not in str(exc.value)


def test_not_a_listing_message():
    client, _ = _client(_reply(is_listing=False))
    with pytest.raises(ReaderError, match="doesn't look like") as exc:
        read_fields("page", "u", client, CFG)
    assert str(exc.value) == NOT_A_LISTING


def test_api_error():
    err = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x"))
    client, _ = _client(error=err)
    with pytest.raises(ReaderError, match="unavailable") as exc:
        read_fields("page " + MARKER, "u", client, CFG)
    assert MARKER not in str(exc.value)


def _objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for v in node.values():
            yield from _objects(v)


def test_schema_strict():
    objs = list(_objects(SCHEMA))
    assert len(objs) == 2 + len(FIELDS)  # top, fields, one per field
    for o in objs:
        assert o["additionalProperties"] is False
        assert sorted(o["required"]) == sorted(o["properties"])
    assert list(SCHEMA["properties"]["fields"]["properties"]) == list(FIELDS)
    assert SCHEMA["properties"]["is_listing"] == {"type": "boolean"}

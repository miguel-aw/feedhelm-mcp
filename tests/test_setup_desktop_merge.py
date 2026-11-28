"""Pure merge of the server entry into a Claude Desktop config: never clobbers, idempotent."""

import copy
import json
from typing import Any

import pytest

from feedhelm_mcp.setup.core.desktop_merge import (
    merge_server_entry,
    parse_desktop_config,
    render_desktop_config,
)
from feedhelm_mcp.setup.core.model import MergeOutcome

ENTRY = {"command": "/abs/bin/feedhelm", "args": ["serve"]}


@pytest.mark.parametrize("raw", [b"", b"  \n\t ", b"{}", b" { } "])
def test_parse_empty_and_blank_give_empty_dict(raw: bytes) -> None:
    assert parse_desktop_config(raw) == ({}, None)


@pytest.mark.parametrize("raw", [b"{not json", b"[]", b'"x"', b"null", b"\xff\xfe", b'{"a": 1,}'])
def test_parse_invalid_json_or_non_object(raw: bytes) -> None:
    assert parse_desktop_config(raw) == (None, MergeOutcome.INVALID_JSON)


def test_parse_valid_object() -> None:
    assert parse_desktop_config(b'{"preferences": {"x": 1}}') == ({"preferences": {"x": 1}}, None)


def test_add_to_empty() -> None:
    merged, outcome = merge_server_entry({}, "feedhelm", ENTRY)
    assert merged == {"mcpServers": {"feedhelm": ENTRY}}
    assert outcome is MergeOutcome.ADDED


def test_add_preserves_other_servers_and_unknown_keys() -> None:
    config = {
        "preferences": {"theme": "dark"},
        "mcpServers": {"other": {"command": "/x", "args": ["a"], "env": {"K": "V"}}},
    }
    merged, outcome = merge_server_entry(config, "feedhelm", ENTRY)
    assert outcome is MergeOutcome.ADDED
    assert merged["preferences"] == {"theme": "dark"}
    assert merged["mcpServers"]["other"] == config["mcpServers"]["other"]
    assert merged["mcpServers"]["feedhelm"] == ENTRY


def test_missing_mcp_servers_key_with_other_keys() -> None:
    merged, outcome = merge_server_entry({"a": 1}, "feedhelm", ENTRY)
    assert outcome is MergeOutcome.ADDED
    assert merged == {"a": 1, "mcpServers": {"feedhelm": ENTRY}}


@pytest.mark.parametrize("bad", [[], "text", None, 5])
def test_wrong_type_is_refused_and_unchanged(bad: Any) -> None:
    config = {"mcpServers": bad, "keep": True}
    merged, outcome = merge_server_entry(config, "feedhelm", ENTRY)
    assert outcome is MergeOutcome.REFUSED_BAD_SHAPE
    assert merged == config


def test_same_entry_is_unchanged() -> None:
    config = {"mcpServers": {"feedhelm": dict(ENTRY)}}
    merged, outcome = merge_server_entry(config, "feedhelm", ENTRY)
    assert outcome is MergeOutcome.UNCHANGED
    assert merged == config


def test_different_entry_under_our_name_is_updated() -> None:
    config = {"mcpServers": {"feedhelm": {"command": "/old", "args": []}, "z": {"command": "/z"}}}
    merged, outcome = merge_server_entry(config, "feedhelm", ENTRY)
    assert outcome is MergeOutcome.UPDATED
    assert merged["mcpServers"]["feedhelm"] == ENTRY
    assert merged["mcpServers"]["z"] == {"command": "/z"}


def test_input_is_never_mutated() -> None:
    config = {"mcpServers": {"other": {"args": ["a"]}}, "x": [1, 2]}
    snapshot = copy.deepcopy(config)
    merged, _ = merge_server_entry(config, "feedhelm", ENTRY)
    merged["mcpServers"]["other"]["args"].append("mutated")
    merged["x"].append(3)
    assert config == snapshot
    entry = {"command": "/a", "args": ["serve"]}
    merged2, _ = merge_server_entry({}, "feedhelm", entry)
    merged2["mcpServers"]["feedhelm"]["args"].append("mutated")
    assert entry == {"command": "/a", "args": ["serve"]}


def test_second_merge_is_unchanged() -> None:
    merged, _ = merge_server_entry({"preferences": {}}, "feedhelm", ENTRY)
    again, outcome = merge_server_entry(merged, "feedhelm", ENTRY)
    assert outcome is MergeOutcome.UNCHANGED
    assert again == merged


def test_render_indent_trailing_newline_and_unicode() -> None:
    config = {"mcpServers": {"feedhelm": {"command": "/Usuários/ação/bin", "args": ["serve"]}}}
    text = render_desktop_config(config)
    assert text.endswith("}\n") and not text.endswith("\n\n")
    assert '\n  "mcpServers"' in text
    assert "Usuários/ação" in text
    assert json.loads(text) == config


def test_render_then_parse_round_trip() -> None:
    merged, _ = merge_server_entry({"p": 1}, "feedhelm", ENTRY)
    parsed, problem = parse_desktop_config(render_desktop_config(merged).encode("utf-8"))
    assert problem is None and parsed == merged

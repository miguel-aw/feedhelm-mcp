"""Own-account recognition and counterpart selection."""

from feedhelm_mcp.engage.identity import Sender, counterpart, is_own

OWN = frozenset({"178"})


def test_is_own_by_id_and_username() -> None:
    assert is_own(Sender("178", None), OWN, "Shop") is True
    assert is_own(Sender(None, "shop"), OWN, "Shop") is True
    assert is_own(Sender("999", "someone"), OWN, "Shop") is False
    assert is_own(Sender(None, None), OWN, "Shop") is None


def test_is_own_id_match_wins_over_username_mismatch() -> None:
    assert is_own(Sender("178", "other"), OWN, "Shop") is True


def test_counterpart_single_other() -> None:
    senders = [Sender("178", None), Sender("555", "fan"), Sender("555", "fan")]
    assert counterpart(senders, OWN, "Shop") == "555"


def test_counterpart_none_on_ambiguity() -> None:
    assert counterpart([Sender("178", None), Sender(None, None)], OWN, "Shop") is None
    assert counterpart([Sender("555", "a"), Sender("666", "b")], OWN, "Shop") is None
    assert counterpart([Sender("178", None), Sender(None, "fan")], OWN, "Shop") is None
    assert counterpart([Sender("178", None)], OWN, "Shop") is None
    assert counterpart([], OWN, "Shop") is None

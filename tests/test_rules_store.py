import os

from backend.rules import Rule
from backend.rules_store import RuleStore


def _rule():
    return Rule.from_json(
        {
            "id": "r_0001",
            "type": "trigger",
            "symbol": "NVDA",
            "condition": {
                "against": "avg_price_window",
                "window_minutes": 5,
                "min_increase_pct": 1,
            },
            "action": {"side": "buy", "notional_usd": 100},
        }
    )


def test_atomic_save_retries_windows_permission_error(tmp_path, monkeypatch):
    store = RuleStore(tmp_path / "rules.json")
    real_replace = os.replace
    attempts = []

    def flaky_replace(source, destination):
        attempts.append(1)
        if len(attempts) < 3:
            raise PermissionError("file is open")
        real_replace(source, destination)

    monkeypatch.setattr("backend.rules_store.os.replace", flaky_replace)

    store.save([_rule().to_json()])

    assert len(attempts) == 3
    assert store.load()[0]["id"] == "r_0001"


def test_invalid_raw_leaves_old_rules_in_place(tmp_path):
    store = RuleStore(tmp_path / "rules.json")
    store.save([_rule().to_json()])

    try:
        store.save_raw('{"rules": [{"symbol": "NVDA", "wat": 1}]}')
    except ValueError:
        pass
    else:
        raise AssertionError("invalid raw rules were accepted")

    assert store.load()[0]["id"] == "r_0001"

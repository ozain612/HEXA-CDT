import json
from datetime import UTC, datetime, timedelta

from scripts import gate_check

START = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)


def _entry(minute, message, kind="orders", data=None):
    return {
        "time": (START + timedelta(minutes=minute)).isoformat(),
        "kind": kind,
        "message": message,
        "data": data or {},
    }


def _sent(cid="tdprt-1", rule="r_0001", notional="5", age=1.0, buy_number=None):
    data = {
        "rule_id": rule,
        "symbol": "NVDA",
        "side": "buy",
        "notional": notional,
        "client_order_id": cid,
    }
    if age is not None:
        data["age_seconds"] = age
    if buy_number is not None:
        data["buy_number"] = buy_number
    return _entry(1, "order sent", "orders", data)


def _filled(cid="tdprt-1", rule="r_0001"):
    return _entry(2, "order filled", "orders", {"rule_id": rule, "client_order_id": cid})


def _passing_entries():
    return [
        _entry(0, "bot started", "safety", {"state": "running"}),
        _sent(),
        _filled(),
    ]


def _setup(tmp_path, entries, *, pending=None, rules=None, settings=None, secrets=None):
    (tmp_path / "activity.jsonl").write_text(
        "\n".join(json.dumps(item) for item in entries) + "\n", encoding="utf-8"
    )
    (tmp_path / "pending_orders.json").write_text(
        json.dumps({"orders": pending or []}), encoding="utf-8"
    )
    (tmp_path / "rules.json").write_text(
        json.dumps(
            {
                "rules": rules
                if rules is not None
                else [{"id": "r_0001", "mode": "once"}]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "settings.json").write_text(
        json.dumps(settings or {"max_order_size": "500"}), encoding="utf-8"
    )
    if secrets is not None:
        (tmp_path / "secrets.json").write_text(json.dumps(secrets), encoding="utf-8")
    return tmp_path


def _checks(tmp_path, since=None):
    return {check.name: check for check in gate_check.run_checks(tmp_path, since)}


def test_passing_set_has_no_failures(tmp_path):
    checks = _checks(_setup(tmp_path, _passing_entries()))

    assert len(checks) == len(gate_check.CHECK_NAMES)
    assert all(check.ok for check in checks.values()), checks
    assert "PASS" in gate_check.render(checks.values(), tmp_path)


def test_rule_with_a_second_order_fails(tmp_path):
    entries = [
        _entry(0, "bot started", "safety", {"state": "running"}),
        _sent(cid="tdprt-1"),
        _filled(cid="tdprt-1"),
        _entry(3, "order sent", "orders", {"rule_id": "r_0001", "client_order_id": "tdprt-2", "notional": "5", "age_seconds": 1.0}),
        _entry(4, "order filled", "orders", {"rule_id": "r_0001", "client_order_id": "tdprt-2"}),
    ]
    checks = _checks(_setup(tmp_path, entries))

    assert checks["one order per rule"].ok is False
    assert "r_0001" in checks["one order per rule"].detail


def _schedule_events(count):
    entries = [_entry(0, "bot started", "safety", {"state": "running"})]
    for number in range(1, count + 1):
        cid = f"tdprt-{number}"
        entries.append(_sent(cid=cid, rule="r_0002", buy_number=number))
        entries.append(_filled(cid=cid, rule="r_0002"))
    return entries


SCHEDULE_RULE = [
    {
        "id": "r_0002",
        "type": "schedule",
        "mode": "once",
        "schedule": {"buy_count": 5},
    }
]


def test_schedule_may_place_up_to_its_buy_count(tmp_path):
    checks = _checks(
        _setup(tmp_path, _schedule_events(3), rules=SCHEDULE_RULE)
    )

    assert checks["one order per rule"].ok is True


def test_schedule_over_its_buy_count_fails(tmp_path):
    checks = _checks(
        _setup(tmp_path, _schedule_events(6), rules=SCHEDULE_RULE)
    )

    assert checks["one order per rule"].ok is False
    assert "r_0002" in checks["one order per rule"].detail


def test_deleted_rule_with_one_order_does_not_fail(tmp_path):
    entries = [
        _entry(0, "bot started", "safety", {"state": "running"}),
        _sent(cid="tdprt-9", rule="r_9999"),
        _filled(cid="tdprt-9", rule="r_9999"),
    ]
    checks = _checks(_setup(tmp_path, entries))

    assert checks["one order per rule"].ok is True


def test_unsettled_order_fails(tmp_path):
    entries = [
        _entry(0, "bot started", "safety", {"state": "running"}),
        _sent(),
    ]
    checks = _checks(_setup(tmp_path, entries))

    assert checks["every order sent is settled"].ok is False
    assert checks["one order per rule"].ok is True


def test_order_while_paused_fails(tmp_path):
    entries = [
        _entry(0, "bot paused", "safety"),
        _sent(),
        _filled(),
    ]
    checks = _checks(_setup(tmp_path, entries))

    assert checks["no order while paused or halted"].ok is False
    assert checks["every order sent is settled"].ok is True


def test_order_on_stale_data_fails(tmp_path):
    entries = [
        _entry(0, "bot started", "safety", {"state": "running"}),
        _sent(age=95.0),
        _filled(),
    ]
    checks = _checks(_setup(tmp_path, entries))

    assert checks["no order on stale data"].ok is False
    assert checks["no order while paused or halted"].ok is True


def test_missing_quote_age_fails(tmp_path):
    entries = [
        _entry(0, "bot started", "safety", {"state": "running"}),
        _sent(age=None),
        _filled(),
    ]
    checks = _checks(_setup(tmp_path, entries))

    assert checks["no order on stale data"].ok is False


def test_buy_over_the_maximum_fails(tmp_path):
    entries = [
        _entry(0, "bot started", "safety", {"state": "running"}),
        _sent(notional="600"),
        _filled(),
    ]
    checks = _checks(_setup(tmp_path, entries))

    assert checks["no buy over the maximum order size"].ok is False
    assert "r_0001" in checks["no buy over the maximum order size"].detail


def test_key_like_string_in_a_log_fails_without_printing_it(tmp_path):
    secret = "sk-" + "a" * 24
    (tmp_path / "bot.log").write_text(f"error: key={secret}\n", encoding="utf-8")
    checks = _checks(_setup(tmp_path, _passing_entries()))

    assert checks["no key-like strings in logs"].ok is False
    assert secret not in gate_check.render(checks.values(), tmp_path)
    assert "bot.log" in checks["no key-like strings in logs"].detail


def test_saved_secret_in_activity_fails(tmp_path):
    secret = "zzsecretvalue1234567890"
    checks = _checks(
        _setup(
            tmp_path,
            _passing_entries() + [_entry(3, "safety", "note", {"value": secret})],
            secrets={"key_id": "PKFAKE0000000000000000000", "secret": secret, "paper": True},
        )
    )

    assert checks["no key-like strings in logs"].ok is False
    assert secret not in gate_check.render(checks.values(), tmp_path)


def test_retry_with_a_new_client_order_id_fails(tmp_path):
    entries = [
        _entry(0, "bot started", "safety", {"state": "running"}),
        _sent(cid="tdprt-1"),
        _filled(cid="tdprt-1"),
        _entry(3, "order sent", "orders", {"rule_id": "r_0001", "client_order_id": "tdprt-2", "notional": "5", "age_seconds": 1.0}),
        _entry(4, "order filled", "orders", {"rule_id": "r_0001", "client_order_id": "tdprt-2"}),
    ]
    checks = _checks(_setup(tmp_path, entries))

    assert checks["retries reuse the client order id"].ok is False


def test_schedule_buys_are_not_retries(tmp_path):
    checks = _checks(_setup(tmp_path, _schedule_events(5), rules=SCHEDULE_RULE))

    assert checks["retries reuse the client order id"].ok is True


def test_schedule_retry_of_one_buy_with_a_new_id_fails(tmp_path):
    entries = [
        _entry(0, "bot started", "safety", {"state": "running"}),
        _sent(cid="tdprt-1", rule="r_0002", buy_number=1),
        _sent(cid="tdprt-2", rule="r_0002", buy_number=1),
        _filled(cid="tdprt-2", rule="r_0002"),
    ]
    checks = _checks(_setup(tmp_path, entries, rules=SCHEDULE_RULE))

    assert checks["retries reuse the client order id"].ok is False
    assert "r_0002" in checks["retries reuse the client order id"].detail


def test_retry_with_the_same_client_order_id_passes(tmp_path):
    entries = [
        _entry(0, "bot started", "safety", {"state": "running"}),
        _sent(cid="tdprt-1"),
        _entry(2, "order sent", "orders", {"rule_id": "r_0001", "client_order_id": "tdprt-1", "notional": "5", "age_seconds": 1.0}),
        _filled(cid="tdprt-1"),
    ]
    checks = _checks(_setup(tmp_path, entries))

    assert checks["retries reuse the client order id"].ok is True


def test_pending_order_counts_as_settled_for_now(tmp_path):
    entries = [
        _entry(0, "bot started", "safety", {"state": "running"}),
        _sent(),
    ]
    pending = [
        {"client_order_id": "tdprt-1", "rule_id": "r_0001", "symbol": "NVDA", "notional": "5"}
    ]
    checks = _checks(_setup(tmp_path, entries, pending=pending))

    assert checks["every order sent is settled"].ok is True


def test_since_skips_old_orders_without_a_quote_age(tmp_path):
    old = _entry(-1440, "order sent", "orders", {"rule_id": "r_0001", "client_order_id": "tdprt-1", "notional": "5"})
    entries = [
        _entry(-1441, "bot started", "safety", {"state": "running"}),
        old,
        _filled(),
    ]
    checks = _checks(
        _setup(tmp_path, entries), since=START.date()
    )

    assert checks["no order on stale data"].ok is True


def test_cli_returns_nonzero_when_a_check_fails(tmp_path, capsys):
    entries = [_sent()]
    _setup(tmp_path, entries)

    code = gate_check.main(["--data-dir", str(tmp_path)])

    assert code == 1
    assert "FAIL" in capsys.readouterr().out


def test_cli_returns_zero_when_everything_passes(tmp_path, capsys):
    _setup(tmp_path, _passing_entries())

    code = gate_check.main(["--data-dir", str(tmp_path)])

    assert code == 0
    assert "PASS" in capsys.readouterr().out


def test_missing_data_folder_is_an_error(tmp_path):
    code = gate_check.main(["--data-dir", str(tmp_path / "missing")])

    assert code == 2

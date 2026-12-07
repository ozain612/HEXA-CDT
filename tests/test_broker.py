from decimal import Decimal
from types import SimpleNamespace

import pytest

from bot.broker import AlpacaBroker, convert_order
from bot.execution import BrokerUnavailable, OrderRequest


def _sdk(status, *, filled_qty=None, price=None, reason=None):
    return SimpleNamespace(
        id="b-1",
        client_order_id="tdprt-" + "a" * 32,
        status=SimpleNamespace(value=status),
        filled_qty=filled_qty,
        filled_avg_price=price,
        reject_reason=reason,
    )


def test_filled_order_is_converted():
    order = convert_order(_sdk("filled", filled_qty="1.5", price="150.25"))

    assert order.state == "filled"
    assert order.filled_qty == Decimal("1.5")
    assert order.filled_avg_price == Decimal("150.25")


def test_new_order_stays_pending_without_fill_fields():
    order = convert_order(_sdk("new"))

    assert order.state == "new"
    assert order.filled_qty == Decimal("0")
    assert order.filled_avg_price is None


def test_rejected_order_carries_the_reason():
    order = convert_order(_sdk("rejected", reason="no buying power"))

    assert order.state == "rejected"
    assert order.reason == "no buying power"


class NotFound(Exception):
    status_code = 404


class Down(Exception):
    status_code = 500


class Client:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    def get_order_by_client_id(self, client_order_id):
        if self.error is not None:
            raise self.error
        return self.result

    def submit_order(self, request):
        raise Down("network down")


def test_missing_order_is_none_not_an_error():
    assert AlpacaBroker(Client(error=NotFound())).get_order("tdprt-x") is None


def test_failed_lookup_is_unavailable_not_missing():
    with pytest.raises(BrokerUnavailable):
        AlpacaBroker(Client(error=Down())).get_order("tdprt-x")


def test_failed_submit_is_unavailable_with_the_same_client_id():
    request = OrderRequest(
        client_order_id="tdprt-" + "b" * 32,
        rule_id="r_0001",
        symbol="NVDA",
        notional=Decimal("100"),
    )

    with pytest.raises(BrokerUnavailable):
        AlpacaBroker(Client()).submit_buy(request)

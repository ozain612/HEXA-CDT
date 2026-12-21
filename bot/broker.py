"""Alpaca paper broker adapter for the executor. Paper only in milestone 4."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from bot.execution import BrokerOrder, BrokerUnavailable, OrderRequest

_STATES = {
    "filled": "filled",
    "canceled": "canceled",
    "expired": "canceled",
    "rejected": "rejected",
}


def convert_order(order: Any) -> BrokerOrder:
    status = str(getattr(order.status, "value", order.status))
    state = _STATES.get(status, "new")
    filled_qty = getattr(order, "filled_qty", None)
    filled_avg_price = getattr(order, "filled_avg_price", None)
    reason = None
    if state in {"rejected", "canceled"}:
        reason = str(getattr(order, "reject_reason", None) or status)
    return BrokerOrder(
        client_order_id=str(order.client_order_id),
        order_id=str(order.id),
        state=state,  # type: ignore[arg-type]
        filled_qty=Decimal(str(filled_qty)) if filled_qty is not None else Decimal("0"),
        filled_avg_price=(
            Decimal(str(filled_avg_price)) if filled_avg_price is not None else None
        ),
        reason=reason,
    )


def _is_not_found(error: Exception) -> bool:
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    return status == 404


class AlpacaBroker:
    def __init__(self, client: Any):
        self.client = client

    @classmethod
    def paper(cls, key_id: str, secret: str) -> AlpacaBroker:
        # shortcut: paper only in milestone 4, wire the live opt-in with milestone 11.
        from alpaca.trading.client import TradingClient

        return cls(TradingClient(key_id, secret, paper=True))

    def submit_buy(self, request: OrderRequest) -> BrokerOrder:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest

        amount = (
            {"qty": float(request.quantity)}
            if request.quantity is not None
            else {"notional": float(request.notional)}
        )
        try:
            order = self.client.submit_order(
                MarketOrderRequest(
                    symbol=request.symbol,
                    side=OrderSide.BUY,
                    time_in_force=TimeInForce.DAY,
                    client_order_id=request.client_order_id,
                    **amount,
                )
            )
        except Exception as error:  # noqa: BLE001 - retried with the same client ID
            raise BrokerUnavailable(type(error).__name__) from error
        return convert_order(order)

    def get_order(self, client_order_id: str) -> BrokerOrder | None:
        try:
            order = self.client.get_order_by_client_id(client_order_id)
        except Exception as error:  # noqa: BLE001 - 404 means the order was never sent
            if _is_not_found(error):
                return None
            raise BrokerUnavailable(type(error).__name__) from error
        return convert_order(order)

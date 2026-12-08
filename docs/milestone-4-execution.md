# Milestone 4 execution API

**Status:** implemented in `bot/execution.py` (`f53f582`, hardened in `92a31a1` and `8c05e47`) and verified with a real paper NVDA fill on 2026-12-07. The live stream, Activity UI filters, and the asset box landed in milestones 4-5; scan rules and sell rules remain out of scope until later milestones.

This note fixes the order-placement boundary that was used while milestone 4 code was written.
It covers one-shot buys and crash safety.

## Boundary

The executor lives in the bot process (`bot/execution.py`). It reads and writes
the same files the backend owns through `RuleStore`, `ActivityLog` and a new
pending-order file. Nothing in this module calls the AI or the research code.

## Types

```text
OrderRequest     client_order_id, rule_id, symbol, notional
BrokerOrder      client_order_id, order_id, state, filled_qty,
                 filled_avg_price, reason
Broker           submit_buy(OrderRequest) -> BrokerOrder
                 get_order(client_order_id) -> BrokerOrder | None
PendingOrders    add(OrderRequest, created_at)
                 all() -> list[OrderRequest]
                 remove(client_order_id)
ExecutionResult  status: executed | pending | failed | skipped
                 client_order_id, reason
Executor         reconcile() -> list[ExecutionResult]
                 execute(rule) -> ExecutionResult
```

`OrderRequest.notional` is a `Decimal`. `BrokerOrder.state` is one of `new`,
`filled`, `rejected`, `canceled`.

## Client order ID

`new_client_order_id()` returns `tdprt-` plus 32 lowercase hex characters from
`uuid4`. It is generated once, stored before the broker call, and reused on
every retry and after a restart. A second ID is never generated for the same
pending order.

## Write-ahead order of operations

1. Pick an active `once` rule.
2. If the rule already has a pending order, reconcile that order; never submit
   a second one.
3. Else create `OrderRequest`, append it to `PendingOrders` and flush the file.
4. Call `Broker.submit_buy`.
5. Save the final rule status (`executed` or `failed`), then remove the pending
   record. Activity gets the order entry with both the client and broker IDs.
6. If the process stops between 3 and 5, the next `reconcile()` finds the
   pending record and asks the broker by client order ID. A missing broker
   order stays pending (`reconcile` never re-sends, since `8c05e47`); the next
   `execute()` resubmits it with the same ID once the bot is running. A filled
   order marks the rule executed. A rejected order marks it failed. Neither
   path buys twice.

`PendingOrderStore` is one JSON object in the app data folder, written with the
existing atomic JSON helpers and with at most one pending order per rule.

## Activity entries

`orders` kind, with the client order ID and the broker order ID when known:

- `order sent`: rule, symbol, buy, notional, client order ID, and the quote
  `age_seconds` the decision used (`null` when it was unknown; the paper-gate
  checker treats that as stale).
- `order filled`: broker order ID, filled quantity and average price.
- `order rejected`: broker reason.
- `orders reconciled`: counts after a restart.

No key, secret or local API token is written.

## Tests to implement

- Two IDs are unique and match the prefix.
- The pending record exists on disk when `submit_buy` is called.
- A transient submit failure retries with the same ID.
- A restart reconcile marks the rule executed without a second submit.
- A restart reconcile does not resubmit an order the broker never got; a
  running `execute()` does, with the same ID (`scripts/crash_test.py` also
  hard-kills the bot at ten points).
- A filled order sets `status=executed`, `executed_at`, `order_id`, and logs the
  client and broker IDs in Activity.
- A rejected order sets `status=failed`, leaves `executed_at` empty and logs the
  reason.

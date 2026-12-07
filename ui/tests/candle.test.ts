import assert from "node:assert/strict";
import test from "node:test";
import { nextCandle } from "../src/candle.ts";

const base = Date.UTC(2026, 11, 7, 15, 30, 0);
const minute = Math.floor(base / 60000) * 60;

test("first trade opens a new candle", () => {
  assert.deepEqual(nextCandle(null, 100, base + 1000), {
    time: minute,
    open: 100,
    high: 100,
    low: 100,
    close: 100,
  });
});

test("fixed trades in one minute update the same candle", () => {
  let candle = nextCandle(null, 100, base + 1000);
  candle = nextCandle(candle, 103, base + 20000);
  candle = nextCandle(candle, 98, base + 50000);
  candle = nextCandle(candle, 101, base + 59000);
  assert.deepEqual(candle, {
    time: minute,
    open: 100,
    high: 103,
    low: 98,
    close: 101,
  });
});

test("a trade at the next minute boundary starts a new candle", () => {
  const candle = nextCandle(null, 100, base + 59000);
  const next = nextCandle(candle, 104, base + 60000);
  assert.deepEqual(next, {
    time: minute + 60,
    open: 104,
    high: 104,
    low: 104,
    close: 104,
  });
});

test("an unchanged price keeps the high and low", () => {
  const candle = nextCandle(nextCandle(null, 100, base + 1000), 100, base + 30000);
  assert.equal(candle.high, 100);
  assert.equal(candle.low, 100);
  assert.equal(candle.open, 100);
  assert.equal(candle.close, 100);
});

test("a replay of fixed trades keeps only each minute's open, high, low, close", () => {
  const trades = [
    [base + 1000, 100],
    [base + 30000, 105],
    [base + 45000, 95],
    [base + 60000, 97],
    [base + 90000, 99],
  ] as const;
  const byMinute = new Map<number, ReturnType<typeof nextCandle>>();
  for (const [at, price] of trades) {
    const key = Math.floor(at / 60000) * 60;
    byMinute.set(key, nextCandle(byMinute.get(key) ?? null, price, at));
  }
  assert.deepEqual([...byMinute.values()], [
    { time: minute, open: 100, high: 105, low: 95, close: 95 },
    { time: minute + 60, open: 97, high: 99, low: 97, close: 99 },
  ]);
});

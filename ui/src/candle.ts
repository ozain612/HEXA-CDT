import type { UTCTimestamp } from "lightweight-charts";

export type Candle = {
  time: UTCTimestamp;
  open: number;
  high: number;
  low: number;
  close: number;
};

export function nextCandle(
  current: Candle | null,
  price: number,
  tradeTimeMs: number,
): Candle {
  const time = (Math.floor(tradeTimeMs / 60000) * 60) as UTCTimestamp;
  if (!current || current.time !== time) {
    return { time, open: price, high: price, low: price, close: price };
  }
  return {
    ...current,
    high: Math.max(current.high, price),
    low: Math.min(current.low, price),
    close: price,
  };
}

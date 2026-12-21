import assert from "node:assert/strict";
import test from "node:test";
import {
  MENU_BADGE_PATHS,
  countToday,
  getStaleAssets,
  publishStaleAssets,
  subscribeStaleAssets,
} from "../src/menuBadges.ts";

test("menu badges never request asset rows or Alpaca", () => {
  for (const path of MENU_BADGE_PATHS) {
    assert.equal(path.includes("/api/assets"), false);
    assert.equal(path.toLowerCase().includes("alpaca"), false);
  }
});

test("countToday counts only today's items", () => {
  const now = new Date();
  const old = new Date(now.getTime() - 2 * 24 * 60 * 60 * 1000);
  const items = [{ time: now.toISOString() }, { time: old.toISOString() }, { time: "bad" }];

  assert.equal(countToday(items), 1);
});

test("stale asset count reaches subscribers", () => {
  let seen = -1;
  const stop = subscribeStaleAssets((count) => {
    seen = count;
  });

  publishStaleAssets(4);
  stop();

  assert.equal(getStaleAssets(), 4);
  assert.equal(seen, 4);
});

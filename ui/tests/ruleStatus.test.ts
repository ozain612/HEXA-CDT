import assert from "node:assert/strict";
import test from "node:test";
import { scheduleStatus } from "../src/ruleStatus.ts";

const schedule = { buy_count: 5, buys_done: 2, skipped: 0 };

test("running schedule shows buys done", () => {
  assert.equal(
    scheduleStatus({ type: "schedule", status: "active", schedule }),
    "Running (2 of 5)",
  );
});

test("finished schedule shows done and skipped", () => {
  assert.equal(
    scheduleStatus({
      type: "schedule",
      status: "executed",
      schedule: { buy_count: 5, buys_done: 5, skipped: 0 },
    }),
    "Finished (5 of 5 done, 0 skipped)",
  );
  assert.equal(
    scheduleStatus({
      type: "schedule",
      status: "executed",
      schedule: { buy_count: 5, buys_done: 3, skipped: 2 },
    }),
    "Finished (3 of 5 done, 2 skipped)",
  );
});

test("non-schedule rules show no schedule status", () => {
  assert.equal(scheduleStatus({ status: "active", schedule }), null);
});

// node --test: app/js/scrubber.js (scrubber <-> as_of mapping)
import assert from "node:assert/strict";
import { test } from "node:test";
import * as s from "../../app/js/scrubber.js";

const START = "2026-06-01T00:00:00Z";
const END = "2026-11-05T00:00:00Z";
const H = 3_600_000;

test("time <-> track position round-trips and clamps", () => {
  const sc = s.timeScale(START, END);
  assert.equal(sc.toFrac(START), 0);
  assert.equal(sc.toFrac(END), 1);
  assert.equal(sc.toFrac("2020-01-01T00:00:00Z"), 0);
  assert.equal(sc.toFrac("2030-01-01T00:00:00Z"), 1);
  const t = "2026-08-17T12:00:00Z";
  assert.equal(sc.fromFrac(sc.toFrac(t)).toISOString(), new Date(t).toISOString());
  assert.equal(sc.fromFrac(2).toISOString(), new Date(END).toISOString());
  assert.throws(() => s.timeScale(END, START));
});

test("the replay clock stops on steps", () => {
  const t = s.floorToStep("2026-06-01T05:59:00Z", START, H);
  assert.equal(t.toISOString(), "2026-06-01T05:00:00.000Z");
  assert.equal(s.floorToStep("2026-05-01T00:00:00Z", START, H).toISOString(), new Date(START).toISOString());
});

test("the clock step comes from the run summary's step_seconds", () => {
  assert.equal(s.stepMsOf({ step_seconds: 900 }), 900_000);
  assert.equal(s.stepMsOf({ step_seconds: 86400 }), 86_400_000);
  assert.equal(s.stepMsOf({}), H);
  assert.equal(s.stepMsOf({ step_seconds: 0 }), H);
  assert.equal(s.stepMsOf(null), H);
});

const DRIVERS = [
  { driver: { contract_id: "A" }, markers: [
    { at: "2026-07-02T10:00:00Z", kind: "market_move", event_id: "e1" },
    { at: "2026-11-04T06:00:00Z", kind: "resolution", event_id: "e2" },
  ] },
  { driver: { contract_id: "B" }, markers: [{ at: "2026-07-02T10:00:00Z", kind: "market_move", event_id: "e3" }] },
];

test("ticks are sorted, de-duplicated, and snap within a tolerance", () => {
  const ticks = s.ticksFrom(DRIVERS);
  assert.deepEqual(ticks.map((k) => k.kind), ["market_move", "resolution"]);
  assert.equal(s.snap("2026-07-02T11:00:00Z", ticks, 2 * H).toISOString(), "2026-07-02T10:00:00.000Z");
  assert.equal(s.snap("2026-07-02T15:00:00Z", ticks, 2 * H).toISOString(), "2026-07-02T15:00:00.000Z");
  assert.equal(s.prevTick("2026-07-02T10:00:00Z", ticks), null);
  assert.equal(s.nextTick("2026-07-02T10:00:00Z", ticks).kind, "resolution");
  assert.equal(s.prevTick("2026-12-01T00:00:00Z", ticks).kind, "resolution");
});

test("axis labels: months for a season, days for a short run", () => {
  const months = s.axisLabels(START, END);
  assert.equal(months.unit, "month");
  assert.equal(months.at.length, 6); // Jun..Nov
  const days = s.axisLabels("2026-11-01T06:00:00Z", "2026-11-04T21:00:00Z");
  assert.equal(days.unit, "day");
  assert.deepEqual(days.at.map((d) => d.toISOString().slice(0, 10)), ["2026-11-02", "2026-11-03", "2026-11-04"]);
});

test("axis labels: hours on round clock times for a run shorter than 3 days", () => {
  const hours = s.axisLabels("2026-11-03T06:00:00Z", "2026-11-04T21:00:00Z"); // 39 h
  assert.equal(hours.unit, "hour");
  assert.deepEqual(hours.at.map((d) => s.labelText(d, hours.unit)),
    ["06:00", "12:00", "18:00", "Nov 4", "06:00", "12:00", "18:00"]);
  const short = s.axisLabels("2026-11-03T06:30:00Z", "2026-11-03T10:00:00Z"); // 3.5 h: every hour
  assert.deepEqual(short.at.map((d) => s.labelText(d, "hour")), ["07:00", "08:00", "09:00", "10:00"]);
  assert.ok(s.axisLabels("2026-11-01T00:00:00Z", "2026-11-03T23:00:00Z").at.length <= 8); // 71 h
  assert.equal(s.labelText("2026-11-04T00:00:00Z", "day"), "Nov 4");
  assert.equal(s.labelText("2026-06-01T00:00:00Z", "month"), "Jun");
});

test("playback visits every step and ends exactly at the end", () => {
  const times = s.playbackTimes("2026-11-03T06:00:00Z", "2026-11-03T08:30:00Z", H);
  assert.deepEqual(times.map((d) => d.toISOString().slice(11, 16)), ["06:00", "07:00", "08:00", "08:30"]);
  assert.equal(s.isFuture("2026-11-03T09:00:00Z", "2026-11-03T08:30:00Z"), true);
  assert.equal(s.isFuture("2026-11-03T08:30:00Z", "2026-11-03T08:30:00Z"), false);
});

test("confounded windows become ticks too (they have no event id)", () => {
  const ticks = s.ticksFrom([{ driver: { contract_id: "A" }, markers: [
    { at: "2026-07-02T10:00:00Z", kind: "market_move", event_id: "e1" },
    { at: "2026-07-03T15:00:00Z", kind: "confounded", factor_id: "MKT", z: -6.3 },
  ] }]);
  assert.deepEqual(ticks.map((k) => [k.kind, k.eventId]), [["market_move", "e1"], ["confounded", undefined]]);
});

test("one 'result published' label per publish time, kept inside the track at the ends", () => {
  const sc = s.timeScale("2026-11-03T06:00:00Z", "2026-11-04T21:00:00Z");
  const ticks = [
    { at: "2026-11-03T16:00:00Z", kind: "market_move", contract: "HOUSE_D" },
    { at: "2026-11-04T06:00:00Z", kind: "resolution", contract: "HOUSE_D" },
    { at: "2026-11-04T06:00:00Z", kind: "resolution", contract: "SENATE_D" },
    { at: "2026-11-04T20:00:00Z", kind: "resolution", contract: "GOV_XX" },
  ];
  const labels = s.resolutionLabels(ticks, sc);
  assert.deepEqual(labels.map((l) => [l.at, l.contracts, l.edge]), [
    ["2026-11-04T06:00:00Z", ["HOUSE_D", "SENATE_D"], null],
    ["2026-11-04T20:00:00Z", ["GOV_XX"], "right"],
  ]);
});

test("no look-ahead: before a result is published, only its scheduled time shows", () => {
  const sc = s.timeScale("2026-11-03T06:00:00Z", "2026-11-04T21:00:00Z");
  const ticks = [
    { at: "2026-11-04T06:00:00Z", kind: "resolution", contract: "HOUSE_D" },
    { at: "2026-11-04T06:00:00Z", kind: "resolution", contract: "SENATE_D" },
  ];
  const scheduled = [
    { contract: "GOV_XX", at: "2026-11-05T00:00:00Z" },
    { contract: "HOUSE_D", at: "2026-11-04T00:00:00Z" },
    { contract: "SENATE_D", at: "2026-11-04T00:00:00Z" },
  ];
  const before = s.resultMarks(ticks, scheduled, "2026-11-03T12:00:00Z", sc);
  assert.deepEqual(before.published, []);
  assert.deepEqual(before.scheduled.map((x) => [x.at, x.contracts]), [
    ["2026-11-04T00:00:00Z", ["HOUSE_D", "SENATE_D"]], // GOV_XX's is after the run's window
  ]);
  assert.equal(s.resultMarks(ticks, scheduled, "2026-11-03T12:00:00Z").scheduled.length, 2); // no scale: all
  const after = s.resultMarks(ticks, scheduled, "2026-11-04T06:00:00Z", sc);
  assert.deepEqual(after.published.map((x) => [x.at, x.contracts]), [["2026-11-04T06:00:00Z", ["HOUSE_D", "SENATE_D"]]]);
  assert.deepEqual(after.scheduled, []);
  // labels never overlap: a scheduled time close to a published label keeps only its tick
  const close = s.resultMarks(ticks, [{ contract: "GOV_XX", at: "2026-11-04T03:00:00Z" }], "2026-11-04T09:00:00Z", sc);
  assert.equal(close.scheduled[0].label, false);
  assert.equal(before.scheduled[0].label, true);
});

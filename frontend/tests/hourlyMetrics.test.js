import test from "node:test";
import assert from "node:assert/strict";
import {addStop, hourEfficiency} from "../src/components/livedash/hourlyMetrics.js";

test("NPT crossing an hour is split and overlapping hourly entries accumulate", () => {
  const hours = {};
  addStop(hours, "10:54:00", 14);
  addStop(hours, "11:20:00", 7);
  addStop(hours, "", 50);
  assert.deepEqual(hours, {10:6,11:15});
});

const punch = {count_from_time:"08:30", working_seconds: 6 * 3600, break_seconds:3600};
const style = {mapped:true, smv:0.6, by_hour:{8:30, 9:40, 13:5, 14:10}};
test("partial hours and the lunch break use only available minutes", () => {
  assert.equal(hourEfficiency(punch,[style],8,30,30),60);
  assert.equal(hourEfficiency(punch,[style],13,5,5),null);
  assert.equal(hourEfficiency(punch,[style],14,10,10),20);
});
test("time is shared by pieces and each style earns its own SMV", () => {
  const other = {mapped:true, smv:1.2, by_hour:{9:20}};
  assert.equal(hourEfficiency(punch,[style,other],9,60,60),80);
  assert.equal(hourEfficiency(punch,[style],9,40,60),60);
});
test("missing punches, SMV or output do not report an efficiency", () => {
  assert.equal(hourEfficiency(null,[style],9,40,40),null);
  assert.equal(hourEfficiency(punch,[],9,40,40),null);
  assert.equal(hourEfficiency(punch,[style],9,0,0),null);
});

# Water & Energy logging per pump — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tie every water/electricity reading and reservoir transfer to an Irrigation Pump Profile, let the app do the meter arithmetic, and rebuild the Water & Energy tab on graph-paper charts.

**Architecture:** Pump Profile is the anchor (multipliers, serials, active). `meters.py` gains pump-keyed chaining, multipliers and a capacity flag, shared by the two meter doctypes and a new Water Transfer controller. Usage bucketing (day/week/month, spreading a reading over the days it covers) is a pure module `engine/usage.py`; `api/resources.fetch` feeds it from the DB. The view draws everything with `charts.graphPaper`, which gains grouped bars.

**Tech Stack:** Frappe v16 doctypes (JSON + controllers), Python unittest via `bench run-tests`, vanilla ES-module dashboard JS, node `--test` for JS.

**Spec:** `docs/superpowers/specs/2026-11-27-water-energy-logging-design.md`

## Global Constraints

- Tests run on `webstore.localhost`: `bench --site webstore.localhost migrate` after JSON changes, then `bench --site webstore.localhost run-tests --app upande_irrigation --module <module>`.
- JS tests: `node --test upande_irrigation/tests/js/` from the app root.
- Submitted/historical rows are never recomputed (validate is suppressed by insert_preserving; Water Transfer controller acts on docstatus 0 only).
- Missing periods are `null` (gaps), never 0.
- No dual y-axes.
- Commits: author ghost-mann, no co-author line (repo convention).

## Review Focus

1. A reading back-dated between two existing readings of the same pump — previous = the one before it (test in Task 2).
2. A transfer that ran past midnight (start 18.0, stop 6.0) → 12 h, not −12 (Task 3).
3. A pump's first reading has no predecessor — it books to its own day only, not spread from epoch (Task 4).
4. Legacy rows with no pump still appear in "All" totals as Unassigned and vanish when a pump is picked (Task 4).
5. Changing a pump's multiplier does not alter stored units of earlier readings (Task 2).

---

### Task 1: Pump Profile anchor fields

**Files:** Modify `upande_irrigation/upande_irrigation/doctype/irrigation_pump_profile/irrigation_pump_profile.{json,py}`; Test `upande_irrigation/tests/test_pump_profile.py`

**Produces:** fields `water_meter_multiplier` (Float, default 1, reqd), `electricity_meter_multiplier` (Float, default 1, reqd), `water_meter_serial`, `electricity_meter_serial` (Data), `is_active` (Check, default 1); rule: one active Section pump per section; `title_field` = `pump_name`.

- [ ] Tests: `test_multipliers_default_to_one`, `test_second_active_section_pump_is_rejected`, `test_an_inactive_duplicate_is_allowed`.
- [ ] Implement, migrate, run, commit.

### Task 2: Meter readings belong to a pump

**Files:** Modify `meters.py`, `water_meter_reading.json`, `electricity_meter_reading.json` (+ `pump`, `farm`, `multiplier`, `flag`; electricity `date` → Datetime; section/farm `fetch_from` pump, read_only); Test `tests/test_meter_readings.py`.

**Produces:** `apply_meter_rules(doc, kind)` where kind ∈ {"water","electricity"}; `latest_reading(doc)` keyed by pump when set else section; `capacity_flag(units, rate_per_hr, hours) -> str|None` returning `"Above pump capacity"` when units > rate × min(hours, 24 × days) and rate > 0.

- [ ] Tests: `test_units_use_the_pump_multiplier` (prev 100 new 130, multiplier 10 → 300, row.multiplier 10), `test_previous_is_scoped_to_the_pump`, `test_section_and_farm_come_from_the_pump`, `test_meter_reading_rejects_an_intake_pump`, `test_capacity_flag` (flow 25 m³/h, 30 h since previous → >750 flags), `test_changing_the_multiplier_keeps_old_units`; existing 8 tests still pass.
- [ ] Implement, migrate, run, commit.

### Task 3: Water Transfer controller + pump link

**Files:** Modify `water_transfer.{json,py}` (+ `pump` Link, `flag`); Create patch `patches/v1_0/link_transfer_pumps.py` + `patches.txt`; Test `tests/test_water_transfer.py`.

**Produces:** `hours_between(start: float, stop: float) -> float` (stop < start ⇒ +24); validate (docstatus 0): auto intake pump when farm has one; pump must be the farm's Reservoir intake; start readings default from the previous transfer of the pump; total_hours (Time, `H:MM:SS`), water_used, electricity_used by multipliers; capacity flag.

- [ ] Tests: `test_overnight_hours`, `test_volume_uses_the_intake_multiplier` (47576→47637 ×10 = 610), `test_intake_is_filled_in`, `test_start_defaults_from_last_stop`, `test_patch_links_without_recomputing`.
- [ ] Implement, migrate, run, commit.

### Task 4: Usage bucketing + resources API

**Files:** Create `engine/usage.py`; Rewrite `api/resources.py`; Test `tests/test_usage_engine.py`, keep `test_api_smoke.test_resources_fetch`.

**Produces:**
- `granularity(days:int) -> "day"|"week"|"month"` (≤62 day, ≤366 week, else month).
- `slots(start: date, end: date, gran) -> list[(key:str, label:str)]` (week keys = Monday ISO).
- `spread(readings: list[{date, units}], start, end) -> dict[iso_day, (units, spread_days)]` — each reading's units spread evenly over (prev_date, date]; first reading books to its own day.
- `bucket(daily: dict, slot_list, gran) -> (values: list[float|None], spread: list[bool])`.
- `fetch(days=30, farm=None, pump=None)` → `{meta:{start,end,granularity,labels,farm,pump}, pumps:[{name,label,role,section,source}], intake:{water,elec,hours,eff,spread}, sections:{key:{label,water,elec,eff,water_target,elec_target,spread_w,spread_e}}, balance:{inflow,draw}, totals:{...}, coverage:[...], flagged:[...], tables:{transfers,water,elec}}`; key = pump name, or `"Unassigned"`.
- [ ] Tests: spread across 3 days, first reading, gaps null, week/month buckets, efficiency null when kWh 0, river-direct excluded from draw, unassigned only when pump not given.
- [ ] Implement, run, commit.

### Task 5: graphPaper grouped bars

**Files:** Modify `public/js/dashboard/charts.js` (`graphPaper` accepts `groups: [{label,color,values,faded?,targets?}]` drawn side by side in each slot; `bars` unchanged); Test `tests/js/graph_paper.test.mjs`.

- [ ] Test: 2 groups × 3 slots with one null → 5 rects; ESM parse test still passes. Implement, run, commit.

### Task 6: Water & Energy view rebuild

**Files:** Rewrite `public/js/dashboard/view_resources.js`; CSS in existing dashboard css if needed.

Layout per spec §6: pump picker; figure row; Reservoir (3 stacked charts); Sections (water, electricity grouped bars with targets; efficiency lines); Balance; coverage, flagged, raw tables. Gap note under each chart.

- [ ] Build, `node --test`, browser check on :8002 as pkatule@, commit.

### Task 7: Log from Water flow

**Files:** `api/flow.py` (`log_meter(pump, water=None, electricity=None, date=None)`, `log_transfer(pump, start_time, stop_time, water_start=None, water_stop=None, elec_start=None, elec_stop=None, date=None)`, both `_require_control`, submit the docs); `view_flow.js` popup forms; Test `tests/test_flow_actions.py`.

- [ ] Tests: log_meter creates submitted water + electricity rows on the pump; log_transfer rejects a section pump. Implement, run, commit.

### Task 8: Retire Reservoir Pumping Record + test site

- Remove RPR link from `workspace_sidebar/upande_irrigation.json`; flow keeps its "only when no Water Transfer" fallback.
- webstore-test.localhost: Lokitela pump profiles (Main pump ×10 intake; 23 ha River direct; 56/65/70 ha Reservoir), Saboti intake ×1; run patch; browser check.
- [ ] Commit; full app test run.

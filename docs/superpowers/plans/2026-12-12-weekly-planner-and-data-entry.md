# Weekly Planner + Data Entry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Plan Lokitela irrigation weekly from the farm's own sheet (draft → approve, per section, several shifts at once) and feed the daily run sheet from it; add a "Data entry" dashboard job that lists and edits every manual irrigation record in place.

**Architecture:** A pure engine module (`engine/weekly.py`) computes a section's week (Sat–Fri weather → hours per shift) and lays cycles into N parallel lanes inside run windows. `api/weekplan.py` persists it as an *Irrigation Week Plan* (Draft/Approved) and answers "what runs today". `api/runsheet.generate` asks the week plan instead of the balance for hours; the balance only flags disagreement. Data entry is one config-driven server module (`api/entry.py`) and one view factory (`view_entry.js`).

**Tech Stack:** Frappe v16 (Python, doctype JSON), vanilla ES modules in `public/js/dashboard`, `FrappeTestCase` tests, `node --test` for JS.

**Spec:** `docs/superpowers/specs/2026-12-12-weekly-planner-and-data-entry-design.md`

## Global Constraints

- Work in `apps/upande_irrigation` on branch `main` locally; check `git status` is clean first and **never switch the checkout's branch** (other sessions test here). Do not push — the user decides.
- Commits authored `ghost-mann`, **no Claude co-author line** (repo convention).
- Test site: `webstore-test.localhost`. Run tests with `cd ~/frappe-v16-bench && bench --site webstore-test.localhost run-tests --app upande_irrigation --module <module>`; JS: `node --test apps/upande_irrigation/upande_irrigation/tests/js/`.
- Every `section` field is **Link → Warehouse**.
- Hours/week = deficit ÷ (mm/h × coverage/100). Deficit = max(0, Σ ET crop(Sat–Fri) × kc 0.65 × stage%/100 − Σ rain(Sat–Fri)).
- Default shifts open at once = **2**; default run window 06:00–18:00 (`Irrigation Settings.default_window_start/end`).
- Never show a modelled figure as if measured; a plan short of weather says so in `weather_note` and gives 0 h.
- Tests use the `NoCommit` mixin and must not call `create_custom_fields` (DDL commits past rollback).
- Frappe sandbox traps don't apply (this is app code), but `get_list` in v16 rejects SQL functions in `fields=` — use `frappe.qb` for aggregates.

## Review Focus

1. **Weather gaps** — a section whose Sat–Fri week has 5 readings: plan rows 0 h, `weather_note` "5 of 7 daily weather readings…", never silently "no irrigation needed". (Task 3 test `test_short_weather_gives_zero_with_note`.)
2. **Shared blocks across shifts / shift in two sections** — a shift whose rows point to blocks under two sections must take the section of its rows' `section` field, not guess; loader refuses inconsistent rows. (Task 1 test `test_section_backfill_from_prefix`, Task 6 test `test_import_refuses_mixed_sections`.)
3. **Regenerating a Draft the manager already edited** — edited rows (hours ≠ computed) survive a refresh; an Approved plan is never refreshed. (Task 3 tests.)
4. **Operator already acted today** — morning regeneration keeps Done/Partial/Running/Skipped rows and their lane time stays busy. (Task 5 test `test_regenerate_keeps_acted_rows`.)
5. **Overfull week** — more cycle-hours than lanes × window hours: the surplus is `Not placed` with a reason, never dropped. (Task 2 test `test_overflow_is_not_placed`.)

---

### Task 1: Schema — sections as links, season stages, week plan doctypes

**Files:**
- Modify: `upande_irrigation/upande_irrigation/doctype/irrigation_shift_block/irrigation_shift_block.json` (+ `section` Link Warehouse, in list view)
- Modify: `.../irrigation_run/irrigation_run.json` (`section` Data → Link Warehouse; + `week_plan` Link Irrigation Week Plan, read-only)
- Modify: `.../irrigation_scheduler_run_shift/irrigation_scheduler_run_shift.json` (`section` → Link Warehouse)
- Modify: `.../irrigation_pump_profile/irrigation_pump_profile.json` (+ `max_open_shifts` Int, default 2, label "Shifts open at once")
- Modify: `.../irrigation_settings/irrigation_settings.json` (+ `default_open_shifts` Int default 2; + `et_crop_coefficient` Float default 0.65, label "Crop coefficient (Kc)")
- Create: doctype `irrigation_season_stage` (standalone): `farm` Link Farm, `section` Link Warehouse (reqd), `stage` Select `Flowering → fruit expansion\nMaintenance\nStress` (reqd), `stage_pct` Float (reqd), `from_date` Date (reqd), `notes` Small Text. Autoname `format:SS-{section}-{from_date}`. Controller: default `stage_pct` from stage (100/75/50) when blank; `farm` from the section warehouse's farm; duplicate (section, from_date) refused by the name.
- Create: doctype `irrigation_week_plan` (parent, not submittable): `farm` Link Farm, `section` Link Warehouse, `week_start` Date (Monday), `measured_from`, `measured_to` Date, `status` Select `Draft\nApproved` default Draft, `approved_by` Link User, `approved_at` Datetime, `not_approved_used` Check, `stage` Data, `stage_pct` Float, `et_crop_mm`, `kc`, `rain_mm`, `deficit_mm` Float, `weather_days` Int, `weather_note` Small Text, `lanes` Int, `capacity_hours` Float, `planned_hours` Float, `rows` Table → Irrigation Week Plan Shift, `cycles` Table → Irrigation Week Plan Cycle. Autoname `format:WP-{section}-{week_start}`.
- Create: child `irrigation_week_plan_shift`: `shift` Data, `mm_hr`, `coverage_pct`, `computed_hours` Float (read-only), `hours`, `cycles` Int, `hours_per_cycle` Float, `edited` Check (read-only), `balance_flag` Small Text, `notes` Small Text.
- Create: child `irrigation_week_plan_cycle`: `shift` Data, `cycle_no` Int, `lane` Int, `planned_start`, `planned_end` Datetime, `planned_hours` Float, `status` Select `Planned\nNot placed`, `reason` Small Text.
- Create: `upande_irrigation/patches/v1_0/weekly_planner_schema.py` — backfill `Irrigation Shift Block.section` from prefix; clean `Irrigation Run.section` values that are not Warehouses to NULL (log count).
- Modify: `upande_irrigation/patches.txt` (post_model_sync, append `upande_irrigation.patches.v1_0.weekly_planner_schema`)
- Modify: `upande_irrigation/shifts.py` (+ `section_of`, `section_for_prefix`)
- Test: `upande_irrigation/tests/test_week_plan_schema.py`

**Interfaces:**
- Produces: `shifts.section_for_prefix(prefix: str) -> str | None` — `"70HA"` → `"70HA_SECTION - KL"` when that Warehouse exists, else the Warehouse named `f"{prefix}_SECTION - {company_abbr}"` for any company, else None. `shifts.section_of(shift: str) -> str | None` — the shift rows' `section`, else `section_for_prefix(prefix)`. `shifts.shifts_of_section(section: str, active_only=True) -> list[str]` in shift-number order.
- Doctype names above are used verbatim by later tasks.

- [ ] **Step 1: Write failing tests** in `test_week_plan_schema.py`: `test_section_fields_are_warehouse_links` (meta of the four doctypes: fieldtype "Link", options "Warehouse"); `test_season_stage_defaults_pct` (insert Maintenance with blank pct → 75); `test_week_plan_name_is_unique_per_section_week` (second insert raises `frappe.DuplicateEntryError`); `test_section_backfill_from_prefix` (insert shift row "_TWP - SHIFT 1" with blank section under a section warehouse "_TWP_SECTION - <abbr>", run patch `execute()`, row's section == that warehouse); `test_shifts_of_section_orders_by_number` ("… SHIFT 10" after "… SHIFT 2").
- [ ] **Step 2: Run** `bench --site webstore-test.localhost run-tests --app upande_irrigation --module upande_irrigation.tests.test_week_plan_schema` — expect FAIL (doctypes missing).
- [ ] **Step 3: Add the JSON/doctype files, controllers, `shifts.py` functions and the patch; `bench --site webstore-test.localhost migrate`.**
- [ ] **Step 4: Re-run the module** — PASS; also run `test_shifts`, `test_shift_block`, `test_runsheet_api` — still PASS.
- [ ] **Step 5: Commit** `feat(planner): sections as Warehouse links; season stages and week plan doctypes`

### Task 2: Pure engine — the week's hours and lane placement

**Files:**
- Modify: `upande_irrigation/engine/demand.py` — `demand()` honours `settings["stage_pct"]` (default 100): `clean = Σet_crop × kc × stage_pct/100`; existing tests unchanged.
- Create: `upande_irrigation/engine/weekly.py`
- Test: `upande_irrigation/tests/test_weekly_engine.py`

**Interfaces:**
- Produces:
  - `measured_week(week_start: date) -> tuple[date, date]` — Saturday 9 days before … Friday 3 days before the Monday `week_start` (week_start 2026-12-07 → (2026-11-28, 2026-12-04)).
  - `stage_for(stages: list[dict], on: date) -> dict | None` — the row with the latest `from_date <= on`.
  - `shift_plan(agg: dict, rate_mm_hr: float, coverage_pct: float, stage_pct: float, settings: dict) -> dict` — `{"computed_hours", "cycles", "hours_per_cycle", "deficit_mm", "clean_et_crop_mm"}` using `demand.demand` and `allocate.cycle_plan`.
  - `place(shifts: list[dict], windows: list[tuple[datetime, datetime]], lanes: int, rest_hours: float, busy: list[tuple[datetime, datetime, int]] = (), not_before: datetime | None = None) -> list[dict]` — `shifts` in irrigation order, each `{"shift", "cycles", "hours_per_cycle"}`; returns rows `{"shift", "cycle_no", "lane", "planned_start", "planned_end", "planned_hours", "status", "reason"}`.

- [ ] **Step 1: Write failing tests** with the sheet's numbers:
```python
def test_measured_week_is_sat_to_fri(self):
    self.assertEqual(W.measured_week(date(2026,12,7)), (date(2026,11,28), date(2026,12,4)))

def test_week_49_et_crop_matches_sheet(self):  # 28 Nov–4 Dec daily ET crop from the met sheet
    agg = D.aggregate([{"et_crop": v, "rainfall_mm": 0} for v in (4.275,3.8,5.225,4.75,3.325,4.275,4.75)])
    self.assertAlmostEqual(agg["et_crop_mm"], 30.4, places=3)

def test_week_50_hours_whole_block_rate(self):  # deficit 12.105 mm, 2.34 mm/h, 59 %
    agg = {"days": 7, "et_crop_mm": 25.7, "rainfall_mm": 4.6}
    p = W.shift_plan(agg, 2.34, 59, 100, SETTINGS)
    self.assertAlmostEqual(p["deficit_mm"], 12.105, places=3)
    self.assertAlmostEqual(p["computed_hours"], 12.105/(2.34*0.59), places=3)  # ≈ 8.77

def test_stage_pct_scales_demand(self):  # Stress 50 %: 25.7*0.65*0.5 - 4.6 = 3.7525
    self.assertAlmostEqual(W.shift_plan({"days":7,"et_crop_mm":25.7,"rainfall_mm":4.6},2.34,59,50,SETTINGS)["deficit_mm"], 3.7525, places=4)
```
plus `test_stage_for_picks_latest_started`, `test_two_lanes_run_two_shifts_together` (2 shifts × 1 cycle × 4 h, one 06–18 window, lanes=2 → both start 06:00, lanes 1 and 2), `test_rest_between_a_shifts_cycles` (1 shift, 2 cycles × 3 h, rest 2 h, lanes=1 → second starts 11:00), `test_cycle_never_straddles_window_end` (5 h cycle, 06–18 window, lane busy till 14:00 → placed next day's window), `test_overflow_is_not_placed` (3 shifts × 10 h, one 12 h window, lanes=1 → one Planned, two "Not placed" with reason "run windows full"), `test_busy_lane_time_is_respected`, `test_not_before_skips_past_time`.
- [ ] **Step 2: Run** `--module upande_irrigation.tests.test_weekly_engine` — FAIL (module missing).
- [ ] **Step 3: Implement `engine/weekly.py`.** Placement rule (the tests don't fully pin it):
  round-robin by cycle number — all shifts' cycle 1 in shift order, then all cycle 2, …; each cycle goes to the lane whose next free time (≥ the shift's previous cycle end + rest, ≥ `not_before`, outside `busy` for that lane) is earliest **and** lets the whole cycle fit inside one window; ties → lowest lane number. A cycle that fits nowhere → `Not placed`, reason `"run windows full this week"`.
- [ ] **Step 4: Run** `test_weekly_engine` and `test_demand`, `test_allocate`, `test_runsheet_engine` — PASS.
- [ ] **Step 5: Commit** `feat(planner): weekly engine — Sat–Fri demand with stage %, lane placement`

### Task 3: Week plan service — generate, edit, approve, preview

**Files:**
- Create: `upande_irrigation/api/weekplan.py`
- Test: `upande_irrigation/tests/test_weekplan_api.py`

**Interfaces:**
- Consumes: Task 1 doctypes and `shifts.*`; Task 2 `weekly.*`; `api.runsheet.pumps(farm)` and `R.windows_for_date`.
- Produces:
  - `generate(farm: str | None = None, week_start: str | None = None, force: bool = False) -> list[dict]` (whitelisted POST, roles System Manager / Agriculture Manager) — one plan per section that has active shifts; `week_start` defaults to the next Monday on or after today (Saturday 2026-12-05 → 2026-12-07; on a Monday, that Monday). Creates Draft or refreshes a Draft: rows with `edited=1` keep `hours/cycles/hours_per_cycle`; Approved plans are skipped (returned with `"skipped": "approved"`). Re-lays the preview `cycles` table. Writes an `Irrigation Scheduler Run` audit record. Returns `[{"plan", "section", "status", "planned_hours", "weather_note"}]`.
  - `save_rows(plan: str, rows: list[dict]) -> dict` (POST) — `rows` = `[{"shift", "hours", "cycles", "hours_per_cycle"}]`; sets `edited=1` where any differs from computed; allowed on Draft and Approved (re-lays only cycles from today on, past preview rows kept).
  - `approve(plan: str) -> dict` (POST) — status Approved, `approved_by/at`, `not_approved_used=0`, re-lays from today.
  - `get(farm: str | None = None, week_start: str | None = None) -> dict` (GET) — `{"week_start", "plans": [plan.as_dict() + {"lanes", "capacity_hours", "window_hours"}]}`.
  - `plan_for(section: str, on: date) -> Document | None` — the plan whose week contains `on`.
  - `today_requests(plan, on: date, counted: dict[str, float]) -> list[dict]` — per row: `remaining = hours − counted[shift] − Σ preview cycle hours dated after on`; when > 0, `{"shift","cycles": ceil(remaining / hours_per_cycle),"hours_per_cycle": min(hours_per_cycle, remaining)…}` split so the total equals `remaining`.
  - `lanes_for(farm: str, section: str) -> int` — Pump Profile `max_open_shifts` else Settings `default_open_shifts` else 2.

- [ ] **Step 1: Write failing tests** (fixture like `test_runsheet_api`: farm, section "_TWP_SECTION - <abbr>", 3 blocks, 3 shift rows with section, rate 2.34, coverage 59; Weather Readings 2026-11-28…12-04 with daily `et_crop` the week-49 values and 0 rain; season stage 100 % from 2026-01-01):
  `test_generate_creates_draft_from_sheet_formula` (week_start 2026-12-07: `et_crop_mm` 30.4, `deficit_mm` 19.76, each row `computed_hours` ≈ 19.76/(2.34×0.59), status Draft, `lanes` 2); `test_short_weather_gives_zero_with_note` (delete 2 readings → rows 0 h, `weather_note` contains "5 of 7"); `test_refresh_keeps_edited_rows`; `test_approved_plan_is_not_refreshed`; `test_save_rows_marks_edited_and_relays`; `test_today_requests_rolls_over_skipped_hours` (approved 8 h in 2×4 h preview Mon+Thu; on Tue with counted 0 and Mon cycle skipped → Tue request 4 h); `test_section_without_shifts_gets_no_plan`.
- [ ] **Step 2: Run** `--module upande_irrigation.tests.test_weekplan_api` — FAIL.
- [ ] **Step 3: Implement `api/weekplan.py`.** Windows for the preview: section pump profile windows per day (`R.windows_for_date` over the 7 days, honouring `rest_dates`), else the Settings default window every day.
- [ ] **Step 4: Run** the module — PASS.
- [ ] **Step 5: Commit** `feat(planner): week plan — Saturday draft per section, edits, approve, preview`

### Task 4: Scheduling — Saturday draft, hourly refresh until Monday

**Files:**
- Modify: `upande_irrigation/scheduled/daily.py` (+ `maybe_weekly()`, called first from `maybe_run()`)
- Modify: `upande_irrigation/upande_irrigation/doctype/irrigation_scheduler/irrigation_scheduler.json` (`run_day_of_week` default Saturday; un-hide it, label "Weekly plan day")
- Test: `upande_irrigation/tests/test_weekly_schedule.py`

**Interfaces:**
- Consumes: `weekplan.generate`.
- Produces: `maybe_weekly(now: datetime | None = None) -> str` — returns `"generated"`, `"refreshed"`, or `"idle"` (for tests).

- [ ] **Step 1: Failing tests:** `test_saturday_after_run_hour_generates` (now = Sat 2026-12-05 06:00, run_hour 5 → "generated", plan for 2026-12-07 exists); `test_before_run_hour_is_idle`; `test_sunday_refreshes_short_weather_draft` (draft with `weather_days` 6 and no edited rows → "refreshed"); `test_monday_after_sheet_is_idle`; `test_disabled_scheduler_is_idle`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** Window: from `run_day_of_week` at `run_hour` until the following Monday's `run_hour`. First call in the window generates (guard key `upande_irrigation:weekplan_generated` = week_start); later calls refresh only Drafts with `weather_days < min_weather_days` and no `edited` row. Errors → `frappe.log_error(title="Upande Irrigation — weekly plan failed")`, guard not set.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(planner): Saturday weekly draft, hourly refresh while weather is short`

### Task 5: Run sheet from the week plan; balance as a check

**Files:**
- Modify: `upande_irrigation/api/runsheet.py` (`generate`, new `plan_from_week`, `balance_flags`; module docstring)
- Modify: `upande_irrigation/tests/test_runsheet_api.py` (fixtures gain a week plan; existing balance-driven expectations move to a farm without a plan → "no week plan")
- Test: `upande_irrigation/tests/test_runsheet_weekplan.py`

**Interfaces:**
- Consumes: `weekplan.plan_for`, `weekplan.today_requests`, `weekplan.lanes_for`, `weekly.place`; existing `plan()` (balance) for flags only.
- Produces: `plan_from_week(farm: str, date: date, skip_shifts=()) -> tuple[list[dict], list[str]]` — Irrigation Run rows (with `section`, `pump` = section pump name or `f"{section} pump"`, `kind` "Due", `week_plan`) and summary notes. `balance_flags(farm, date, rows) -> dict[str, str]` — shift → flag text for: balance says Due but plan gives 0 h this week (`"blocks are due by the water balance but the plan gives no hours"`); plan waters a shift whose blocks are all below 50 % of RAW (`"blocks are wet by the water balance (<50 % of RAW)"`).

- [ ] **Step 1: Failing tests:** `test_today_rows_come_from_approved_plan` (approved plan, Mon 2026-12-07 → sheet rows equal Monday preview cycles, `week_plan` set); `test_unapproved_plan_used_and_flagged_on_monday` (Draft → rows created, plan `not_approved_used=1`, sheet summary contains "plan not approved"); `test_regenerate_keeps_acted_rows` (mark one Done, regenerate → kept, its lane time busy); `test_farm_without_shifts_says_so` (summary "no shifts set up"); `test_balance_flag_written_to_plan_row`; `test_sections_without_pump_profile_are_separate_queues` (two sections, no profiles → both start 06:00).
- [ ] **Step 2: Run** `test_runsheet_weekplan` — FAIL.
- [ ] **Step 3: Implement.** `generate()` per farm: kept rows as today; `requests` from `plan_from_week`; place per section with `weekly.place(..., lanes=lanes_for(...), busy=kept lane intervals, not_before=now if today)`; write `balance_flags` onto the plan rows (save plan); remove the shared `DEFAULT_PUMP` queue. Counted hours for `today_requests`: Done/Partial `actual_hours`, Running `planned_hours`, from this week's sheets before `date` plus kept rows today.
- [ ] **Step 4: Run** `test_runsheet_weekplan`, `test_runsheet_api`, `test_valves`, `test_valves_bulk`, `test_today_soil`, `test_weekly_summary` — PASS.
- [ ] **Step 5: Commit** `feat(runsheet): daily cycles from the approved week plan; balance flags disagreement`

### Task 6: Shift import from v15 (with sheet rates) + go-live settings

**Files:**
- Create: `upande_irrigation/migration/import_shifts.py`
- Test: `upande_irrigation/tests/test_import_shifts.py`

**Interfaces:**
- Consumes: `migration/data/shift_mapping.json`, `shift_loader.load_mapping`, `shifts.section_for_prefix`.
- Produces: `run(dry_run: bool = True) -> dict` — `{"shifts", "rows", "excluded", "notes", "stages_created", "settings"}`. Applies `RATES = {"23HA": (2.98, 59), "56HA": (2.34, 59), "65HA": (2.34, 59), "70HA": (2.34, 59)}` to every row, sets `section`, keeps v15 `is_active` (65HA SHIFT 2, 70HA SHIFT 4 inactive); creates one Season Stage per section "Flowering → fruit expansion" 100 % from 2026-01-01 if the section has none; sets Scheduler `enabled=1`, `auto_run_enabled=1`, `run_day_of_week="Saturday"`. `dry_run=True` rolls back and returns the report.
- Invocation: `bench --site <site> execute upande_irrigation.migration.import_shifts.run --kwargs "{'dry_run': False}"`

- [ ] **Step 1: Failing tests:** `test_dry_run_changes_nothing`; `test_rates_come_from_sheet_not_v15_zeros` (a 70HA row → 2.34 / 59); `test_inactive_shifts_stay_inactive`; `test_import_refuses_mixed_sections` (a shift with rows whose prefix sections differ → `frappe.ValidationError`); `test_stage_created_once`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS. Then on webstore-test: `bench --site webstore-test.localhost execute upande_irrigation.migration.import_shifts.run` (dry run) and paste the report counts into the commit message.
- [ ] **Step 5: Commit** `feat(migration): import v15 shifts with the sheet's rates, season stage, weekly schedule`

### Task 7: Week plan screen

**Files:**
- Create: `upande_irrigation/public/js/dashboard/view_weekplan.js` (view id `weekplan`, label "Week plan")
- Modify: `public/js/dashboard/shell.js` NAV — `plan` job views become `[["weekplan","Week plan"],["planner","Irrigation plan"],["now","Irrigation now"],["overview","Week at a glance"]]`
- Modify: `upande_irrigation/www/upande-irrigation.html` (import + register `weekplan`)
- Test: `upande_irrigation/tests/js/weekplan.test.mjs` (pure helpers only)

**Interfaces:**
- Consumes: `weekplan.get`, `save_rows`, `approve`, `generate`.
- Produces: exported pure helpers `rowTotals(rows) -> {hours, cycles}`, `capacityState(planned, capacity) -> "ok" | "tight" | "over"` (tight ≥ 90 %).

Screen per section (farm filter from the sidebar, week picker defaulting to the plan week): header line with status chip (Draft / Approved / "not approved — computed figures used"), stage and %, ET crop, rain, deficit, weather note; table Shift | mm/h | coverage | computed h | **hours** | **cycles** | **h/cycle** | flag; capacity bar planned vs lanes × window hours; buttons Save, Approve (managers), Generate now; preview list of cycles by day (lane, start–end, Not placed in red).

- [ ] **Step 1: Failing JS tests** for `rowTotals` and `capacityState` (`capacityState(151, 168)` → "tight", `(170,168)` → "over").
- [ ] **Step 2: Run** `node --test apps/upande_irrigation/upande_irrigation/tests/js/` — FAIL.
- [ ] **Step 3: Implement the view and helpers; `bench build --app upande_irrigation`.**
- [ ] **Step 4: Run** JS tests — PASS; `test_desk_shell` — PASS; open `/upande-irrigation#weekplan` on webstore-test as an Agriculture Manager (not Administrator), edit a row, approve, confirm the preview updates.
- [ ] **Step 5: Commit** `feat(dashboard): Week plan — edit hours and cycles per shift, approve, week preview`

### Task 8: Data entry API

**Files:**
- Create: `upande_irrigation/api/entry.py`
- Test: `upande_irrigation/tests/test_entry_api.py`

**Interfaces:**
- Produces:
  - `TYPES: dict[str, dict]` keyed by tab id: `weather` (Weather Reading; child `irrometer_reading`), `transfers` (Water Transfer, submittable), `water_meters` (Water Meter Reading), `electricity` (Electricity Meter Reading), `valves` (Valve Event), `run_sheets` (Irrigation Run Sheet; child `runs`), `expected_rain` (Irrigation Settings child `rain_expected`), `reservoir` (Reservoir Pumping Record), `sensors` (Sensor Reading, read-only, only if the doctype exists), `pumps` (Irrigation Pump Profile), `blocks` (Irrigation Block Profile), `stages` (Irrigation Season Stage), `shifts` (Irrigation Scheduler `shift_blocks`). Each: `{"doctype", "date_field", "farm_field", "filters": [fieldnames], "columns": [fieldnames], "form": [fieldnames], "child": fieldname|None, "read_only": bool}`.
  - `types() -> list[dict]` (GET) — tab id, label, columns/filters/form with labels & fieldtypes from meta, `can_create/can_write/can_submit` from `frappe.has_permission`; tabs whose doctype is missing are omitted.
  - `list_rows(tab: str, farm=None, from_date=None, to_date=None, filters: dict | None = None, start=0, page_length=50) -> dict` — `{"rows", "total", "missing_days": [dates]}`; `missing_days` only for `weather` (days in range with no reading for the farm).
  - `save(tab: str, doc: dict) -> dict` (POST) — insert or update with normal permissions (no `ignore_permissions`); child rows replaced from `doc[child]`; returns the saved doc.
  - `act(tab: str, name: str, action: "submit" | "cancel") -> dict` (POST) — only for submittable tabs, via `doc.submit()` / `doc.cancel()`.

- [ ] **Step 1: Failing tests:** `test_types_hide_missing_doctypes`; `test_list_filters_by_farm_and_dates`; `test_weather_missing_days` (readings on 1st,2nd,4th → missing [3rd]); `test_save_respects_permissions` (as a user without write → `frappe.PermissionError`); `test_save_weather_with_irrometer_rows`; `test_transfer_submit_and_cancel`; `test_read_only_tab_refuses_save`; `test_shifts_tab_saves_into_scheduler`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** Expected-rain and shifts tabs are child tables of Singles: list returns child rows, save edits the Single's table.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(entry): one API to list, filter and save every manual irrigation record`

### Task 9: Data entry screens

**Files:**
- Create: `upande_irrigation/public/js/dashboard/view_entry.js` — `export function entryViews(): View[]`, one view per tab id `entry-<tab>` built from `entry.types()`.
- Modify: `shell.js` NAV — new job after "Field": `{ id: "entry", label: "Data entry", icon: "setup", views: [["entry-weather","Weather"],["entry-transfers","Water transfers"],["entry-water_meters","Water meters"],["entry-electricity","Electricity"],["entry-valves","Valve events"],["entry-run_sheets","Run sheets"],["entry-expected_rain","Expected rain"],["entry-reservoir","Reservoir pumping"],["entry-sensors","Sensors"],["entry-pumps","Pumps"],["entry-blocks","Blocks"],["entry-stages","Season stages"],["entry-shifts","Shifts"]] }` (shell already drops views that aren't mounted).
- Modify: `view_setup.js` — "Record daily" group links point to the new tabs.
- Modify: `www/upande-irrigation.html` — register `...entryViews()`.
- Test: `upande_irrigation/tests/js/entry.test.mjs`

**Interfaces:**
- Consumes: Task 8 API.
- Produces: pure helpers `filterQuery(tab, sidebarFilters, tabFilters) -> object`, `formValue(fieldtype, raw)` (Float/Int parse, Check → 0/1, Date passthrough, empty → null).

Each tab: filter row (sidebar farm + period, then the tab's own filters), TablePager table, **New** button and row click → side panel form (fields from `form`, child table editable for weather irrometers / run-sheet rows), Save; Submit/Cancel on transfers when permitted; weather tab shows missing days as a red strip above the table; read-only tabs hide New/Save.

- [ ] **Step 1: Failing JS tests** for `filterQuery` and `formValue` (`formValue("Float","2,5")` → null; `formValue("Check", true)` → 1).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement; `bench build --app upande_irrigation`.**
- [ ] **Step 4: Run** JS tests — PASS; on webstore-test as an Irrigation User: add a Weather Reading with two irrometer rows, edit a Water Meter Reading, submit a Water Transfer draft; confirm filters (farm, dates, section) narrow the lists and a missing weather day shows.
- [ ] **Step 5: Commit** `feat(dashboard): Data entry job — every manual record listed, filtered and edited in place`

### Task 10: Whole-suite check and hand-off notes

- [ ] **Step 1:** `bench --site webstore-test.localhost run-tests --app upande_irrigation` — compare failures with the known pre-existing ones (test_api_smoke ×2: no Sensor Readings table; migration_e2e Weather count + RPR series; test_valves shift join). No new failures.
- [ ] **Step 2:** `node --test apps/upande_irrigation/upande_irrigation/tests/js/` — PASS.
- [ ] **Step 3:** Write `docs/superpowers/specs/2026-12-12-weekly-planner-and-data-entry-design.md` § "Go-live" addendum: deploy + migrate, then `import_shifts.run` dry run → real run on live **only with the user's go-ahead**, then generate the current week's plan.
- [ ] **Step 4: Commit** `docs(planner): go-live steps`

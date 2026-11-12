# Water Flow View — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new "Water flow" dashboard view. It draws a farm's river → pumps → reservoir → sections → valves → blocks → tensiometers as an isometric map with live state. From the map, operators can switch valves and pumps, log tensiometer readings and open the linked records.

**Architecture:**
- **Backend:** one read endpoint, `api/flow.fetch(farm)`, returns topology and live state in a single payload. Valve writes reuse `api/valves`. Two new small write endpoints: pump override and tensiometer log.
- **Front end:** three ES modules, split by responsibility:
  - `flow_layout.js`: pure iso layout, unit-tested with `node --test`.
  - `flow_scene.js`: SVG drawing from layout + state.
  - `view_flow.js`: the view contract, camera, panel, popups and actions.

**Tech Stack:** Frappe 16 (Python), vanilla ES modules, inline SVG, Node 24 built-in test runner for the pure layout.

**Spec:** `docs/superpowers/specs/2026-11-12-water-flow-view-design.md`
**Visual reference:** `.superpowers/brainstorm/193539-1794483251/content/water-flow-v11.html` (local only, git-excluded). Copy its look (colours, sizes, motion, Meadow ground, trees, callouts, toolbar), not its code.

## Global Constraints

- Site for tests: `bench --site webstore.localhost run-tests --app upande_irrigation --module <m>`. JS: `node --test upande_irrigation/tests/js/`.
- Commits go to `main` as the repo's configured author. No co-author lines, and no AI/product names in code, docs or commit messages.
- Tests that hit code which commits use `NoCommit` from `tests/helpers.py`. Records come from `make_farm` / `make_warehouse`.
- Seeding belongs in `after_migrate`. Patches are only for one-off data fixes, because `bench install-app` skips patches.
- A Pump Profile with a blank `pump_role` is a Section pump. A blank `water_source`, or a section with no Pump Profile, counts as Reservoir (same rule as `api/runsheet.pumps`).
- Who may act: anyone with `write` on Tank And Valve (Agriculture Manager, System Manager). The same check gates pump overrides and tensiometer logging.
- Tension bands on the 30 cm (`irrometer_1ft_reading`) value: `< 20` Wet, `< 40` Optimal, `< 60` Drying, else Stressed. These are the same as `view_weather.js` `tension()`. The irrigation point line is at 40 cb.
- No reservoir level percentage anywhere.
- Plain ES modules with no new libraries. Every new JS/CSS file is loaded with the page's `?v={{ asset_version }}` token.

## Review Focus

1. **A farm whose sections have no Pump Profiles** (today's webstore data) must still draw every section with a grey "no Pump Profile" pump fed from the reservoir, never raise, and show no intake. Test: `test_fetch_without_pump_profiles` (Task 2).
2. **A block in two shifts** (ten Lokitela blocks are) must count as irrigating if either shift's run is live, and list both runs. Test: `test_block_in_two_shifts` (Task 2).
3. **An Agriculture User (read-only on valves) calling the pump override or tensiometer log** must get PermissionError, and the payload says `can_control: false` so the UI hides the switches. Tests: `test_pump_override_needs_valve_write`, `test_log_irrometer_needs_valve_write` (Task 1). JS hides controls when `can_control` is false (Task 6).
4. **A section with more than 24 blocks or long group names** (Endebess has 64 blocks in one section) must lay out without overlapping the next section. Test: `layout handles 64-block section without overlap` (Task 4).
5. **Water Transfer rows with no `farm`** (older data) must not break the reservoir inflow or records for a farm-filtered view. On a single-farm site they count for that farm; otherwise they are ignored. Test: `test_inflow_ignores_unfarmed_transfer_on_multi_farm_site` (Task 3).

---

### Task 1: Data model — pump override, tensiometer log, permissions, Water Transfer farm

**Files:**
- Modify: `upande_irrigation/upande_irrigation/doctype/irrigation_pump_profile/irrigation_pump_profile.json` (add fields)
- Modify: `upande_irrigation/upande_irrigation/doctype/irrometer_reading/irrometer_reading.json` (permissions)
- Modify: `upande_irrigation/upande_irrigation/doctype/water_transfer/water_transfer.json` (add `farm`)
- Create: `upande_irrigation/patches/v1_0/water_transfer_standard_farm.py`; Modify: `upande_irrigation/patches.txt`
- Create: `upande_irrigation/api/flow.py` (write endpoints only in this task)
- Test: `upande_irrigation/tests/test_flow_actions.py`

**Interfaces:**
- Produces: `flow.can_control() -> bool`, `flow.set_pump_override(pump_profile: str, state: str) -> dict` returning `{ok, pump_profile, manual_state, set_by, set_at}`, and `flow.log_irrometer(block: str, d30: float, d60: float|None=None, date: str|None=None) -> dict` returning `{ok, name, status}`.
- Pump Profile fields: `manual_state` Select `Auto\nForced On\nForced Off` (default `Auto`), `manual_state_set_at` Datetime (read only), `manual_state_set_by` Link User (read only), in a collapsible section "Operator override" at the end.

- [ ] **Step 1: Write failing tests** in `test_flow_actions.py` (class `TestFlowActions(NoCommit, FrappeTestCase)`, farm `_Test Flow Farm`, one section, one block, one Pump Profile):
  - `test_pump_override_sets_state`: as Administrator, `set_pump_override(p, "Forced Off")`. The doc then has `manual_state == "Forced Off"`, `manual_state_set_by == "Administrator"` and `manual_state_set_at` set. `flow_rate` is unchanged.
  - `test_pump_override_rejects_bad_state`: `"On"` raises `frappe.ValidationError`.
  - `test_pump_override_needs_valve_write`: a user with only Agriculture User → `frappe.PermissionError` (use `frappe.set_user`, restore in `finally`).
  - `test_pump_override_allowed_for_agriculture_manager`: a user with only Agriculture Manager succeeds, although they cannot write Pump Profile directly.
  - `test_log_irrometer_creates_row`: `log_irrometer(block, 45, 30, "2026-11-12")`. The row has 1ft=45, 2ft=30 and `status == "Dry"`. With 35 the status is `"Wet"`.
  - `test_log_irrometer_needs_valve_write`: Agriculture User → PermissionError.
  - `test_water_transfer_has_farm_field`: `frappe.get_meta("Water Transfer").get_field("farm").options == "Farm"`.

- [ ] **Step 2: Run** `bench --site webstore.localhost run-tests --app upande_irrigation --module upande_irrigation.tests.test_flow_actions`. Expected: FAIL (module `flow` / fields missing).

- [ ] **Step 3: Implement**
  - The JSON field additions above, with Irrometer Reading permissions: Agriculture Manager and System Manager get read/write/create, Agriculture User gets read.
  - Water Transfer `farm`: Link Farm, after `date`, `in_list_view` and `in_standard_filter`.
  - The patch deletes `Custom Field` named `Water Transfer-farm` if it exists (column and data stay). Register it in `patches.txt` after `add_reservoir_farm`.
  - `can_control()` = `frappe.has_permission("Tank And Valve", "write")`.
  - `set_pump_override` validates the state, raises `frappe.PermissionError` unless `can_control()`, then `frappe.db.set_value` on the three fields (no full save) and commits.
  - `log_irrometer`: the same gate, then inserts with `ignore_permissions=True`. The date defaults to today. Status is `Dry` if `d30 > 40` else `Wet`.

- [ ] **Step 4: Migrate and run** `bench --site webstore.localhost migrate`, then the test module. Expected: all PASS.

- [ ] **Step 5: Commit** `feat(flow): pump override, tensiometer log, Water Transfer farm`

### Task 2: `flow.fetch` — topology and live state

**Files:**
- Modify: `upande_irrigation/api/flow.py`
- Test: `upande_irrigation/tests/test_flow_fetch.py`

**Interfaces:**
- Consumes: `api.valves.list_states(farm)`, `api.runsheet._pump_profiles(farm)`, `engine.runsheet.windows_for_date(date, windows, rest_dates)` (returns `[(start_dt, end_dt)]`, so check its actual return in `engine/runsheet.py` and adapt).
- Produces: `flow.fetch(farm=None) -> dict` (whitelisted, GET) with exactly this shape. Task 3 adds `reservoir` and `records`.

```text
{ farm, farms: [str], now, can_control: bool,
  intake: null | Pump,
  sections: [ { name, label, source: "River"|"Reservoir", area_ha, pump: Pump,
               blocks: [ { name, label, group, area_ha, valves: [str],
                           tension: null | {d30, d60, date, status, trend: [d30 oldest→newest, ≤7]},
                           balance: null | {depletion_mm, raw_mm, date},
                           runs: [ {shift, start, end, status} ],
                           irrigating: bool } ] } ],
  valves: { name: {label, block, effective_state, manual_state, override_active,
                   schedule_state, schedule_ends_at, next_scheduled_at} } }
Pump = { profile: str|null, label, flow, source, scheduled: bool,
         manual_state: "Auto"|"Forced On"|"Forced Off", running: bool,
         windows_today: [[start "HH:MM", end "HH:MM"]] }
```

- Rules:
  - **Section label:** strip ` - XX`, strip `_SECTION`, `NNHA` → `NN ha` (`"23HA_SECTION - KL"` → `"23 ha"`).
  - **Block label/group:** strip ` - XX`. If the name has `" BLK "` after a non-`BLOCK` prefix, group = prefix and label = `"BLK n"`. Otherwise group `""` and label = the name without a leading `BLOCK ` (`"MIMA BLK 9 - KL"` → `("MIMA", "BLK 9")`, `"BLOCK BLK 1 - KL"` → `("", "BLK 1")`).
  - **Section order:** River-sourced first, then the rest, each by label with natural number order.
  - **Section pump scheduled:** a run on the farm's sheet for today with `section == name`, status Planned/Running, and `planned_start <= now <= planned_end` (or Running and `planned_end` within the last 6 h, as in `list_states`).
  - **Intake scheduled:** now is inside one of today's windows.
  - **running:** override first (`Forced On` → True, `Forced Off` → False), else scheduled.
  - **Block irrigating:** any of its valves has `effective_state == "ON"` and the section pump is running.
  - **runs:** today's runs of every shift containing the block (via Irrigation Shift Block).
  - **farm=None:** the first farm (by name) that has active Irrigation Block Profiles. `farms` lists all such farms.

- [ ] **Step 1: Write failing tests** in `test_flow_fetch.py` (fixture: farm, sections `_Test FL 23HA_SECTION`, `_Test FL 56HA_SECTION`, 3 blocks in the first, 2 in the second, valves on 3 blocks, a River-sourced Pump Profile for the first section, today's run sheet with one Running run for shift A covering block 1, Irrometer Readings ×8 for block 1, a Block Balance row):
  - `test_shape_and_order`: keys as above. The River section is first, and its label ends with `"ha"`.
  - `test_fetch_without_pump_profiles`: the second section's `pump.profile is None`, `source == "Reservoir"`, `running is False`. `intake is None`.
  - `test_block_irrigating_needs_pump`: block 1 is irrigating. After `set_pump_override(profile, "Forced Off")` it is not.
  - `test_block_in_two_shifts`: block 2 is in shift A and shift B. B has a Planned future run. `runs` has 2 entries and `irrigating` follows A.
  - `test_tension_latest_and_trend`: `tension.d30` is the newest row, and `len(trend) == 7`, oldest first.
  - `test_group_and_label_parsing`: the two examples above, through the private helper `_block_label(name) -> (group, label)`.
  - `test_can_control_false_for_agriculture_user`.

- [ ] **Step 2: Run** the module. Expected: FAIL.
- [ ] **Step 3: Implement `fetch`** with bulk queries only: profiles, readings (one query, grouped in Python, last 7 per block), balance (latest per block), runs + shift blocks, `list_states`. No query per block.
- [ ] **Step 4: Run.** Expected: PASS. Also run `test_runsheet_api` and `test_api_smoke` to confirm nothing else broke.
- [ ] **Step 5: Commit** `feat(flow): fetch farm topology and live state`

### Task 3: `flow.fetch` — reservoir and linked records

**Files:** Modify `upande_irrigation/api/flow.py`. Test: `upande_irrigation/tests/test_flow_records.py`.

**Interfaces:**
- Produces, added to the `fetch` payload:

```text
reservoir: { inflow_m3: float|null, inflow_source: "Water Transfer"|"Reservoir Pumping Record"|null,
             inflow_date: str|null, draw_m3_hr: float }
records: { farm: {Doctype: Rec}, section: {section: {Doctype: Rec}},
           block: {block: {Doctype: Rec}}, valve: {valve: {Doctype: Rec}} }
Rec = { name, date, summary }      # summary: one short line, e.g. "570 m³ · 399 kWh"
```

- Rules:
  - **Inflow:** today's Water Transfer `water_used` sum for the farm. If there is none, today's Reservoir Pumping Record `volume_of_water_used_m3`. Never add both. If neither exists today, use the most recent day that has either, and set `inflow_date` to it.
  - **Water Transfer rows with a blank `farm`:** count them only when the site has exactly one farm with Block Profiles.
  - **draw_m3_hr:** the sum of `flow` of running Reservoir-sourced section pumps.
  - **Doctype keys and filters:**
    - farm: Reservoir Pumping Record, Water Transfer, Weather Reading, Irrigation Run Sheet, Irrigation Scheduler Run (latest by `creation`)
    - section: Water Meter Reading, Electricity Meter Reading (`irrigation_section`), Irrigation Pump Profile
    - block: Irrigation Block Balance, Irrometer Reading (`irrigation_block`), Irrigation Block Profile, Valve Event (`block`)
    - valve: Valve Event (`valve`), Tank And Valve
  - **Queries:** one query per doctype for the farm, grouped in Python.

- [ ] **Step 1: Failing tests**
  - `test_inflow_prefers_water_transfer`: both exist today → the WT value and source.
  - `test_inflow_falls_back_to_rpr`
  - `test_inflow_ignores_unfarmed_transfer_on_multi_farm_site`: two farms with profiles, and an unfarmed WT is not counted.
  - `test_records_latest_per_node`: two Water Meter Readings → the newer one. `summary` contains `"m³"`.
  - `test_draw_sums_running_reservoir_pumps`
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(flow): reservoir inflow and linked records`

### Task 4: `flow_layout.js` — pure isometric layout

**Files:**
- Create: `upande_irrigation/public/js/dashboard/flow_layout.js`
- Test: `upande_irrigation/tests/js/flow_layout.test.mjs`

**Interfaces:**
- Produces:
  - `export const U = 17` and `export function iso(gx, gy, z = 0) -> [x, y]` (`x = (gx-gy)*U*0.866`, `y = (gx+gy)*U*0.5 - z`).
  - `export function layout(model) -> Layout`, where `model` is the `fetch` payload.

```text
Layout = { riverX, main: [gx,gy]|null, reservoir: {gx,gy,w,d}|null, trunkX,
           sections: { name: { o:[gx,gy], width, depth, pump:[gx,gy], headerX,
                               rows: [ { y, group, blocks:[{name, gx, gy}] } ] } },
           bounds: { minGx, minGy, maxGx, maxGy }, end }
```

- Rules:
  - Grid constants `CELL = 2.05`, `TILE = 1.6`, `COLS = 6`.
  - A new group starts a new row with an extra `0.7` gap.
  - River-sourced sections are stacked from `gy ≈ 1` at `gx = 7`. Reservoir sections are stacked below them at `gx = 21`, with a `6.5` gap between sections.
  - Pump at `[o.gx - 0.95, o.gy - 2.4]`, header at `o.gx - 0.95`.
  - The reservoir sits midway along the reservoir sections' pump span, at `gx 6.5`, size `6.4`. The main pump is at `gx 2.6`. The trunk is at `gx 15`.
  - With no River-sourced section and no intake, the river is still drawn. With no reservoir-fed section, there is no reservoir and no main pump.

- [ ] **Step 1: Failing tests** (`node:test` + `assert`), using small synthetic models:
  - `river sections come first`: a River section's `o.gy` is less than any Reservoir section's.
  - `rows wrap at 6 and break on group`: 8 blocks of group A + 3 of B → rows `[6,2,3]`, with the third row starting a group.
  - `no reservoir when every section is river-fed`: `reservoir === null`, `main === null`.
  - `layout handles 64-block section without overlap`: sections of 64 and 23 blocks. Their footprint rectangles `[o, o+width] × [pump.gy, o.gy+depth]` do not intersect.
  - `iso projects`: `iso(1,0)` deep-equals `[14.722, 8.5]` to 3 decimals.
- [ ] **Step 2: Run** `node --test upande_irrigation/tests/js/`. Expected: FAIL. **Step 3: Implement** (no DOM access at import time). **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(flow): isometric layout`

### Task 5: `flow_scene.js` — SVG scene and shared tension band

**Files:**
- Create: `upande_irrigation/public/js/dashboard/flow_scene.js`
- Modify: `upande_irrigation/public/js/dashboard/palette.js` (export `tensionBand`), `view_weather.js` (import it instead of the local `tension()`)
- Test: add `upande_irrigation/tests/js/palette.test.mjs`

**Interfaces:**
- Produces:
  - `export function tensionBand(cb) -> {key: "none"|"wet"|"optimal"|"drying"|"stressed", label, color}` in `palette.js`. Its labels and colours are exactly those of today's `view_weather.tension()`.
  - `export function drawScene(svg, model, lay, opts) -> void` in `flow_scene.js`, where `opts = {selected: section|null, layers: {valves, tensio, labels}, onPick(kind, key, event), onSection(name)}`. `kind ∈ "pump"|"valve"|"tm"|"block"|"reservoir"`, and `key` is the profile/section name, valve name, block name or `"reservoir"`.
- Look (copy from the mockup):
  - Meadow ground and contours, clipped to the ground polygon. Deterministic trees placed outside pads, reservoir, trunk and river bank.
  - River band with bank. Reservoir basin at a neutral fill, with no % (its callout shows `inflow_m3` and date).
  - Pump houses with an impeller (`.spin` only when running) and a gold dot when overridden.
  - Section pads. The selected one is teal-outlined, and the others are at 0.35 opacity with their callouts too.
  - Pipes with casing. Teal `.flow` dashes only on segments carrying water: the main pump → reservoir when the intake is running, river → section pump for running River sections, trunk segments to running reservoir pumps, the header to rows with an irrigating block, and the lateral up to the last irrigating block.
  - Block tiles: top colour from `tensionBand(d30)` tints (four bands plus none). Irrigating blocks are raised to 6 and teal. A block with no valves is dashed.
  - Valve posts are teal when `effective_state == "ON"`, with a gold dot when `override_active`. Tensiometer stakes are coloured by band.
- [ ] **Step 1: Failing test** `palette.test.mjs`: `tensionBand(null).key === "none"`, `19→wet`, `20→optimal`, `39→optimal`, `40→drying`, `60→stressed`.
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement** `tensionBand`, switch `view_weather.js` to it, and write `drawScene`. Each clickable group gets class `hit` and calls `opts.onPick`. **Step 4: Run** the node tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(flow): SVG scene; share the tension band with Weather`

### Task 6: `view_flow.js` — the view, controls and wiring

**Files:**
- Create: `upande_irrigation/public/js/dashboard/view_flow.js`, `upande_irrigation/public/css/flow.css`
- Modify:
  - `public/js/dashboard/shell.js`: add `["flow", "Water flow"]` to `NAV` after `["control", …]`, and an `ICONS.flow` (three-node pipe glyph, same stroke style).
  - `www/upande-irrigation.html`: import `view_flow.js`, add it to `views`, link `flow.css`, and add a `<section data-guide="flow">` paragraph.

**Interfaces:**
- Consumes: `flow.fetch`, `flow.set_pump_override`, `flow.log_irrometer`, `valves.set_override`, `valves.set_override_bulk` (with an explicit `valves` list), `layout`, `drawScene`, `tensionBand`, and the shell's `pagehead`, `statusStrip`, `icon`.
- Produces: the view `{ id: "flow", label: "Water flow", pollMs: 30000, mount, refresh, unmount }`.
- Behaviour (as in the spec and mockup):
  - **Header:** KPIs: Inflow today (m³), Pumps on (n of total), Irrigating (blocks), Overrides.
  - **Section tabs:** Whole farm + each section.
  - **Canvas toolbar:** layer toggles on the left. `+ / − / Fit` on the right with a 12 px gap.
  - **Camera:** wheel zoom about the cursor, drag pan, and a 420 ms ease-out glide to a section. Polling refreshes the state but keeps the camera, the selection and an open popup.
  - **Right panel:** Farm / Section / Block states with bulk actions and per-valve `A/Open/Close`.
  - **Popups:** pump, valve, tensiometer (inline log form → `log_irrometer`, then refresh) and reservoir.
  - **Records rows:** Open → `/app/<slug>?<field>=<value>`, + Log → `/app/<slug>/new?<field>=<value>`.
  - **Bulk confirm:** an in-theme dialog naming the verb and count. The verbs come from `view_control.js`.
  - **Permissions:** when `can_control` is false, switches and bulk buttons are not rendered, and the popups show state only.
  - **Layout:** below 1100 px wide, the panel stacks under the canvas.
  - **Errors:** a failed write shows `statusStrip` with the server message and re-enables the controls.
- [ ] **Step 1: Implement** the view and CSS.
- [ ] **Step 2: Check** `node --check` on each new JS file, then `bench build --app upande_irrigation` (to refresh the asset version) and confirm the page loads with no console errors (Task 7 drives the browser).
- [ ] **Step 3: Commit** `feat(flow): Water flow view`

### Task 7: Test data on webstore.localhost and verification as a real user

**Files:**
- Create: `upande_irrigation/dev/seed_flow_demo.py` (dev only, never in hooks or patches), exposing `run(farm="Lokitela")`.

- [ ] **Step 1: Write `run`.** It must be idempotent. It creates:
  - Pump Profiles: `Lokitela Reservoir Intake` (Reservoir intake, River, 42 m³/h, window 05:00–13:00); `23 ha pump` (River direct, 23HA section, 38 m³/h); `56/65/70 ha pump` (Reservoir, 44–48 m³/h), each with a 05:00–18:00 window.
  - 14 days of Irrometer Readings for every Lokitela block with valves (deterministic values 8–70).
  - Today's run sheet via `api.runsheet.generate(farm, today)`.
- [ ] **Step 2: Run it.** `bench --site webstore.localhost execute upande_irrigation.dev.seed_flow_demo.run`
- [ ] **Step 3: Verify as an Agriculture Manager test user** (not Administrator), against a server serving webstore.localhost (`:8003`). Use headless Chrome screenshots:
  - The view loads, all four Lokitela sections draw, and choosing a section glides the camera to it.
  - Forcing one valve closed shows on Valve Control.
  - A pump forced off stops the flow on its section.
  - Log reading recolours the block.
  - An Agriculture User sees no switches.
  - Fix anything found, re-run the Python and node tests, and commit `chore(flow): demo seed and fixes`.

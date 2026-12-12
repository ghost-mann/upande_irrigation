# Weekly planner from the Lokitela sheet + Data entry section — design

Date: 2026-12-12 · Board task 03992 (kaitetv16-staging PROJ-0014) · App: upande_irrigation (`main`, ghost-mann author, no Claude co-author line — repo convention)

## Why

Kaitet plans Lokitela irrigation in a workbook ("2026 Lokitela Avo water requirements and scheduling", tabs *70,65& 54 HA – 2026 SEASON* and *23HA – 2026 SEASON*) fed by the daily met sheet ("Lokitela_Meteriological_Data"). The ERP replaced that weekly planner on 2026-09-28 with a daily FAO-56 balance + run sheet; on 11-12 and again 12-07 the user chose to go back to their own weekly sheet formulas. Today live plans nothing at all: kaitet-group has 142 Block Profiles but **0 shift rows** in Irrigation Scheduler and **0 Pump Profiles**, so every daily run sheet reads "0 shifts in 0 cycles".

Success: every Saturday Lokitela gets a weekly plan per section that reproduces the sheet's figures (with the coverage choice below), the farm manager adjusts and approves it, and the daily run sheets / valves / Water flow run from it. Managers can also enter and correct every manual irrigation record from one dashboard section with proper filters.

Anti-goals: a plan that silently gives 0 h (missing weather must say so); dropping cycles that don't fit without saying so; breaking the operator's daily run-sheet ticks, valves or Water flow; a "modelled" number shown where data is missing.

## Part 1 — Weekly planner

### What the sheet does (verified against the xlsx)

Per section, per week row (Monday-dated, irrigated the *following* week — column "Irrigation Wk" = row week + 1):

| Sheet column | Meaning | Formula |
|---|---|---|
| C ETcrop mm/Wk | Σ daily ET crop, **Saturday → Friday** | daily ET crop = (rain + pan cups × 0.5) × 0.95 (already in `events/weather_reading.py`) — wk 49 = 30.4 = Σ 28 Nov–4 Dec exactly |
| D % | crop coefficient | 0.65 |
| E mm | C × D | |
| F Rainfall | Σ rain, same Sat–Fri | |
| G Irr deficit | max(0, E − F) | |
| H Irrigation % | growth-stage factor | 1.0 flowering→fruit expansion, 0.75 (0.8 in older tabs) maintenance, 0.5 stress |
| M mm/Hr | rate on the wetted area | micro L/h × micros/ha ÷ 10 000 ÷ coverage (70/65/56: 55×250 → 2.34 at 0.59; 23 HA: 70×250 → 2.98 at 0.59) |
| N Hrs/Wk | hours per shift | **user decision below** |
| O / P | cycles per week / hours per cycle | O chosen by hand (0–2), P = N ÷ O |
| Q "Rounding" | hours actually set | hand-entered, often differs from P (5.8 → 4, 2.4 → 3) |

### Decisions made by the user (2026-12-12)

1. **Approach A** — weekly plan, daily placement. The weekly job produces the week's plan; the existing morning run sheet places that day's cycles. (Rejected: B, write all seven run sheets on Saturday — stale after any skipped day and conflicts with the "acted-on shift keeps its rows" rule; C, restore the 09-28 scheduler — laid cycles back-to-back from Monday 00:00, ignored run windows, valves never read it.)
2. **Hours formula** — hours/week = deficit ÷ (mm/h × coverage/100), i.e. divided by the whole-block rate. This is what `engine/demand.py` already does. (The 70/65 tab multiplies by coverage, the 23 HA tab ignores it; the user chose ÷.) Worked example wk 50, 70/65 HA: deficit 12.1 mm ÷ (2.34 × 0.59) ≈ 8.8 h.
3. **Deficit** = max(0, Σ ET crop (Sat–Fri) × 0.65 × stage % − Σ rain (Sat–Fri)). Stage % multiplies the crop demand (sheet column H).
4. **Stage %** from a **season calendar per section**: rows of (section, stage, %, start date); the stage in force on the plan week's Monday applies. Overridable per plan in the draft.
5. **Draft → Approve.** Saturday at the Scheduler's run hour the plan is created as a Draft. The manager edits per-shift hours / cycles / hours-per-cycle and approves. Only an Approved plan's cycles are placed; if a plan is still Draft when Monday's morning run sheet is generated, the computed figures are used and the plan and run sheet are flagged "not approved".
6. **Sections are Link → Warehouse** (live: `23HA_SECTION - KL`, `56HA_SECTION - KL`, `65HA_SECTION - KL`, `70HA_SECTION - KL`, groups under `Lokitela - KL`; the sheet's "54 HA" is live's 56HA). Every new or changed `section` field is a Link to Warehouse.
7. **Shift data** — import the 57 v15 Block Types (Lokitela 23 HA ×7, 56 HA ×15, 65 HA ×15, 70 HA ×20) to live with the existing `migration/shift_loader.py`, then maintain them on Setup. Endebess has no shifts: it shows "no shifts set up", nothing is invented.
8. **Placement**: each section is its own queue (even without a Pump Profile — this replaces today's single shared `DEFAULT_PUMP` queue for profile-less sections), shifts in shift-number order, inside the pump's run windows (default 06:00–18:00 every day until Pump Profiles exist), cycles of one shift spread across the week with `cycle_rest_hours` between them; what doesn't fit is a row with status **Not placed**.
10. **Several shifts open at once** (user, after the builder check): a section's pump feeds up to N shifts concurrently, N set on Setup, **default 2**. Stored as `max_open_shifts` Int on Irrigation Pump Profile, with `default_open_shifts` (2) on Irrigation Settings for sections without a profile. Placement fills N parallel lanes per section. Capacity check: 70 HA at week-50 figures ≈ 158 h vs 2 × 84 h = 168 h.
9. **Daily balance stays** as a check: where a shift's blocks' balance strongly disagrees with the plan, the shift is flagged on the dashboard (never changes the plan).

### Data model

- **Irrigation Shift Block** (child of Irrigation Scheduler): add `section` Link Warehouse. Backfill from the shift-name prefix (`70HA - SHIFT 3` → `70HA_SECTION - KL`) in a patch and in the loader. `shifts.py` reads `section` instead of parsing the prefix (keep the prefix as fallback for rows without it).
- **Irrigation Season Stage** (new, standalone, not submittable): `farm` Link Farm, `section` Link Warehouse, `stage` Select (Flowering → fruit expansion / Maintenance / Stress), `stage_pct` Float (default by stage 100/75/50), `from_date` Date, `notes`. Unique (section, from_date).
- **Irrigation Week Plan** (new, parent, one per section per week): `farm`, `section` Link Warehouse, `week_start` (Monday irrigated), `measured_from`/`measured_to` (Sat–Fri), `status` Select Draft/Approved/Superseded, `approved_by`/`approved_at`, `not_approved_used` Check, `stage`, `stage_pct`, `et_crop_mm`, `kc` (0.65), `rain_mm`, `deficit_mm`, `weather_days`, `weather_note`, `rows` Table → **Irrigation Week Plan Shift**: `shift`, `mm_hr`, `coverage_pct`, `computed_hours`, `hours` (editable, defaults to computed), `cycles` (editable), `hours_per_cycle` (editable, defaults hours ÷ cycles), `balance_flag` Small Text, `notes`. Unique (section, week_start). Re-running the generator refreshes a Draft (keeps manual edits on rows where `hours` ≠ `computed_hours`), never touches an Approved plan.
- **Irrigation Run.section**: change Data → Link Warehouse (values written today are already section warehouse names; verify, patch-clean any that aren't). Add `week_plan` Link Irrigation Week Plan to Irrigation Run so a cycle traces back to its plan.
- **Irrigation Scheduler Run Shift.section**: Data → Link Warehouse.
- **Irrigation Planner**: stays as read-only history (0 records on live); no new writes.

### Flow

1. **Saturday** (hourly cron already exists in `scheduled/daily.py`; add a weekly branch keyed on `run_day_of_week` = Saturday and `run_hour`, guarded like the morning sheet): for each farm with active shift rows, for each section: aggregate Weather Readings Sat–Fri (`engine/demand.aggregate`); refuse with a visible note when fewer than `min_weather_days` (plan still created, rows at 0 h, `weather_note` says why); compute per shift with `demand()` extended for stage %; cycles from `allocate.cycle_plan`; create/refresh the Draft; write an Irrigation Scheduler Run audit record (doctype exists).
2. **Manager** opens the plan in the dashboard (Schedule & plan → Irrigation plan tab, which already exists as `view_planner.js`): one table per section, editable hours / cycles / hours per cycle, totals vs pump capacity, Approve button (roles: System Manager, Agriculture Manager). Also a "Generate now" button for an ad-hoc week.
3. **Placement** at approval (and at Monday's fallback): lay out every cycle of the section's shifts across Mon–Sun inside the pump windows (`engine/runsheet.windows_for_date`), shift order, rest between a shift's cycles; store the planned start/end per cycle (on the plan, e.g. a third child table or JSON on the row — builder's call) so the week is visible before it runs.
4. **Each morning** `api/runsheet.generate` builds today's sheet from the approved (or fallback) plan's cycles for that date instead of from `plan()` (the balance-driven sizing). Keep the existing rules: shifts the operator already acted on keep their rows; `not_before=now` for today; supply check; summary text. Shifts on farms without a week plan (Endebess) get nothing and the summary says "no shifts set up".
5. **Check**: the morning job also computes the balance-driven need (existing `plan()`) and, where for a shift the balance says Due but the plan gives 0 h that day/week, or the plan waters a shift whose blocks are all below 50 % of RAW, writes `balance_flag` on the week-plan row; the Today/Plan views show flagged shifts.

### Settings to set on live with the import

Per shift row — **the v15 mapping (`migration/shift_mapping.json`) stores rate and coverage as 0 on all 89 rows**, which would fall back to the farm defaults 2.8 mm/h / 62.5 %, so set them explicitly at import: 70/65/56 HA mm/h 2.34, coverage 59; 23 HA mm/h 2.98, coverage 59. Season calendar: one row per section, "Flowering → fruit expansion", 100 %, from 2026-01-01 (what the 2026 tabs use). Scheduler: enabled, auto-run on, run day Saturday, run hour as now.

## Part 2 — "Data entry" sidebar job

User decisions: list + enter in place (no leaving the dashboard); include Reservoir Pumping Record, Irrigation Run Sheets, Sensor readings (read-only), Pump & Block Profiles in addition to the core records.

A new sidebar job **Data entry** (`shell.js` NAV) with one tab per record type. Each tab: a filtered table (shell's TablePager), a **New** button and row click → side panel form inside the dashboard; save via whitelisted API that inserts/updates with normal permissions (no `ignore_permissions`). Shared filters from the sidebar (farm, period) plus per-tab filters:

| Tab | Doctype | Extra filters | Notes |
|---|---|---|---|
| Weather | Weather Reading | — | irrometer rows (child Irrometer Reading) edited inside the panel; **missing days highlighted** in the period |
| Water transfers | Water Transfer | pump, flag | start/stop decimals; controller computes hours/m³/kWh as today; drafts only (it is submittable) |
| Water meters | Water Meter Reading | section, pump, flag | |
| Electricity | Electricity Meter Reading | section, pump | Datetime |
| Valve events | Valve Event | block, valve, source | read + add |
| Run sheets | Irrigation Run Sheet (+ Irrigation Run rows) | section, status | ticks Done/Partial/Skipped as on Today |
| Expected rain | Irrigation Settings `rain_expected` rows | — | monthly table per farm |
| Reservoir pumping | Reservoir Pumping Record | — | retired; for viewing / fixing old entries |
| Sensors | upande_sensors Sensor Reading + logger irrometer rows | sensor, type | read-only; hidden when the doctype is absent |
| Pumps & blocks | Irrigation Pump Profile, Irrigation Block Profile | section, active | |
| Season stages / shifts | Irrigation Season Stage, Scheduler shift rows | section | new in Part 1 |

Approach: one generic view module (`view_entry.js`) driven by a per-doctype config (columns, filters, form fields, read-only flag), plus one server module (`api/entry.py`) for list (filters, paging, missing-day detection) and save. Considered and rejected: embedding Desk forms (iframe / `frappe.ui.form`) — heavy, breaks the shell's look; per-type hand-built views — eleven copies of the same thing.

## Calls made after the builder check (Claude's, correct if wrong)

- **Approved slots are a preview; each morning re-places.** Approval lays the week out so the manager sees it, but the morning run sheet places today's remaining work for each shift: the shift's approved weekly hours minus hours already Done/Partial/Running this week, in its cycle size. A skipped or not-placed cycle therefore rolls to a later day of the same week; nothing carries into next week (the next plan re-measures from weather).
- **Approving or editing mid-week** affects today onward; days already run are never rewritten. An Approved plan can still be edited by a manager (it re-places the rest of the week). No versions: one plan per section per week; `Superseded` is dropped from the status list.
- **Late weather**: the Draft is refreshed every hour from Saturday's run hour until Monday's morning sheet while it has fewer than `min_weather_days` readings and no manual edits; after that only "Generate now" refreshes it.
- **Water transfers tab**: create and edit drafts in the panel, plus a Submit button (and Cancel for submitted ones) for users with those permissions — same rules as Desk.
- 65HA SHIFT 2 and 70HA SHIFT 4 are inactive in the v15 mapping and are imported inactive.

## Out of scope

Endebess shifts (data, not code); pump profiles / real run windows (data); the phone app ([[irrigation-mobile-live-parity]]) — follows later; deploying to live (user deploys; the shift import and settings are a separate step run after deploy with the user's go-ahead).

## Left to the builder

Where planned cycle times are stored before the day runs; exact balance-disagreement thresholds (start with the two rules above); panel form layout per type; test data on webstore-test.localhost (has Lokitela shifts/weather copied from live — confirm). Work in a git worktree (shared checkout rule), commits authored ghost-mann with no Claude co-author line.

## Go-live

1. Deploy `main` and run migrate. Migrate runs the `weekly_planner_schema` patch, adds the new doctypes and fields, and makes Irrigation User read-only on week plans.
2. Import the shifts with `bench --site <live> execute upande_irrigation.migration.import_shifts.run` as a dry run first, and read the report.
3. The dry run on the bench found two v15 data defects. The real run refuses until the user has settled them:
   - (a) `65HA - SHIFT 7` includes block `DAIRY BLK 7 - KL`, which sits under `56HA_SECTION - KL`.
   - (b) `23HA - SHIFT 1` rows point at group warehouses, so 56 of 57 shifts load.
4. Run the real import (`--kwargs "{'dry_run': False}"`) only with the user's go-ahead.
5. Check the Scheduler: enabled, auto-run on, run day Saturday.
6. Generate the current week's plan from the Week plan screen with "Generate now", or via `upande_irrigation.api.weekplan.generate`, then approve it.
7. Set `max_open_shifts` / `default_open_shifts` (default 2) per section on Setup.
8. Irrigation User gets no Link suggestions in Data entry unless the role is given select/read on Farm, Warehouse, Irrigation Pump Profile and Tank And Valve. That is a permissions decision for the user.
9. Endebess has no shifts, so its run sheets say "no shifts set up".

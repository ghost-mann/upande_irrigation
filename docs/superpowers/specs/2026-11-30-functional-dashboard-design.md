# Functional irrigation dashboard — design

Date: 2026-11-30 · Branch `feat/functional-dashboard` · Bench site webstore-test.localhost

## Intent

The people who open `/upande-irrigation` are the farm manager, agronomist, general
manager and CEO. They need to *do* things there, not admire it. Today the page has 11
flat tabs and the real work is split across them (weather entry on one, run sheet on
another, meter logging inside popups of a third). The user: "it needs to be functional,
now it's just offering aesthetics."

Their jobs, in their words:

1. Record and visualise weather data.
2. Know the irrigation schedule block by block.
3. Record water intake (meters) and usage, and see the usage ÷ intake ratio; water and
   electricity meters added later must fit without rework.
4. Know soil water across the many blocks from the irrometers.
5. Schedule and plan irrigation from the water deficit.

## Decisions taken with the user

- **Organise by job, with a "Today" home screen** (option A of the mockup; not the
  block-grid option B).
- **No aesthetics in the new parts**: tables, numbers, buttons that open the real
  form; a chart only where the trend is the point.
- **Use every existing doctype**; nothing is replaced.
- **Keep** the isometric Water flow, the 3D Field Map and Compare (year on year) —
  they move under sections, unchanged.
- **Blocks without an irrometer show blank** — never a computed deficit dressed as a
  reading — with two actions: *Enter reading* (manual) or *Link sensor*.
- **Approach 1: restructure the existing page in place** (same URL, same shell, same
  view contract; new views only where a job has no home).

## Approaches considered

1. **Restructure in place** — chosen. Least new code; kept views keep working.
2. New page beside the old — two dashboards to maintain; only worth it if live users
   needed the old layout during switch-over, and live runs an older build anyway.
3. Desk workspace (number cards + reports) — the kept map/flow/compare can't live in a
   workspace, and "Today" would become loose cards instead of one decision screen.

## Structure

Sidebar, grouped by job (group headings are plain labels):

| Group | Views | Doctypes |
|---|---|---|
| **Today** (default) | `today` — new | Irrigation Block Balance, Irrigation Run Sheet, Weather Reading, Irrometer Reading, Water Transfer, Water/Electricity Meter Reading, Irrigation Pump Profile |
| **Weather** | `weather` (daily entry + charts), `compare` (years) | Weather Reading, Irrigation Expected Rainfall |
| **Soil water** | `soil` — new | Irrometer Reading, Irrigation Block Profile (sensor link), Irrigation Tension Point |
| **Schedule & plan** | `planner` (deficit → run sheet; Today/Week/Blocks/Budget), `now`, `overview` (renamed "Week at a glance") | Irrigation Block Balance, Irrigation Run Sheet / Run / Run Window / Shift Block, Irrigation Block Profile, Age Band, Soil Texture |
| **Water in vs used** | `water` — new (tables), `resources` (renamed "Water & energy charts") | Water Transfer, Water Meter Reading, Electricity Meter Reading, Irrigation Pump Profile |
| **Field** | `map`, `flow`, `control`, `iot` | Tank And Valve, Valve Event, Sensor Readings |
| **Setup** | `setup` — new: links + counts + gaps | Irrigation Settings, Block Profile, Pump Profile, Tank And Valve, Weather Reading, retired Irrigation Planner and Reservoir Pumping Record (history, read-only links) |

### Today (`api/today.py: fetch(farm)`)

- Four numbers: blocks due (depletion ≥ RAW), today's weather (pan ET / rain, or
  "not recorded"), used ÷ intake over the last 7 days, blocks with a soil reading in the
  last 7 days out of all profiled blocks.
- **Due to irrigate** table, sorted by depletion ÷ RAW, blocks at ≥ 80 % of RAW: block,
  section, deficit mm, allowance (RAW) mm, % of allowance, days until due, soil 30 cm
  (value · date · source, or blank), last irrigated, today's run-sheet status. Actions:
  open the plan; enter a soil reading.
- **Needs recording** table: today's Weather Reading per irrigation farm; each active
  pump's last Water Transfer / water / electricity reading older than 1 day; blocks
  linked to a sensor that has been silent > 1 day. Each row has *Enter*, opening the
  existing doctype form (new doc, fields pre-filled).

### Soil water (`api/soil.py`)

- `blocks(farm)`: one row per active Block Profile — block, section, linked sensor,
  latest 30 cm and 60 cm reading with date and source, age of the reading, status
  (Wet/Dry from the Tension Point thresholds via the existing Dry > 40 cb rule).
- `history(block, days)`: that block's readings, newest first.
- `link_sensor(block, dev_eui, name, depth)`: writes the sensor onto the Block Profile.
- `sensors()`: choices for *Link sensor* — upande_sensors `Sensor` records whose type
  mentions irrometer/tension when that app is installed; otherwise distinct devices in
  `Sensor Readings`; the user can also type a DevEUI.
- Manual entry reuses `api.flow.log_irrometer` (refuses when the day has no Weather
  Reading — unchanged rule), now stamping `source = Manual`.

Schema (additive): Irrometer Reading gains `source` (Manual/Sensor, default Manual) and
`sensor` (DevEUI); Irrigation Block Profile gains a *Soil sensor* section
(`irrometer_sensor`, `irrometer_sensor_name`, `irrometer_depth_cm`).

### Water in vs used (`view_water.js`, reads the existing `api.resources.fetch`)

- Period table (day/week/month by range): intake m³ (Water Transfer), used m³ (all
  section meters), reservoir draw m³, **used ÷ intake**, intake kWh, m³ per kWh.
- Per meter table: every Pump Profile (intake and section) with factor, period m³ and
  kWh, last reading, days since, *Enter reading*. A future meter is a new Pump Profile —
  it appears here with no code change.
- Flagged readings table (from the same call).

## Non-goals

- No change to the balance engine, run-sheet generation, valve logic or charts.
- No live deploy, no Node-RED/LNS change (separate decision).
- No restyling of the kept views.

## Calls made while the user was away (review these)

- "Overview" kept, renamed "Week at a glance", under Schedule & plan.
- Due threshold for the Today table: ≥ 80 % of RAW (shows "due" and "due soon").
- "Needs recording" staleness: 1 day for meters/transfers/sensors.
- Setup is a view of links with counts, not new forms.
- Sensor link stored on Block Profile as a DevEUI (Data), not a Link, because
  upande_sensors is not installed on every site.
- The bench bridge (`e2e/irrometer/bridge.py`) stamps `source = Sensor` + DevEUI.

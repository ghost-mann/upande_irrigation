# Upande Irrigation — Water & Energy logging per pump, graph-paper charts

**Date:** 2026-11-27
**Status:** Approach A chosen by the user ("your pick"). Meter layout and chart style confirmed
by the user. Items marked *(my call)* were decided by Claude and are open to correction.

## Intent

Farm staff log water meters, electricity meters, pumping into the reservoir and section water
use, and every entry must belong to one exact place on the farm. Managers then read usage per
section and per pump from charts that are precise like graph paper: real axes with units,
major and minor gridlines, a tick per period, bars for amounts and lines for rates. "Elegant
but functional — right now it looks like it's for aesthetics." (user)

## Today (what this changes)

- **Water & Energy tab** (`public/js/dashboard/view_resources.js`, `api/resources.py`) reads
  Water Meter Reading, Electricity Meter Reading and **Reservoir Pumping Record**. On live all
  three are empty (0 rows). Staff log reservoir pumping in **Water Transfer** (388 rows on
  live, Lokitela Jan–5 Oct, Saboti Jan–14 Oct), which the tab never reads. So the tab is empty
  everywhere.
- Its charts are the small `mkChart` (few gridlines, no axis titles, sparklines, an animated
  river → dam strip). The app already has `charts.graphPaper` (used by Compare and the weather
  explorer): major/minor grid, nice-step y axis, axis titles, a slot per label, bars + lines
  on one plot, target ticks, hover readout.
- Meter readings point at a section by free choice of Warehouse (`irrigation_section`);
  nothing ties a reading to a physical pump or meter. `meters.apply_meter_rules` fills
  `previous_reading` from the last reading of the same section and computes
  `units_used = new − previous`.
- Water Transfer has no controller: `total_hours`, `water_used`, `electricity_used` are typed
  by hand. On Lokitela they disagree with start/stop (07:00–14:00 stored as 6:30). The pond
  water meter counts in 10 m³ and staff store ×10 values.
- **Irrigation Pump Profile** already has `pump_role` (Section pump / Reservoir intake),
  `water_source` (Reservoir / River direct), section, flow m³/h, kWh/h, weekly m³ and kWh
  targets. There are 0 profiles on live and on the test site, so the Water flow view says
  "no Pump Profile" on every section and shows 23 ha as reservoir-fed.

## Physical layout (confirmed by the user)

Per farm: one **main (intake) pump** with its own water meter and electricity meter (river →
reservoir), then **one pump per section**, each with its own water and electricity meter.
Lokitela: 56, 65, 70 ha draw from the reservoir; **23 ha draws from the river directly**.

## Goals

1. Every reading belongs to one pump; section and farm follow from the pump, never typed.
2. Meter arithmetic is done by the app (multiplier, previous reading, hours), the same on the
   form, the API and the Water flow popup.
3. The Water & Energy tab reads the records staff actually use and draws every chart on
   graph paper with labelled axes and units.
4. Bad or missing data is visible, not hidden: gaps stay gaps, outliers are flagged.

## Non-goals

- IoT/automatic meter feeds (LoRa water or energy meters). The model leaves room for them
  (a reading is a reading), but no ingest is built here.
- Deploying to live kaitet-group (live still runs the 28 Sept build; Water flow and valve
  control are undeployed). Deployment is a separate step.
- Cost (KES per kWh) and billing.

## Anti-goals

- A chart that draws "nothing logged" as zero.
- Dual y-axes. Two quantities with different units get two charts on the same x-axis,
  stacked, so the eye reads them against the same dates *(my call)*.
- Silently rewriting the 388 historical Water Transfer values.

## Approaches considered

| | What | Trade-off |
|---|---|---|
| **A (chosen)** | Pump Profile is the anchor. Water/Electricity Meter Reading and Water Transfer link to a pump; section/farm come from it. Reservoir Pumping Record retired. Tab rebuilt on graphPaper. | Staff keep the forms they know, no history lost. Pump Profiles must be set up per farm first. |
| B | New Meter master + one Meter Reading doctype for everything. | Cleanest (meter swaps, rollovers), but replaces Water Transfer: retraining + converting 388 rows. |
| C | Only fix the dashboard (read Water Transfer, redraw). | Fast, but readings stay untied to pumps — not the precision asked for. |

## Design

### 1. Irrigation Pump Profile (the anchor)

New fields:

- `water_meter_multiplier` Float, default 1, reqd — m³ per meter unit (Lokitela intake = 10).
- `electricity_meter_multiplier` Float, default 1, reqd — kWh per meter unit (CT ratio).
- `water_meter_serial`, `electricity_meter_serial` Data, optional — what is printed on the
  meter, so staff can match a meter to a profile.
- `is_active` Check, default 1. Inactive pumps are hidden from pickers but keep their history.

Title shown in pickers: `pump_name` + short section ("Main pump — Lokitela", "23 ha pump").
Existing rules stay (a Section pump needs a section; one Reservoir intake per farm). New rule:
at most one active Section pump per section *(my call; the dashboard's per-section targets
assume one)*.

Changing a multiplier does not recompute old readings: `units_used` is stored per reading
(see 2), so history keeps the multiplier it was logged with.

### 2. Water Meter Reading and Electricity Meter Reading

- New `pump` Link → Irrigation Pump Profile, reqd on new documents (filtered to active pumps
  of the user's farms). `irrigation_section` and a new `farm` field become read-only, fetched
  from the pump. Legacy rows without a pump keep their section.
- `apply_meter_rules`:
  - previous reading = the latest non-cancelled reading **of the same pump** dated on or
    before this one; legacy rows (no pump) keep the current section key.
  - `units_used = (new − previous) × pump multiplier` (water or electricity respectively).
    Store the multiplier used on the row (`multiplier` Float, read-only) so the figure can be
    explained later.
  - Meter went backwards → still an error (unchanged). A meter replacement is logged by
    entering the new meter's first reading as `previous_reading` by hand (already allowed).
- **Plausibility flag** *(my call)*: when the pump has a flow (m³/h) or kWh/h, and the units
  exceed that rate × the hours since the previous reading (cap 24 h/day), the reading saves
  but gets `flag = "Above pump capacity"` and shows a warning. The dashboard lists flagged
  rows. No hard block: the profile's rate may be wrong.
- Date fields: Water is Datetime, Electricity is Date today. Make Electricity Datetime too so
  both meters on one pump can be read at the same moment and paired *(my call)*.

### 3. Water Transfer (main pump → reservoir)

- New `pump` Link → Irrigation Pump Profile, filtered to `pump_role = Reservoir intake` and
  the row's farm; auto-filled when the farm has exactly one intake. `farm` (already a field in
  the app) stays.
- New controller `validate()` (new documents and drafts only; submitted rows are untouched):
  - `total_hours` from `start_time`/`stop_time` (decimal hours of day; stop < start means it
    ran past midnight).
  - `water_used = (stop − start reading) × water multiplier`;
    `electricity_used = (stop − start reading) × electricity multiplier`.
  - start readings default to the previous transfer's stop readings for the same pump.
  - same plausibility flag as meter readings.
- **History:** a patch sets `pump` on existing rows when their farm has exactly one intake
  profile. It does not recompute any value.
- **Data to confirm before trusting Saboti:** Saboti rows read ~1,400 meter units (stored as
  14,000 m³) for 12 h on 138 kWh, i.e. ~100 m³ per kWh against Lokitela's ~1.9. Either the
  Saboti water meter is ×1 (not ×10) or the electricity figure is short. Not auto-fixed; the
  dashboard's flag list will show these rows.

### 4. Reservoir Pumping Record

Retired: removed from the workspace and Records menu, kept as a doctype (0 rows on live).
Reservoir inflow for a day = that day's Water Transfer volume; Reservoir Pumping Record only
when there is no Water Transfer that day; never both (same rule as the Water flow spec).

### 4b. Rules the builder check surfaced *(my calls)*

- **A reading covers the days since the previous one.** Its units are spread evenly over the
  days from the previous reading (exclusive) to this one (inclusive). Days filled this way
  draw as faded bars (graphPaper `bars.faded`) and the hover says "spread over N days". A
  reading taken the day after the previous one books to its own day. Only days before a
  pump's first reading, or after its last, are gaps. Per-section m³/kWh compares the two
  spread series, so water and electricity read on different days still pair.
- **The main pump is logged only through Water Transfer.** The meter-reading pump picker
  lists Section pumps only, so inflow and intake kWh can't be counted twice. In Water flow,
  the main pump popup offers "Log transfer" and section pumps offer "Log meter reading".
- **Rows with no pump still count.** Legacy readings and transfers without a pump count at
  farm level as "Unassigned". For meter readings that have a section, the section is used.
  They are included in "All" totals, in the Balance chart and in coverage. They are hidden
  when a single pump is picked. On the test site, Saboti also gets an intake profile
  (multiplier left at 1 until confirmed), so its transfers link through the patch.
- Water Transfer `total_hours` stays a Time field. Submitted rows are never recomputed.

### 5. Where staff log

- Desk forms (as today), now with the pump picker.
- **Water flow view:** the pump popup gets "Log meter reading" (water + electricity in one
  step, pre-filled pump and previous readings); the main pump popup gets "Log transfer".
  Logging from the drawing is precise by construction *(my call)*.

### 6. Water & Energy tab (rebuild of view_resources.js)

Filters: farm (global), period (global), and a pump picker (All / Main pump / each section
pump). Period ≤ 62 days → one slot per **day**; ≤ 1 year → per **week** (Mon–Sun);
longer → per **month** *(my call)*.

Every chart is `charts.graphPaper` with x title (Date / Week of / Month) and y title with
unit. Missing periods are gaps; a note under the chart names them.

Top: a row of plain figures for the period (no sparklines): reservoir inflow m³, intake kWh,
intake m³/kWh, section water m³, section kWh, flagged readings.

**Reservoir (main pump)** — three charts, same x-axis, stacked:

1. Water pumped in — bars, m³.
2. Electricity — bars, kWh.
3. Efficiency — line, m³ per kWh, with a dashed line at the period median.

**Sections** — for "All": one chart per measure with a line per section (section colours
stay as today):

4. Water applied per section — grouped bars per period, m³, target ticks from the pump's
   weekly target (scaled to the slot length).
5. Electricity per section — grouped bars, kWh, target ticks.
6. Efficiency per section — lines, m³ per kWh.

With one section pump picked, 4–6 become that pump's bars + target ticks and its line.

**Balance** — 7. Reservoir in vs out: bars of inflow (Water Transfer) and a line of the
reservoir-fed sections' total draw, m³ per period. A river-direct section (23 ha) is excluded
and said so in the chart note.

**Readings** — 8. Reading coverage: a table, one row per pump, last water and electricity
reading date, days since, readings in period. 9. Flagged readings table. 10. The raw tables
(transfers, water readings, electricity readings) as today, with pump and multiplier columns.

Removed: the animated river → dam strip, KPI sparklines, "Recent pump sessions" timeline
(duplicates the transfers table), the weekly-targets table (targets show as ticks; the
profile itself is one click away).

`charts.graphPaper` needs: grouped bars (several series per slot) and more than one line —
the line part already supports many; grouped bars are new. `groupedBars` exists separately
and can lend its layout.

### 7. API

`api/resources.fetch(days, farm, pump)` returns per-period series already bucketed
(`granularity`, `labels`, per-pump arrays with `null` for gaps), totals, coverage and flagged
rows. Bucketing moves to Python so the tests cover it *(my call)*.

### 8. Test site setup

On webstore-test.localhost: create Lokitela's five Pump Profiles (main pump ×10 water
multiplier; 23 ha River direct; 56/65/70 ha Reservoir), and copy Water Transfer from live (done
2026-11-27). Flow rates, kWh/h and weekly targets are left blank until the user gives them.

## Tests

- Python: multiplier arithmetic, previous-reading chain per pump (incl. back-dated entry and
  legacy section rows), overnight hours, plausibility flag, intake auto-fill, patch leaves
  values unchanged, `fetch` bucketing (day/week/month, gaps as null, in/out excludes
  river-direct).
- JS: modules parse as ESM (existing test); graphPaper grouped bars render one rect per
  non-null value.
- Browser check as a Farm Manager user (not Administrator) on :8002.

## Left to the builder

Field order and labels on the forms; exact colours within the existing palette; the popup
form layout in Water flow; patch names.

## Open (needs the user)

- Meter multipliers per farm (Lokitela intake = 10 assumed from the sheets; Saboti unknown,
  see 3) and whether any electricity meter has a CT multiplier.
- Pump flow rates, kWh/h and weekly targets per section (needed for target ticks and the
  plausibility flag; charts work without them).

# Water Flow view — design

## Why

Operators have no single picture of how water moves on a farm. The facts are spread across
views and records: river and reservoir pumping, which section pumps are running, which valves
are open, how dry each block is, and what the tensiometers say. The Water Flow view puts all of
it on one isometric map of the farm, and makes that map the place where you act: switch
valves and pumps, log a tensiometer reading, and jump to the records behind any part.

It is the first step towards the planner and scheduler work. That work will show on the
same map what each block needs and why, and will add the user's formulas, in a separate design.

## Approved look (mockup)

`.superpowers/brainstorm/…/content/water-flow-v11.html` (local only, git-excluded) is the
reference for look and behaviour. Copy its visual language, not its code.

- **Isometric farm** on a "Meadow" ground: soft sage, faint contour lines, a few small trees
  in empty ground (never on a block, pad, pipe or reservoir), and the river as a soft teal band
  with a grassy bank.
- App theme throughout (`tokens.css`): Poppins for text, Fraunces for numbers and titles,
  `--water` teal for water, warm off-white cards with 24 px corners, gold (`--trap-500`) for
  manual overrides.
- Minimal, calm motion: slow dashes only along pipes that carry water, a slowly turning
  impeller on running pumps, nothing else. Honour `prefers-reduced-motion`.
- **Layout** (Lokitela): river → **reservoir main pump** → **reservoir** → a trunk main →
  each reservoir-fed **section pump**. A **river-fed section** (23 ha) gets its own pump straight
  off the river. Each section is a ground pad. Its pump is a small pump house at the head
  corner, with a label card above it showing the section name, pump on/off and the number of
  blocks irrigating. From the pump a header main runs down one side, with a lateral per row of
  blocks. Each block is a raised tile coloured by tensiometer state (wet / drying / dry-due /
  no reading). An irrigating block is raised higher and tinted teal. A block with no valve on
  record has a dashed outline.
- Within a section, blocks are grouped by name prefix (MIMA, DAIRY, AIRSTRIP…) in rows of
  at most 6, with the group name beside its first row.
- **Valve** = small post with a disc on the block's lateral (teal when open). **Tensiometer** =
  small stake on the block's back corner, its head coloured by the 30 cm (1 ft) reading.

## Behaviour

### Navigation
- A new sidebar entry **Water flow**, after Valve Control. The shell's farm filter picks the
  farm. With no farm chosen, show the first farm that has Irrigation Block Profiles.
- Section tabs above the canvas: **Whole farm · <each section>**. Choosing a section glides the
  camera to it (about 400 ms ease-out) and fades the other sections to about 35 %. Clicking a
  section's label card does the same.
- Canvas toolbar, spaced out: layer toggles (Valves, Tensiometers, Labels) on the left, and
  **+ / − / Fit** on the right. Wheel zooms around the cursor and dragging pans.
- A compact legend at the bottom-left of the canvas.

### Right panel (three states)
1. **Farm**: blocks irrigating and pumps on; **all valves** bulk actions (Reset all to Auto /
   Open all / Close all); a list of the intake pump and every section (dot, pump on/off, number
   irrigating, number of overrides), each opening its section; farm records.
2. **Section**: pump state and its **Auto / On / Off** switch; the section's valve bulk actions;
   a scrolling list of every valve with **A / Open / Close**; section records.
3. **Block**: valve state and switch (or "no valve on record"); tensiometer 30 cm / 60 cm and
   when it was read; balance (depletion vs RAW from Irrigation Block Balance); today's run;
   block records.

### Popups (click on the map)
- **Pump**: name, source, Running/Stopped, Auto/On/Off, flow, schedule window today; records.
- **Valve**: label, block, open/closed (or "open but no pressure — pump off"), Auto/Open/Close,
  today's schedule, last Valve Event; records.
- **Tensiometer**: 30 cm and 60 cm readings with date, a 7-reading trend at 30 cm against the
  farm's irrigation-point tension, and **Log reading** (an inline form that creates an
  Irrometer Reading); records.
- **Reservoir**: what is known (see Data). Records.

Bulk actions confirm with an in-theme dialog that names the count, e.g. "Force CLOSED 14
valves — 56 ha section?". These are the same semantics as Valve Control.

### Records lists
Each popup and panel lists its linked doctypes. Each row shows the latest entry in one line,
**Open** (the Desk list filtered to that farm / section / valve / block) and **+ Log** (a new
Desk form with those fields pre-filled from the URL query).

| Node | Doctypes (filter) |
|---|---|
| Main pump / reservoir | Reservoir Pumping Record (farm), Water Transfer (farm — see Gaps) |
| Section pump | Water Meter Reading, Electricity Meter Reading (irrigation_section), Irrigation Pump Profile |
| Valve | Valve Event (valve), Tank And Valve |
| Tensiometer | Irrometer Reading (irrigation_block) |
| Block | Irrigation Block Balance, Irrigation Run (via run sheet), Irrigation Block Profile, Irrometer Reading, Valve Event (block) |
| Farm | Reservoir Pumping Record, Water Transfer, Weather Reading, Irrigation Run Sheet, Irrigation Scheduler Run |

## Data

The view makes one call, `upande_irrigation.api.flow.fetch(farm)`, which returns the topology
and the live state together. It polls every 30 s like Valve Control.

- **Sections and blocks**: active Irrigation Block Profiles of the farm, grouped by `section`
  (with area). A block's valve(s) are `Tank And Valve` rows with `asset_type = Valve` and that
  `block`.
- **Valve state**: reuse `api.valves.list_states(farm)` (schedule from today's run sheet, and the
  manual override wins). Writes go through the existing `set_override` / `set_override_bulk`,
  so a change here shows on Valve Control and vice versa and logs a Valve Event.
- **Pumps**: Irrigation Pump Profiles of the farm. `pump_role = Reservoir intake` is the
  main pump. Others are section pumps keyed by `irrigation_section`, with source from
  `water_source` (blank = Reservoir, the same rule as `api/runsheet.pumps`). A section with no
  profile still gets a pump house, drawn grey and labelled "no Pump Profile", fed from the
  reservoir.
  - Scheduled running = a Planned/Running Irrigation Run on today's sheet for that pump's
    section whose window contains now (the same window rule `list_states` uses). The intake is
    scheduled running when now falls inside one of its run windows for today.
  - **New: pump override.** Add `manual_state` (Auto / Forced On / Forced Off),
    `manual_state_set_at` and `manual_state_set_by` to Irrigation Pump Profile, mirroring Tank
    And Valve, plus `api.flow.set_pump_override(pump_profile, state)`. Effective = override if
    set, else scheduled.
  - "Water flowing" to a block = its valve is effectively open **and** its section pump is
    effectively running. Intake state does not gate section pumps, because the reservoir
    buffers.
- **Tensiometers**: latest two Irrometer Readings per block for the 30 cm / 60 cm values and
  date, and the last 7 for the trend. Colour by the 30 cm value against the farm's
  thresholds (Irrigation Settings `tension_points`). If those are unusable: < 20 cb wet,
  20–40 drying, > 40 dry.
- **Balance**: latest Irrigation Block Balance row per block (depletion_mm, raw_mm, date).
- **Run today**: today's Irrigation Run rows per shift, mapped to blocks through Irrigation
  Shift Block (a block may sit in two shifts).
- **Reservoir**: no doctype records a level, so do **not** show a percentage. Show today's
  inflow (Reservoir Pumping Record / Water Transfer volume) and, when known, the current draw
  (sum of running section pumps' flow). The basin is drawn at a neutral fill.
- **Records**: the latest row per linked doctype per node, from one query per doctype for the
  farm, grouped in Python. No per-node queries.

## Gaps and data on the test site

- Water Transfer has no farm field in the app. Live Kaitet has a custom one. Add a proper
  `farm` Link to the doctype. Until a row has it, treat Water Transfer as farm-wide for a
  single-farm site and leave it out of farm-filtered lists otherwise.
- `webstore.localhost` has no Pump Profiles, Irrometer Readings or Valve Events, and only 6 of
  12 blocks in 23 ha have a valve. Seed test data for Lokitela with a dev-only script, not a
  patch: an intake pump (River), a 23 ha pump (River direct), 56/65/70 ha pumps (Reservoir), and
  a fortnight of irrometer readings.

## Goals / non-goals / anti-goals

- **Goals**: see the whole water path and its live state at a glance; control valves and
  pumps from the map with the same safety as Valve Control; reach the underlying records in
  one click.
- **Non-goals (this round)**: Endebess or other farms' bespoke layouts beyond the generic
  per-section layout; planner/scheduler needs and formulas (next design); hardware
  integration for pumps beyond storing the override; a reservoir level gauge.
- **Anti-goals**: busy or flashy visuals (bright colours, lots of motion); a hard-coded
  Lokitela layout that breaks for another farm; a second, divergent valve-override path.

## Constraints

- Plain ES modules and inline SVG, following the `view_*.js` contract (`id`, `label`,
  `pollMs`, `mount`, `refresh`, `unmount`) and the `?v=` asset token. No new runtime
  libraries. Pan and zoom are hand-rolled on the SVG viewBox.
- Must work at the dashboard's normal desktop widths. On narrow screens, stack the panel under
  the canvas.
- Commits go to `main` as the repo's usual author, with no co-author lines and no product
  names in docs.

## Decisions after review

Decided by the user:
- **Who can act**: the same roles that can override valves today (Agriculture Manager,
  System Manager) can switch pumps and log tensiometer readings. `set_pump_override` checks
  those roles itself and saves only the three override fields with `ignore_permissions`, so
  these users still cannot edit a pump's flow, run windows or rest dates. Irrometer Reading
  gets create/read/write for both roles.
- **Pump override is state only**: store `manual_state` / `_set_at` / `_set_by`. No event
  log, and no change to the water balance. Revisit with the planner formulas.

Builder's calls (check these):
- **Tension colours match the existing Weather/Soil views**: four bands on the 30 cm (1 ft)
  reading: < 20 Wet, 20–40 Optimal, 40–60 Drying, > 60 Stressed. These replace the mockup's
  three bands. The trend line's irrigation point is drawn at 40 cb.
- **One Irrometer Reading row holds both depths** (`irrometer_1ft_reading` = 30 cm,
  `irrometer_2ft_reading` = 60 cm). "Latest" means the newest row, and the trend uses the last
  7 rows. Log reading writes one row and sets `status` to Dry when the 1 ft value is > 40, else
  Wet.
- **Reservoir inflow** = the day's Water Transfer volume. Use Reservoir Pumping Record only
  when there is no Water Transfer that day. Never add the two together.
- **Water Transfer `farm`**: add it as a standard Link field, with a patch that deletes the
  site-level Custom Field of the same name. The column and its data stay.

## Left to the builder

The exact iso grid sizes and spacing, tree placement, how layout is computed for an arbitrary
number of sections (keep river-fed sections first, then reservoir-fed by name), the API
payload shape, test structure, and CSS class names.

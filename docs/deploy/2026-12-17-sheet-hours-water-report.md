# Deploy: sheet hours, weekly water report, run-sheet guard — 2026-12-17

Target: Kaitet live (kaitet-group.upande.com). Live runs code from before `dcc7b32`.

## What ships

| Commit | Change |
|---|---|
| `dcc7b32` | A section pump with no run window runs in the Settings default window (before: placed nothing). |
| `57da918` | Hours follow the scheduling sheet: deficit ÷ mm/h × coverage (was ÷ coverage, 2.9× too many hours on 56/65/70 HA). 23 HA shifts import at 100 % coverage. A shift whose week is done no longer reappears as a 0 h "Planned" row. |
| `ea02767` | Weekly water-requirements email (Monday 06:00), Irrigation Settings → Weekly water report, `water_report.preview` / `send_now`, patch that takes over from the live Server Script. |
| `25c2e62` | The hourly job no longer rebuilds the day's run sheet after a cache clear (on live 14–17 Dec the 06:00 sheet was rebuilt at 17:00–23:19 with every cycle "Not placed"). |
| this doc's commit | Report wording: blocks in two shifts are most likely split across two valves. |

## Steps

1. Deploy upande_irrigation `main` on Frappe Cloud.
2. Migrate. Patch `water_report_from_server_script` runs once:
   copies recipients (austin@upande.com) and sender (notifications@karenroses.com) from
   Server Script "Lokitela Water Requirements Weekly" into Irrigation Settings, ticks
   "Send the weekly water report", and disables the Server Script.

## Check after migrate

- Irrigation Settings → Weekly water report: ticked, recipients and sender filled.
- Server Script "Lokitela Water Requirements Weekly": Disabled. Scheduled Job Type for it: stopped.
- Scheduled Job Type `upande_irrigation.api.water_report.send_weekly` exists, cron `0 6 * * 1`.
- `/api/method/upande_irrigation.api.water_report.preview?farm=Lokitela` (as an Agriculture Manager) renders.
- Next morning: `RS-Lokitela-<date>` has Planned rows, and its `generated_at` stays at ~06:00 all day.
- Saturday: the Draft week plans for the following Monday have ~3 h per shift on 56/65/70 HA
  (deficit-dependent), not ~9 h.

## Already done on live (data, 2026-12-17)

- 23 HA shift rows: irrigation_coverage 59 → 100 (9 rows). Backup:
  `~/frappe-v16-bench/backups/irrigation-sheet-hours-2026-12-17/scheduler-before.json`.
- Approved week plans `WP-*-2026-12-14`: rows re-sized to the sheet rule via `save_rows`
  (23/56/65/70 HA = 24.5/46.0/42.9/58.3 h, one cycle per shift). Before/after JSON in the same folder.
- Stop-gap Server Script "Lokitela Water Requirements Weekly" enabled (Mon 06:00, austin@ only)
  until this deploy. Source: `~/frappe-v16-bench/kaitet-water-weekly`.

## Not in this deploy (needs people or facts)

- Live outgoing mail fails (SMTP login refused + Gmail daily cap; ~6k failures since 14 Dec).
  No report or notification goes out until the Email Accounts are fixed.
- No Lokitela run has ever been marked Running/Done/Skipped: operators are not using the run
  sheet, so un-run hours roll forward every day.
- Water meter readings stop at 1 Dec, pond transfers at 30 Nov.
- 9 blocks sit in two consecutive shifts (likely split valves) — confirm with the farm.
- Pump flow still the default 25 m³/h; Saboti and Endebess have no shifts.
- Sheet's 23 HA tab: micro output 70 → 55 L/h from 7 Sep but 2.98 mm/h kept — confirm.
- Known failing tests on main (unchanged by these commits): test_valves shift join,
  test_flow_actions pump override, test_migration_e2e ×3 (site-data dependent).

# Design

## Context

Each review escalation is a need, and the status issue renders one line per need. The release PR lists the same units under "Needs review", with the reasons.

## Decisions

1. **Only the status issue's rendering changes.** The record keeps one escalation per unit, so the run's report still has them all.
2. **The line links the release PR only when that PR holds this run's integration** (`prepare_record.holds_tip`). A PR that was kept with an older tip lists other units. Without such a PR, the line says that no release PR holds them yet. The alternative, naming the units there, adds text about a release that can't be merged yet.

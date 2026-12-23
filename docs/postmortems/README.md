# Postmortems

One file per incident, named `YYYY-MM-DD-<what-failed>.md`. Write one when an
outage was noticed by a person instead of an alert, lasted more than an hour, or
needed a repair that no runbook describes.

Each file covers impact, timeline, cause, detection, repair and follow-up
actions. Describe systems, not people. The repository is public: leave out
credentials, MAC addresses and who was home. Procedures that stay useful belong in
the [runbook](../security-runbook.md); the postmortem links to them.

| Date | Incident | Duration |
| --- | --- | --- |
| 2026-12-23 | [Worker lost its address after a switch update](2026-12-23-worker-lost-dhcp-address.md) | 12 h 30 min |

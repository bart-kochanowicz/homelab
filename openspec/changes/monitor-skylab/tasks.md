# Tasks

Steps marked **[LIVE]** change live infrastructure. They need the owner's approval and run
after the merge.

## 1. Metrics

- [ ] 1.1 Add the job `skylab` to `prometheusSpec.additionalScrapeConfigs` (design, decision 1); add a test in `tests/monitoring/` that reads the job from the rendered Secret and fails without `follow_redirects: false`, the exact lists or a limit; verify once with the pinned Prometheus that a redirect is not followed and that a `node_…:…` name, extra labels and an oversized answer are not stored
- [ ] 1.2 Replace `TargetDown` by a copy without Skylab (decision 3); render the chart a second time with the rule enabled and verify that the copy differs only by that filter, that it fires for another job, and that it stays silent for `skylab`

## 2. Alerts and dashboard

- [ ] 2.1 Add the nine alerts in their own rules file and include it in `validate-monitoring`; verify in `tests/monitoring-rules.test.yaml` that each fires and clears, that while the machine is off only `SkylabDown` stays, apart from the two exceptions in the design, that failed or rejected scrapes do not silence `SkylabTooManySeries`, that extra labels neither silence nor change an alert, that a missing job fires `SkylabDown`, and that a kill in a new slice and one after a restart are reported
- [ ] 2.2 Add `dashboards/skylab.json` to the ConfigMap; verify that the dashboard tests pass and that every metric name is in Skylab's documentation

## 3. Network

- [ ] 3.1 Add the rule `skylab-metrics` to `terraform/unifi/firewall.tf`; extend `admin_reaches_skylab_only_over_ssh` and the test that lists TCP rules from Servers to Home by exactly this rule, and correct their messages; verify that both fail with another port, address or zone

## 4. Documentation and checks

- [ ] 4.1 Update `system/monitoring/README.md` and both UniFi guides, and add the job to the references in the `unifi-reservations` skill; verify that they name the new rule, the exception in `TargetDown`, and the general alerts that a bad answer can raise
- [ ] 4.2 Run `make validate` and the `reviewer` subagent, and resolve the findings
- [ ] 4.3 Archive the change with `openspec-archive-change`; verify with `make check-openspec-archived`

## Workflow follow-up

- Merge after bart-kochanowicz/skylab#68.
- **[LIVE]** Verify that ArgoCD synced `monitoring` and that Prometheus loaded the job.
- **[LIVE]** Review and apply the `unifi` plan: two policies to add for this change, nothing else unexpected. Move them above their denies and verify that a new plan is clean.
- **[LIVE]** After the Skylab side allows the address: the target is up and the sample count is well below the limit.
- **[LIVE]** Stop T3 Code by hand; an email arrives, and another after its recovery. Another Home device gets no answer on TCP `9100`.

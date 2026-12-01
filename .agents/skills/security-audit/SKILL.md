---
name: security-audit
description: Review tracked source and configuration for security defects in the homelab. Use for code, manifest, IaC, or CI security reviews and repository-wide static audits.
---

# Security audit

Review the requested diff, paths, or repository at the current Git revision.
Record the revision and any uncommitted changes in scope. Use read-only
inspection of repository source, checked-in tests, and existing scan results.
Keep live systems, private local inputs, and execution of exploit or
vulnerability reproduction code outside the audit.

## Map the scope

For a focused review, follow the affected code or configuration through its
callers and enforcement points. For a repository-wide audit, keep a checklist
of the surfaces reviewed and deferred. Follow controls across directories
where necessary to understand the effective configuration:

- Trace exposure from UniFi and Cloudflare through Gateway API listeners,
  routes, Services, and Cilium policies.
- Trace workload and operator permissions through service accounts, RBAC,
  Argo CD projects, and deployment configuration.
- Trace credentials and persistent data through SealedSecrets, Terraform
  configuration, CI permissions, backups, and deletion safeguards.
- Trace dependency and deployment inputs through pinned versions, provider
  locks, Helm sources, and workflow permissions.

## Verify findings

For each candidate, identify the lower-trust principal, the input or action it
controls, the intended control, and the affected resource. Trace the path to
the decision point and look for another control that would prevent the
consequence. Check manifests alongside the overlays, policies, and settings
that determine their effective behavior.

Confirm a finding when the reviewed source establishes the boundary violation
and its consequence. If the result depends on a fact outside the reviewed
source, report that fact as an open question. Treat opportunities to add
defense in depth as hardening suggestions.

Before reporting, reread the cited source, look for counterexamples, and
merge findings that share a root cause.

## Report

Lead with confirmed findings, ordered by severity. For each, include the
repository path and line, prerequisites, impact, and the smallest change that
would enforce the intended control. Explain which expected behavior a
regression test should protect.

State the reviewed scope, checks used, deferred surfaces, and open questions.
Give the report in the conversation by default. Write a file only when
requested, using an ignored path or a destination outside the repository.

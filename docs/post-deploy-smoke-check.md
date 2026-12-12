# Post-deploy Smoke Check

Record one outcome: **pass**, **degraded-accepted**, or **blocked**.

```text
Commit:
Target/profile:
Setup run:
App:
Outcome:
Optional degradation accepted:
Operator/date:
```

## Required checks

- [ ] `cost_obs_setup` completed successfully.
- [ ] Databricks App status is `RUNNING`.
- [ ] `/api/health` succeeds.
- [ ] `/api/setup/readiness?refresh=true` is `ready` or `core_ready`.
- [ ] DBU Spend shows non-zero data for a known active period.
- [ ] Warehouse gold build watermark is current.
- [ ] Lakebase sync watermark is current.
- [ ] A normal dashboard request reports Lakebase as its source.
- [ ] Temporarily exercising warehouse-only diagnostic mode returns equivalent
      headline totals, then the deployed setting is restored to `on`.
- [ ] Settings mutations are denied to a viewer and allowed to an app admin.

## Product checks

- [ ] SQL, Apps, Tagging, Users, KPIs, Cloud Costs, and Optimize either render
      data or name a missing optional dependency.
- [ ] Unity Gateway shows AI/ML cost; telemetry is present or clearly
      unavailable.
- [ ] Genie cost reporting renders; Ask Genie works or clearly names its
      space/user-permission dependency.
- [ ] A source-label filter, if configured, shows the selected source and uses
      warehouse unified data.
- [ ] Freshness/source labels are visible and do not claim real-time billing.

## Upgrade checks

- [ ] v1 remains available during validation.
- [ ] Expected app roles, settings, workspace scope, and alerts migrated.
- [ ] Headline totals match v1 for the same dates/workspaces within the accepted
      billing-refresh window.
- [ ] Cutover owner approved v2 before v1 removal.

Optional capability failures may be accepted only when core spend works and the
unavailable state is explicit. Any core-readiness, identity-boundary, or
headline-total failure is blocking.

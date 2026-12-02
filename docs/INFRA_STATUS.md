# Infra deployment and rehearsal status

December 1, 2026, AWS `892954364430` / `us-east-1`, OCI configured lab compartment / `us-ashburn-1`.

The initial Terraform infra deployment succeeded: **10 added, 0 changed, 0 destroyed**. All six subsequent live API health checks passed: Lambda active/configured, endpoint available, endpoint ENIs in use in the expected subnet, flow log active, OCI probe running in the expected availability domain. Bootstrap completion, trusted SSH identity, and private Lambda invocation remain unverified.

The operator then requested an infra undo/redo rehearsal before committing. The infra-only destroy succeeded: **10 destroyed**. Twelve read-only cloud/state checks passed before recreation: Lambda absent, endpoint absent, old ENIs absent, endpoint SG absent, flow log absent/deleted, both log groups absent, OCI VM terminated, boot disk absent/terminated, public management IP released, probe NSG absent, infra state empty, and **net state digest unchanged**.

Recreation succeeded with the same **10 additions, 0 changes, 0 deletions**. All six final live infrastructure checks passed. The new VM, endpoint and ENIs have new resource IDs. Net state remained unchanged, AWS remained available at 500 Mbps/tier 1, and OCI remained provisioned with BGP up. A final Terraform plan reports **no changes**. Network, IAM roles, CLI profiles and local keys are retained.

The operator subsequently logged into the new VM and reported cloud-init `status: done` and `Probe ready`. The one-request private Lambda echo succeeded: `ECHO_VERIFIED`, DNS resolved to the approved private endpoint ENI `10.44.1.153`, and the echoed nonce/payload/hash/function identity matched. A subsequent read-only CloudWatch lookup observed accepted TCP 443 traffic in both directions between the VM and endpoint; see [FLOW_LOGS.md](FLOW_LOGS.md). See [VM_TEST.md](VM_TEST.md) for the exact login/test workflow.

## Evidence

- [Initial plan/apply](../artifacts/20261201T230027Z-infra-teud9iyo/applied.json)
- [Initial safe outputs](../artifacts/20261201T230027Z-infra-teud9iyo/infra-output.json)
- [Initial six live health checks](../artifacts/20261201T230250Z-infra-health.json)
- [Infra-only destroy apply](../artifacts/20261201T230311Z-infra-m3orff7j/applied.json)
- [Rehearsal baseline including boot disk and network digest](../artifacts/20261201T230311Z-infra-m3orff7j/rehearsal-baseline.json)
- [Twelve live teardown checks](../artifacts/20261201T230311Z-infra-m3orff7j/live-deletion-checks.json)
- [Recreation apply](../artifacts/20261201T230714Z-infra-_w61ebch/applied.json)
- [Recreation health checks](../artifacts/20261201T230943Z-infra-health.json)
- [Retained network/new resource-ID checks](../artifacts/20261201T230714Z-infra-_w61ebch/rehearsal-checks.json)
- [Final no-change plan](../artifacts/20261201T231207Z-infra-3z1yop1x/plan.txt)
- [Successful private echo](../artifacts/20261201T231521Z-private-echo.json)

Evidence is kept locally under ignored `artifacts/`; it is not intended for version control. Provider state and binary plans are private lifecycle records. No commit or push was performed.

## Issues resolved during this run

AWS's new account concurrency quota is 5. The operator chose no function reservation (`LAMBDA_RESERVED_CONCURRENCY=-1`) rather than requesting a quota increase. The wrapper checks that total account concurrency is still at most 5 before using this mode. IAM roles and the existing profile were reused without permission changes.

The final no-change rehearsal found and corrected a Lambda ownership guard that compared its ARN with Terraform’s function-name ID. The corrected guard retained the existing function and the final plan was a no-op.

OCI compartment-wide instance inventory repeatedly returned HTTP 503, while reads scoped to the configured availability domain succeeded. The preflight now queries that AD, matching the VM launch placement; it retains bounded transient retries and refuses ambiguous/failed inventory. This does not establish the status of OCI services globally.

## Remaining verification and costs

All 36 local tests pass, including network readiness, resource allowlists, teardown separation, activation-key redaction, temporary HTTP errors, private endpoint address checks and teardown-manifest privacy. Both Terraform configurations are formatted and provider-validated. These checks do not claim full application readiness.

The connectivity driver is implemented and the operator ran it successfully using an existing saved SSH host entry and temporary test-role credentials. Bootstrap completion was reported by the operator. A separate flow-log lookup now corroborates accepted private traffic. Automated per-run flow-log correlation and the billing-report entry point remain outstanding. Complete network teardown has not been rehearsed; infra undo/redo intentionally retains it.

The retained circuit remains subject to its public OCI estimate of $0.2125 per metered hour. Recreated workloads add interface endpoint, compute, disk, logging and usage charges. Rehearsal can consume partial endpoint hours even when instances exist only briefly. Actual billing/discounts/credits remain unverified.


## OCI flow logging added after the rehearsal

On December 1, 2026 (UTC artifact date December 2), Terraform added an OCI Logging group, a capture filter, and an enabled VNIC service flow log: **3 added, 0 changed, 0 destroyed**. Current infra ownership is **13 resources**; the earlier ten-resource teardown/recreation evidence remains historical and does not claim that these new logging resources were live-destroyed. They are included in the Terraform graph, resource allowlist, teardown manifest and absence checker.

The log is `ACTIVE` and enabled for the current probe VNIC. The capture filter is `AVAILABLE`, uses one-in-one sampling for accepted/rejected TCP 443 traffic between the lab subnets in both directions, and excludes other traffic. OCI retention is 30 days; AWS remains three days. All nine current API resource-health checks passed, and a fresh Terraform plan reported no changes.

A fresh one-request echo passed after enablement. The test driver now snapshots both cloud log scopes, endpoint/VM interface IDs and private addresses, and start/finish times. `31_show_flow_logs.sh` supports per-cloud reads, an explicit test or latest report, bounded waiting, and printing the native CLI commands. Accepted-flow success requires normal `ACCEPT` records; combined mode requires a shared TCP five-tuple. Aggregated flows cannot prove a unique Lambda nonce/request ID; application echo evidence remains separate.

Evidence: [OCI logging apply](../artifacts/20261202T002122Z-infra-mqwlwx3c/applied.json), [nine API health checks](../artifacts/20261202T002643Z-infra-health.json), [no-change plan](../artifacts/20261202T002737Z-infra-7kmqzhp8/plan.txt), [fresh echo](../artifacts/20261202T002315Z-private-echo.json), [current two-cloud lookup result](../artifacts/20261202T002315Z-private-echo-flows-both.json). Read the lookup result’s status for observed delivery, distinct from the log resource’s active state. All 39 local tests pass.

See [FLOW_LOGS.md](FLOW_LOGS.md) for the simple two-command workflow and commands for each cloud. Billing reporting remains outstanding. Nothing was committed; the interconnect remains running by request.

Live delivery verification after these additions: both fresh echoes passed and AWS returned accepted forward/return traffic. OCI log metadata, service category, capture filter and the VNIC’s actual private IP were checked, but the OCI searches remained empty during bounded polling, including a wider unfiltered check. OCI record delivery is not yet verified. Re-run the documented read-only lookup later; it does not send more application traffic.

## Enablement-point follow-up

The exact OCI log was checked against the live VM primary VNIC: its API target and capture filter were already correct. A Terraform update added `enablementPointType = "VNIC OCID"` metadata in place, preserving the log OCID. The refreshed console recognizes the type but its enablement point remains blank. This is not a verified capture/delivery fix. No subnet replacement was applied. See [the investigation notes](FLOW_LOGS.md#enablement-point-display-investigation). The reported OCI outage remains a possible, unconfirmed cause of missing records; further capture changes were stopped pending delivery verification.

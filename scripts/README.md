# Numbered script implementation contract

`00_validate_access.sh` implements a limited read-only starter. `10_provision_net.sh` and `50_delete_net.sh` implement the foundation, **OCI-first proposal**, AWS acceptance, and circuit routing phases, with remembered phase and explicit paired-interconnect cleanup; see `../terraform/net/README.md`. `20_provision_infra.sh` and `40_delete_infra.sh` implement saved-plan workload provisioning and teardown in a separate state. `30_test_connectivity.sh` implements strict-host SSH, bootstrap checks, temporary-role handoff and private echo verification; `31_show_flow_logs.sh` reads AWS/OCI flow logs for a saved test, with bounded polling and native-command printing. Only the billing entry point remains unimplemented. The table below is the full intended contract, not a claim of implementation completeness.

| Script | Mutations permitted | Expected result |
|---|---|---|
| `00_validate_access.sh` | None | AuthN/AuthZ and readiness reports; manual permission gaps |
| `10_provision_net.sh` | Terraform net plans/applies only | Paired managed connection, network routes, net output contract |
| `20_provision_infra.sh` | Terraform infra plans/applies only | Lambda, interface endpoint, flow logs, OCI probe VM |
| `30_test_connectivity.sh` | Lambda Invoke and temporary credential sessions; any optional resource change must use Terraform | Private-path echo evidence and categorized failures |
| `31_show_flow_logs.sh` | None | Matching AWS/OCI flow records for a saved echo report |
| `40_delete_infra.sh` | Terraform infra destroy only | Workloads absent; net preserved |
| `50_delete_net.sh` | Terraform net destroy only | Both managed connection sides and lab networking absent |
| `60_check_billing.sh` | None | CLI-derived usage/cost report with freshness and attribution limits |

Common helper code should implement safe dotenv parsing, identity/region guards, credential redaction, shared manifest updates, bounded command execution, Terraform plan/apply wrappers, retries, and consistent result output. Runtime artifacts belong under ignored `artifacts/<run-id>/`; state and plan files belong under ignored `state/`.

All four Terraform apply entry points (`10`, `20`, `40`, `50` with `--apply`) stream Terraform progress and errors to the terminal as complete lines arrive. They also save the same redacted output to an owner-only `apply-<UTC timestamp>.log` in the saved plan's artifact directory; the path is printed before execution. This is implemented in Python with merged stdout/stderr, providing tee behavior while retaining Terraform's failure status. Each attempt gets a separate log. JSON API reads remain buffered for parsing. Success bookkeeping runs only after Terraform exits successfully; failures/timeouts retain the pending plan and state for recovery. The existing 40-minute apply timeout remains. After a partial failure, create and review a fresh plan before retrying. Changes to the wrapper require a fresh plan for future runs; an already-running process continues with its loaded code.

Recommended exit code categories: `0` success; `2` invalid configuration; `3` authentication/target mismatch; `4` denied authorization; `5` required authorization unverified; `6` dependency/provider capability failure; `7` provisioning/teardown failure; `8` connectivity/test failure; `9` billing not ready or unavailable. Define the exact mapping in the implemented runbook. A nonzero billing result must not retroactively label successful resource deletion a failure.

Script-level invocation of `--apply` is explicit action authorization. Before the first live creation, the new project must present its actual Terraform plan and any remaining AuthZ uncertainty to the operator. No script writes IAM grants. Do not require billing access as a prerequisite for teardown.

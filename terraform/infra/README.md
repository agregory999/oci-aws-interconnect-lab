# Infrastructure stack

> Current status: fully torn down; Terraform state is empty and live absence checks passed. Deployment descriptions below describe the earlier successful run. See [teardown verification](../../docs/TEARDOWN_STATUS.md).

This stack is implemented in the separate local `state/infra/terraform.tfstate`. It consumes a validated copy of the completed net output contract; net never depends on infra. The network is deployed and ready. The 10-resource workload deployment, infra-only teardown and recreation succeeded; final live API checks passed and Terraform reports no changes. The operator also ran a successful one-request private Lambda echo. Workload deployment is separate from application connectivity verification.

## Contents

The original ten Terraform resources: Python 3.13 echo Lambda, two log groups with configured retention, one endpoint security group and HTTPS ingress rule, one Lambda interface VPC endpoint in the lab AZ, subnet flow logs, an OCI probe NSG and SSH rule, and one Oracle Linux 10 E4 Flex probe instance with a 50 GB boot disk and ephemeral public management address. The instance owns its boot disk and deletes it on termination. No IAM resources are managed here; the operator's three roles remain external.

The interface endpoint allows only `lambda:InvokeFunction` on the echo function for the precreated test role. Its security group accepts TCP 443 only from the OCI probe subnet. Lambda has no VPC attachment or public Function URL. The probe VM has SSH ingress from the configured operator /32; its subnet's existing egress permits internet bootstrap. Security list and NSG permissions are additive. The `infra` stack never edits the net security list.

Three additional OCI flow-log resources are now in `oci_flow_logs.tf`: a log group, cross-cloud TCP 443 capture filter, and enabled probe-VNIC service log. The current stack therefore has **13 managed resources**. They follow infra teardown/recreation, with 30-day OCI retention and additional logging usage. See [FLOW_LOGS.md](../../docs/FLOW_LOGS.md).

## Commands

```bash
./scripts/20_provision_infra.sh --plan-only
# Review artifacts/<run-id>/plan.txt and plan-summary.json.
./scripts/20_provision_infra.sh --apply
./scripts/20_provision_infra.sh --check
```

Creation checks matching ready net outputs and live AWS available/500 Mbps/tier 1 plus OCI provisioned/BGP up. It checks the configured image, role existence, concurrency quota, and collisions. Plan success cannot establish all future create or PassRole permissions, or OCI capacity. IAM permissions are supplied manually. Any partial apply retains state and identity metadata for recovery.

The wrapper serializes with both net and infra operations, pins providers, rejects network/IAM resource types and implicit replacement/deletion, and applies exactly the reviewed saved plan within one hour. Configuration, inputs, network state and plan digests must still match. A net state update requires a fresh infra plan. The Lambda archive has deterministic contents.

The initially discovered account concurrency quota is **5**. A function reservation of **1** cannot be applied because AWS requires at least 100 unreserved executions. A quota-blocked plan may be reviewed, but apply refuses it. The operator selected `LAMBDA_RESERVED_CONCURRENCY=-1` to use the account's existing cap (the wrapper requires account concurrency at most 5 in that mode), Alternatively, manually obtain a quota increase to support the configured reservation. Zero is rejected because it disables invocation. See [AWS reserved concurrency rules](https://docs.aws.amazon.com/lambda/latest/dg/configuration-concurrency.html).

## Bootstrap and testing

Cloud-init installs Python and a venv, installs the exact SDK dependency versions with SHA-256 wheel hashes from `app/probe/requirements.txt`, and places `probe.py` under `/opt/interconnect`. It writes `/opt/interconnect/bootstrap-complete` only if installation and SDK import succeed. AWS credentials are absent from metadata, user data, Terraform variables, and disk images.

Resource creation does not prove bootstrap or application connectivity. Before SSH, establish the instance host-key fingerprint through a trusted OCI console/console-log path and save an approved known-hosts entry; do not blindly accept `ssh-keyscan` output or disable host-key verification. Verify `cloud-init status --wait` and the bootstrap marker. The operator subsequently logged in, verified cloud-init/marker readiness, and ran the helper successfully; see [VM_TEST.md](../../docs/VM_TEST.md).

The probe accepts temporary test-role credentials on stdin only and targets the endpoint-specific regional Lambda hostname with normal TLS verification. It rejects a public Lambda hostname and DNS addresses outside the expected endpoint ENIs. It validates exact echo payload, nonce, hash, and function identity. The local `30_test_connectivity.sh` driver is implemented; per-test flow-log lookup is implemented in `31_show_flow_logs.sh`; probe success alone is not a completed path-evidence report. Never forward the provisioning user's keys to the VM.

## Cost and cleanup

One interface endpoint incurs one-AZ endpoint-hours and data-processing charges. OCI bills E4 OCPU/memory and its 50 GB boot disk, and Lambda/logging/flow logs can incur usage charges. This is additional to the retained OCI interconnect's $0.2125 per metered hour estimate. Account credits, free allowances, discounts and final bills are not verified. Review [AWS PrivateLink pricing](https://aws.amazon.com/privatelink/pricing/) and the [OCI price list](https://www.oracle.com/cloud/price-list/) before applying. The plan contains no NAT gateway, API Gateway, load balancer, or additional interconnect.

```bash
./scripts/40_delete_infra.sh --plan-only
# Review only infra deletions.
./scripts/40_delete_infra.sh --apply
```

Cleanup reuses retained `state/infra/inputs.json`, so it does not require a healthy or even present net state. It still verifies cloud identities and compartment membership. A manifest of state-owned IDs is saved before apply. Preserve state, inputs and artifacts after partial failures. Destroy leaves the network, IAM roles, SSH keys, image and compartment intact. After destroy, run `python3 scripts/lib/verify_deleted_infra.py artifacts/<destroy-run>/before-destroy-manifest.json` using the printed manifest path. It checks old cloud IDs, boot disk, public IP release, empty infra state and unchanged net state. Delayed billing verification remains separate. For partial deployments without complete outputs, preserve the partial manifest and inspect the recorded IDs directly; do not infer absence from missing fields.

## File map

| File | Responsibility |
|---|---|
| `backend.tf` | Isolated local `state/infra/terraform.tfstate` |
| `versions.tf`, `.terraform.lock.hcl` | Terraform constraint and pinned AWS/OCI dependencies |
| `variables.tf` | Validated profile/identity, network contract, existing role ARNs, sizing, image and SSH public key |
| `main.tf` | The ten AWS/OCI resource definitions, endpoint policy, network readiness preconditions |
| `bootstrap.yaml.tftpl` | Cloud-init code/dependency installation with no AWS credentials |
| `oci_flow_logs.tf` | Primary-VNIC discovery, OCI Logging group, cross-cloud capture filter and service log |
| `outputs.tf` | Safe function/endpoint/ENI/VM/log identifiers and addresses; no application-success claim |
| `../../app/lambda_echo/handler.py` | Deterministic packaged echo handler |
| `../../app/probe/probe.py`, `requirements.txt` | Endpoint/DNS guard, temporary stdin credentials, payload verification, hashed SDK dependencies |
| `../../scripts/lib/infra.py` | Configuration/preflight, saved-plan integrity, build, allowlist, locks, manifests and read-only health |
| `../../scripts/lib/verify_deleted_infra.py` | Live absence verification from a saved teardown manifest |

See [INFRA_STATUS.md](../../docs/INFRA_STATUS.md) for the initial deployment and requested undo/redo evidence. See [AWS_QUICKSTART.md](../../docs/AWS_QUICKSTART.md) for the one-time AWS work versus repeat runs.

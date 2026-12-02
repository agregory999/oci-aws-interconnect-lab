# Reproduce the lab

This is the operational sequence for the implementation, including the manual AWS/OCI setup. Read [NETWORK_STATUS.md](NETWORK_STATUS.md) and [INFRA_STATUS.md](INFRA_STATUS.md) for observed results; the broader design in `PLAN.md` also includes flow-log correlation and billing work that is not yet implemented.

## Local and one-time access setup

Use Terraform 1.7.5, AWS CLI v2, OCI CLI, Python 3, and OpenSSH. The actual Terraform providers are pinned in each root's `versions.tf` and `.terraform.lock.hcl`: AWS 6.74.0, OCI 9.15.0, plus AWSCC 1.111.0 in net only. Python orchestration uses the standard library; the VM probe dependencies are fully pinned with wheel hashes in `app/probe/requirements.txt`.

1. Complete AWS lab account verification, then follow [AWS_QUICKSTART.md](AWS_QUICKSTART.md) and [IAM_SETUP.md](IAM_SETUP.md) once. Reuse profile `interconnect-lab`, `lab-user`, and the three roles for subsequent runs.
2. Configure an existing OCI profile in `~/.oci/config`. `.env` selects it with `OCI_CLI_PROFILE`; tenancy comes from that profile. Set `OCI_COMPARTMENT_OCID`, `OCI_REGION=us-ashburn-1`, an availability domain, the pinned OL10 image OCID, and the E4 Flex shape/sizing. IAM and the compartment remain operator-owned.
3. Copy `.env.example` to `.env` only on initial setup, then `chmod 600 .env`. Populate profile names, expected AWS account, role ARNs, image/AD, SSH public/private key paths, and the operator IPv4 `/32`. AWS provisioning keys stay in the local profile; OCI signing and SSH private keys stay in their existing files. Do not replace an already populated `.env` with the example during a rerun.
4. Run `./scripts/00_validate_access.sh`. This starter deliberately returns nonzero for incomplete authorization evidence. Read its report; it is not a deployment approval or universal permissions simulator. The provisioning wrappers perform additional live checks for their own stage.

The deployed demo uses `LAMBDA_RESERVED_CONCURRENCY=-1`, as explicitly chosen by the operator, because the new AWS account has a total concurrency quota of 5. The infra wrapper checks that cap before allowing no-reservation mode. Do not use reserved concurrency `0`; it disables invocation.

## First network deployment

One Terraform state owns both clouds, with explicit phases. Run each plan and inspect its exact changes before applying. A saved plan expires after one hour and is invalidated by configuration/identity/input changes.

```bash
./scripts/10_provision_net.sh --phase foundation --plan-only
# Expected initial plan: 22 additions.
./scripts/10_provision_net.sh --phase foundation --apply

./scripts/10_provision_net.sh --phase oci-proposal --plan-only
# Expected: one OCI 500 Mbps circuit, foundation unchanged.
./scripts/10_provision_net.sh --phase oci-proposal --apply
```

Copy the activation key from the new OCI circuit's console page. The authorized manual handoff is the only pairing step not performed by Terraform. On macOS, with that key on the clipboard:

```bash
umask 077
pbpaste > state/net/activation-key.txt
chmod 600 state/net/activation-key.txt
```

Do not print, commit, or paste the key into documentation. The wrapper validates its destination account, 500 Mbps capacity and shared circuit identifier. Sensitive state/binary plans can contain it and must remain local and protected.

```bash
./scripts/10_provision_net.sh --phase aws-acceptance --plan-only
# Expected: one AWSCC acceptance; OCI/foundation unchanged.
./scripts/10_provision_net.sh --phase aws-acceptance --apply
```

AWS Cloud Control can return create success while the native connection is `pending` and its billing tier is unset. Do not accept it again or recreate it. State retains the connection ID. Wait for native AWS `available`, 500 Mbps, billing tier 1; OCI `PROVISIONED`, BGP `UP`; and the service-created DRG attachment. Console status can lag. The successful lab pairing reached these states approximately 13 minutes after acceptance started; that observation is not a service SLA.

```bash
./scripts/10_provision_net.sh --phase interconnect --plan-only
# Expected: one attachment-management resource, assigning the existing circuit
# attachment to the prepared route table; no duplicate attachment/circuit.
./scripts/10_provision_net.sh --phase interconnect --apply
./scripts/10_provision_net.sh --plan-only
# Expected: no changes; output network.interconnect_ready=true.
```

A normal rerun remembers the highest attempted/applied phase. Do not request a lower phase to check an existing network. See [AWS_ACCEPTANCE.md](AWS_ACCEPTANCE.md) for paired-interconnect-only cleanup. The circuit is estimated at $0.2125 per metered hour on OCI's public US rate; actual billing/credits remain unverified. AWS tier 1 is observed, while the published 500 Mbps offer remains subject to service terms.

## Workload deployment

```bash
./scripts/20_provision_infra.sh --plan-only
# Expected current initial/recreated plan: 13 additions, no network or IAM resources.
./scripts/20_provision_infra.sh --apply
./scripts/20_provision_infra.sh --check
./scripts/20_provision_infra.sh --plan-only
# Expected after creation: no changes.
```

The resources are the echo Lambda, one-AZ Lambda interface endpoint/security group, two AWS log groups, subnet flow logs, an OL10 probe VM/NSG with its boot disk/public management address, plus an OCI Logging group, VNIC flow log and capture filter. The original ten-resource undo/redo rehearsal occurred before these three OCI logging resources were added. Existing role ARNs are reused. The probe has 1 E4 OCPU, 4 GB memory and a 50 GB boot volume in the configured lab. Endpoint DNS, ENIs and VM addresses appear in the safe `infra` output.

The live check verifies Lambda/endpoint/ENIs/flow logs and the VM's running state. It does not establish cloud-init completion, trusted SSH identity, or private invocation success. Establish the SSH host-key fingerprint through the trusted OCI console before connecting, then verify cloud-init and the bootstrap marker as described in [the infra runbook](../terraform/infra/README.md). The remote probe accepts only temporary test-role credentials on stdin; never send provisioning keys to the VM.

During this run, regional OCI instance inventory returned HTTP 503, but inventory scoped to the configured availability domain succeeded. The wrapper now checks the same AD in which it launches the VM, retries transient read failures at most three times, and refuses to interpret errors as an empty inventory. If the scoped check also fails, preserve state and retry later; do not remove a guard or delete resources manually.

## Log in and run the private echo

Follow [VM_TEST.md](VM_TEST.md) for trusted SSH login and bootstrap checks. From the Mac:

```bash
./scripts/30_test_connectivity.sh --show-login
# Copy the generated SSH command; verify/save the VM host key and log in.
./scripts/30_test_connectivity.sh --check-bootstrap
./scripts/30_test_connectivity.sh --count 1
```

The operator completed the private echo after the redo. A later Terraform apply added OCI VNIC logging; fresh tests record both clouds’ log identifiers and precise test times. Credentials are assumed locally for the dedicated test role and sent over SSH stdin in memory. The private endpoint, echo, nonce/hash and function identity are checked; no provisioning credentials are sent to the VM. Inspect both clouds with `./scripts/31_show_flow_logs.sh --latest --cloud both --wait 600`; see [FLOW_LOGS.md](FLOW_LOGS.md) for separate AWS/OCI commands and native CLI commands.

## Undo and redo only infra

Keep `.env`, profile credentials, all three IAM roles, `state/net/`, and `state/infra/inputs.json`. Workload cleanup does not recreate or modify IAM.

```bash
./scripts/40_delete_infra.sh --plan-only
# Expected with the current full deployment: 13 deletions, no network changes.
./scripts/40_delete_infra.sh --apply
# Use the manifest path printed by destroy:
python3 scripts/lib/verify_deleted_infra.py artifacts/<destroy-run>/before-destroy-manifest.json
# This checks old VM/boot disk/public address, endpoint/ENIs, Lambda,
# logs/security resources, empty infra state and unchanged net state.

./scripts/20_provision_infra.sh --plan-only
# Expected: the same 13 resources, with newly generated IDs/addresses.
./scripts/20_provision_infra.sh --apply
./scripts/20_provision_infra.sh --check
./scripts/20_provision_infra.sh --plan-only
# Expected: no changes.
```

New VM/endpoint/ENI IDs are expected after redo; address pools may reuse an IP. Re-read outputs; do not use old addresses or automatically trust a replacement VM's SSH host key. The Lambda name/ARN can remain the same because they are based on the fixed account/region/name. An unchanged net-state digest plus live connection/route checks corroborates that infra teardown left the network intact.

Do not delete local state to “undo” resources. If apply fails partway, preserve state and artifacts, rerun a fresh plan, and let Terraform reconcile the owned resources. Destroy does not require a ready or present net state: infra retains its validated input contract specifically for cleanup recovery.

## Full lab cleanup and commit preparation

Run these steps in order from the project directory. Save any flow-log evidence first: infra teardown deletes the owned log groups and their records. During an OCI outage, retry a fresh plan when the service recovers; preserve all state and inputs after a partial failure.

1. Plan and remove workloads, including the VM, endpoint, Lambda, and flow logging:

```bash
./scripts/40_delete_infra.sh --plan-only
# Review the saved destroy plan before applying it.
./scripts/40_delete_infra.sh --apply
```

2. Use the exact manifest path printed by that destroy to verify live absence **before changing net**. This checker also verifies the net state is unchanged:

```bash
python3 scripts/lib/verify_deleted_infra.py artifacts/<destroy-run>/before-destroy-manifest.json
```

3. After that check succeeds, plan and remove both interconnect sides and the networks:

```bash
./scripts/50_delete_net.sh --plan-only
# Review the saved destroy plan before applying it.
./scripts/50_delete_net.sh --apply
```

The network wrapper refuses teardown while infra state still owns managed resources. Do not delete state or bypass that guard. Both plan/apply pairs use saved plans that expire after one hour; rerun `--plan-only` after expiry, configuration changes or partial failure.

This removes both interconnect sides and network resources. It does not remove IAM users, policies, roles, access keys, CLI profiles, SSH keys, the compartment, or image. Those may be retained for reuse. Live two-sided network teardown has not yet been rehearsed in this run; verify both cloud inventories after apply. The circuit continues to incur any applicable metering while it is retained between infra rehearsals. Actual resource absence and delayed billing results are separate checks. `30_test_connectivity.sh` now implements the private echo and has run successfully; flow-log correlation remains separate. `60_check_billing.sh` is not implemented yet.

Before committing, run local tests and Terraform formatting/validation, review the actual source diff and documentation, and include both provider lock files. Exclude `.env`, downloaded access-key CSVs, activation keys, private keys, profiles, `.terraform/`, `state/`, `generated/`, and `artifacts/`; these are ignored. Binary plans and state may contain activation keys or sensitive metadata. Keep the ignored state and inputs locally until cleanup and live absence checks are complete; cloning this repository does not recover ownership of running resources. Git has been initialized for the operator's first check-in; no commit, remote, push, or network teardown was performed.

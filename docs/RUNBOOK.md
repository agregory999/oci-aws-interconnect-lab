# OCI–AWS interconnect lab runbook

Run commands from the project directory on your Mac unless marked **on the VM**. Follow the sections in order; an existing ready network can be reused. Results and current findings belong in [Observations](OBSERVATIONS.md); unimplemented work belongs in [TODO](../TODO.md).

## Architecture and ownership

![Oracle interconnect reference architecture](images/oracle-aws-interconnect-architecture.png)

Source: Oracle, [Interconnect for AWS architecture](https://docs.oracle.com/en-us/iaas/Content/multicloud/interconnect-aws.htm), original image retrieved December 1, 2026. Copyright Oracle and/or its affiliates. This reference shows a Transit Gateway; **this lab uses a Virtual Private Gateway**. It provisions one logical 500 Mbps connection over the service-managed physical redundancy.

The private path is OCI VM → VCN → DRG → FastConnect/managed interconnect → AWS Direct Connect gateway → Virtual Private Gateway → VPC → private EC2 receiver or Lambda interface endpoint. OCI public SSH/bootstrap uses a separate management path. AWS receivers have no public IP and no internet default route.

| Stack / local state | Owns | Lifetime |
|---|---|---|
| `net` / `state/net` | VPC/VCN, subnets, gateways, routes, OCI circuit and AWS acceptance | Shared; create first, delete last |
| `mon` / `state/mon` | AWS VPC flow log/group, OCI VCN flow log/group/capture filter, shared CloudWatch dashboard | Create after net; keep across tests |
| `infra` / `state/infra` | Smoke probe VM/NSG, Lambda/function log, private API endpoint/SG | Disposable smoke workload |
| `bandwidth` / `state/bandwidth` | VM pair(s), iperf/SSH/RTT rules, AWS package endpoint and public-key registration | Disposable bandwidth workload |

A full default deployment has 25 net, 6 mon, 8 smoke and 12 single-pair bandwidth managed resources. Counts are a review aid; inspect actual plans. IAM users/roles/policies, profiles, SSH key files, the compartment and selected images remain operator-owned. No script changes IAM.

Infrastructure changes use Terraform saved plans. `--plan-only` creates a plan; inspect it before `--apply`. Plans expire after one hour and source/configuration/state changes invalidate them. Apply output streams to the terminal and an owner-only `apply-<UTC timestamp>.log` beside the saved plan. Preserve state/inputs/artifacts after errors, then generate a fresh plan. Do not run Terraform while a test is active.

## Access and configuration

Install Terraform 1.7.5, AWS CLI v2, OCI CLI, Python 3 and OpenSSH. On macOS AWS CLI can be installed with `brew install awscli`. Retain pinned provider lock files: AWS 6.74.0, OCI 9.15.0; the network also uses its pinned AWS Cloud Control provider.

On first setup:

```sh
cp .env.example .env
chmod 600 .env
```

Edit `.env` locally. Keep it and state/artifacts out of Git. Reuse this file on later deployments.

| Configuration | Set |
|---|---|
| AWS access | `AWS_PROFILE`, `AWS_EXPECTED_ACCOUNT_ID`, `AWS_REGION=us-east-1` |
| OCI access | `OCI_CLI_PROFILE`, `OCI_REGION=us-ashburn-1`, `OCI_COMPARTMENT_OCID` |
| OCI image/placement | OL10 x86 `OCI_IMAGE_OCID`, `OCI_AVAILABILITY_DOMAIN` |
| Management | Matching `SSH_PRIVATE_KEY_PATH` / `SSH_PUBLIC_KEY_PATH`; private key owner-only; `ADMIN_SOURCE_CIDR` your public IPv4 `/32` |
| AWS roles | Existing Lambda execution, test and flow-log role ARNs |
| Lab network | Nonoverlapping default AWS `10.44.0.0/16`, OCI `10.55.0.0/16`, test subnets `.1.0/24` |
| Bandwidth | Leave one pair, host offset 50, `c7i.large`, OCI one OCPU / 4 GB defaults |

OCI tenancy and signing credentials come from the selected existing `~/.oci/config` profile. Leave individual credential fields blank. `OCI_CLI_CONFIG_FILE` can select another file; `OCI_CLI_AUTH=security_token` selects session-token auth. An optional `OCI_EXPECTED_TENANCY_OCID` independently checks the profile tenancy.

```sh
./scripts/00_validate_access.sh --list-oci-profiles
aws sts get-caller-identity --profile interconnect-lab
./scripts/00_validate_access.sh --local-only
./scripts/00_validate_access.sh
```

The starter validator intentionally returns nonzero for authorization checks it cannot prove. Read its report; each provisioning wrapper makes additional checks. A console login alone does not supply CLI credentials. Use your existing AWS profile/session and OCI profile; never put permanent AWS credentials on a VM.

For an available OL10 image, substitute your compartment and AD:

```sh
oci compute image list --profile <oci-profile> --region us-ashburn-1 \
  --compartment-id <compartment-ocid> --operating-system 'Oracle Linux' \
  --operating-system-version 10 --shape VM.Standard.E4.Flex --all \
  --query 'data[].{Name:"display-name",ID:id}'
oci iam availability-domain list --profile <oci-profile>
```

### AWS IAM setup

Use an administrator session in the lab account for this manual one-time setup. For an Organizations-created member account, the usual switch role is `OrganizationAccountAccessRole`; use the member account ID. A root session cannot use Switch Role. An invited account does not automatically get that role.

For the demo, attach `PowerUserAccess` and a custom `InterconnectLabIAM` policy to `lab-user`. Create the latter from [lab-user-iam.json](iam/lab-user-iam.json). These checked-in JSON files target the original demo account; replace account/principal/resource identifiers consistently when using another account. This is broad demo access, not a least-privilege policy. Boundaries, organization controls and explicit denies still apply.

Manually precreate roles using custom trust and inline permissions:

| Role | Trust JSON | Permissions JSON |
|---|---|---|
| `InterconnectLabLambdaExecution` | [lambda trust](iam/lambda-trust.json) | [lambda permissions](iam/lambda-permissions.json) |
| `InterconnectLabTest` | [test trust](iam/test-trust.json) | [test permissions](iam/test-permissions.json) |
| `InterconnectLabFlowLogs` | [flow trust](iam/flow-logs-trust.json) | [flow permissions](iam/flow-logs-permissions.json) |

Use default `/` role paths and put the three ARNs in `.env`. The test trust must name the actual operator. `iam:PassRole` is needed for the Lambda and VPC flow-log service roles. The flow role delivers to `/aws/vpc/<LAB_ID>`; the Lambda role writes `/aws/lambda/<LAMBDA_FUNCTION_NAME>`. Update policies if names change. Terraform creates the groups, not the IAM roles.

For the small new AWS account with a concurrency quota of 5, use `LAMBDA_RESERVED_CONCURRENCY=-1` (no function reservation). A reservation must leave 100 executions unreserved, so reserving one is not possible in that account. The wrapper limits this no-reservation demo mode to an account quota of at most 5.

OCI access needs the configured compartment's networking/compute operations plus log-group/log management, capture filters, metric reads and `read log-content` for searches. Supply missing policies manually if denied; successful provisioning does not prove log-read access or actual delivery.

## Provision net

Skip this section when the retained network is already ready. Net uses one state with sequential OCI-first phases, rather than separate independently owned cloud halves.

```sh
./scripts/10_provision_net.sh --phase foundation --plan-only
./scripts/10_provision_net.sh --phase foundation --apply
./scripts/10_provision_net.sh --phase oci-proposal --plan-only
./scripts/10_provision_net.sh --phase oci-proposal --apply
```

Copy the newly created OCI circuit's activation key in the OCI console. Save the clipboard without printing the key:

```sh
umask 077
pbpaste > state/net/activation-key.txt
chmod 600 state/net/activation-key.txt
./scripts/10_provision_net.sh --phase aws-acceptance --plan-only
./scripts/10_provision_net.sh --phase aws-acceptance --apply
```

Wait for pairing. If routing reports pending, wait and retry its plan; do not make another connection.

```sh
./scripts/10_provision_net.sh --phase interconnect --plan-only
./scripts/10_provision_net.sh --phase interconnect --apply
terraform -chdir=terraform/net output -json network
```

Require `interconnect_ready=true`: matching 500 Mbps/tier 1, AWS available, OCI provisioned/BGP up and routing attached. A full rebuild requires a new activation key. Do not force `foundation` onto a live paired deployment; later normal runs remember the highest phase.

## Provision monitoring

Do this once after net, before either test stack. **When upgrading from the old layout, first finish and verify deletion of the old smoke/bandwidth stacks.** The wrapper refuses legacy ownership rather than adopting/moving resources automatically. Keep net.

```sh
./scripts/15_provision_mon.sh --plan-only
# First deployment: 6 additions, no net changes.
./scripts/15_provision_mon.sh --apply
./scripts/15_provision_mon.sh --check
terraform -chdir=terraform/mon output -json monitoring
```

The configuration is independent of test VM IDs:

- AWS: VPC-wide `ALL` flow records, 60-second maximum aggregation, three-day CloudWatch retention.
- OCI: `flowlogs` category `vcn`, resource equal to the lab VCN, enablement type `VCN`. One enabled INCLUDE/ALL rule, sampling interval **1 of 1 (100%)**, with no protocol/address/port restrictions. Thirty-day retention. This covers existing and future VNICs throughout the VCN, including smoke, bandwidth, SSH and bootstrap traffic.
- Shared CloudWatch dashboard: circuit bitrate and utilization at one-minute periods, plus tagged lab EC2 network/CPU explorer widgets that discover recreated VMs. Explorer network sums are **bytes per minute**, not Mbps: multiply by 8 / 60 / 1,000,000. Tag discovery and metric publication may lag VM creation. Circuit metrics use `AWS/Interconnect`, dimension `InterconnectId`.

100% sampling means all eligible flow records are selected; these are aggregated metadata, not packet payload capture or guaranteed lossless delivery. Configuration health is not delivery evidence. Run fresh traffic and query its window. Broad capture increases logging usage. [Oracle enablement](https://docs.oracle.com/en-us/iaas/Content/Network/Tasks/vcn-flow-logs-enable.htm), [capture-filter sampling](https://docs.oracle.com/en-us/iaas/Content/pl-sql-sdk/doc/core_t.html), [AWS VPC flow logs](https://docs.aws.amazon.com/vpc/latest/userguide/flow-logs.html).

An OCI custom dashboard is listed in [TODO](../TODO.md), not provisioned. Use **Networking → FastConnect → the saved virtual circuit → Metrics**, and the metric collection in the bandwidth script. The pinned OCI 9.15.0 provider was also the latest official release when checked on December 2, 2026, and has no Console Dashboard/Group resource; its Management Dashboard import resource is not a verified substitute for dashboard lifecycle ownership.

## Smoke test

### Create the workload

```sh
./scripts/20_provision_infra.sh --plan-only
# Full smoke workload: 8 additions; mon and net stay unchanged.
./scripts/20_provision_infra.sh --apply
./scripts/20_provision_infra.sh --check
./scripts/30_test_connectivity.sh --show-login
```

Read fresh outputs if needed:

```sh
terraform -chdir=terraform/infra output -json infra
```

Verify the OCI VM host fingerprint through trusted OCI console/boot history or an administrator, then run the printed SSH command from your Mac and accept only the verified key. A key scan alone does not establish identity. Automated commands use strict checking and `state/infra/known_hosts`.

**On the VM**, confirm bootstrap:

```sh
sudo cloud-init status --wait
test -f /opt/interconnect/bootstrap-complete && echo 'Probe ready'
```

Require `status: done` and `Probe ready`. Exit SSH and return to the Mac:

```sh
./scripts/30_test_connectivity.sh --check-bootstrap
./scripts/30_test_connectivity.sh --count 1 --payload-bytes 1024
```

Require `ECHO_VERIFIED` in the saved report. The test assumes the configured test role locally and passes temporary credentials through SSH stdin, without saving them on VM disk. It validates private endpoint DNS/ENIs, TLS, function identity, nonce and payload hash.

### Inspect smoke flow records

```sh
./scripts/31_show_flow_logs.sh --latest --cloud both --wait 600
```

Or use the exact report path printed by the invocation:

```sh
./scripts/31_show_flow_logs.sh --test artifacts/<timestamp>-private-echo.json --cloud both --wait 600
```

Require `MATCHED` for accepted TCP 443 five-tuples on both cloud interfaces. See [flow-log interpretation](#flow-log-interpretation-and-native-commands) if delivery is pending.

### Remove smoke before bandwidth

```sh
./scripts/40_delete_infra.sh --plan-only
# Expect 8 deletions; shared flow logs/dashboard remain in mon.
./scripts/40_delete_infra.sh --apply
```

Run the actual absence-check path printed by destroy:

```sh
python3 scripts/lib/verify_deleted_infra.py artifacts/<smoke-destroy-run>/before-destroy-manifest.json
```

Require every check to pass before changing another stack. Save application logs before deletion; shared network logs survive in mon.

## Bandwidth test

### Create one VM pair

```sh
./scripts/21_provision_bandwidth.sh --plan-only
# Full single pair: 12 additions; no net/mon changes.
./scripts/21_provision_bandwidth.sh --apply
./scripts/21_provision_bandwidth.sh --check
./scripts/32_test_bandwidth.sh --show-login
```

The default private pair is AWS `10.44.1.50` ↔ OCI `10.55.1.50`. AWS uses a retained official AL2023 x86 AMI and `c7i.large`; OCI uses the configured OL10 E4 image. Start with one pair.

Verify host fingerprints through each trusted cloud console path. Run the printed OCI login first, then the printed AWS login **from your Mac**. The latter tunnels through OCI to the private AWS address; the private SSH key stays local and agent forwarding is disabled. Automated commands use `state/bandwidth/known_hosts`.

```sh
./scripts/32_test_bandwidth.sh --check-bootstrap
./scripts/32_test_bandwidth.sh --show-consoles
```

Require both bootstrap markers and the AWS `interconnect-iperf` receiver service to pass. OCI public SSH is restricted to the configured operator `/32`; AWS SSH and TCP 5201 ingress are restricted to paired OCI private addresses. Stateful ICMP echo-request rules permit the [RTT test](#round-trip-latency-test).

AWS has no public IP or NAT gateway. Its S3 gateway endpoint permits access to the AL2023 package repository so cloud-init can install iperf3; it is a package-download path, not an iperf endpoint or traffic path. The iperf stream uses the private cross-cloud connection. This package endpoint belongs to bandwidth and is deleted with it.

### Watch monitoring

Open the CloudWatch dashboard URL printed by `--show-consoles`. In OCI open FastConnect → saved circuit → Metrics, and the instance's attached VNIC metrics. Set one-minute intervals and auto-refresh; use matching UTC or explicitly identified local time windows. Missing metrics are unavailable, not zero.

OCI FastConnect `BitRateSent/Received` Mean is already bits/sec; divide by 1,000,000 for Mbps. For VNIC byte counters, Rate is already bytes/sec: multiply by 8 / 1,000,000; do **not** divide Rate by 60 again. A one-minute byte Sum converts to Mbps with ×8 / 60 / 1,000,000. Utilization is relative to configured 500 Mbps; retain above-100% readings as observed.

### Short check and paced ramp

```sh
./scripts/32_test_bandwidth.sh --streams 8 --target-mbps 400 --seconds 10 --direction forward --cooldown 0
```

Require `COMPLETED`, then:

```sh
./scripts/32_test_bandwidth.sh --streams 8 --target-mbps 400,480,600 --seconds 120 --direction both --cooldown 15
```

Allow about 14–15 minutes. Each aggregate target is divided across all selected streams and pairs; `-b` is per-stream TCP pacing, not a physical-link cap. The script adds five warmup seconds per stage. Forward means OCI → AWS (AWS ingress); reverse means AWS → OCI (AWS egress).

### Collect results and flow records

Open the printed `report.html`. Its directory also contains `manifest.json`, `summary.csv`, per-stage iperf/host samples and `cloud-metrics.json`. HTML includes receiver payload Mbps and sender retransmit counts. A completed runner does not imply every target was achieved. Retransmits are counts, not packet-loss percentages; circuit counters can include overhead and retransmissions.

Use the exact completed run directory printed by the command:

```sh
./scripts/31_show_flow_logs.sh --bandwidth-run artifacts/<bandwidth-run> --cloud both --wait 600
```

This queries TCP 5201 for pair 1 within the saved run window. It does not run traffic. Fresh runs save mon identifiers so logs can be queried after workload deletion. For additional pairs, use `--pair 2` etc. Runs saved before mon support lack this context; rerun rather than invent historical IDs.

If metrics are delayed, query the original saved window again:

```sh
./scripts/32_test_bandwidth.sh --collect-metrics artifacts/<bandwidth-run>
```

To rebuild HTML/CSV locally without traffic or cloud calls:

```sh
./scripts/32_test_bandwidth.sh --render-report artifacts/<bandwidth-run>
```

This leaves the manifest unchanged and refuses a run still marked `RUNNING`.

## Round-trip latency test

With the bandwidth pair deployed, but no bandwidth runner active:

```sh
./scripts/33_test_latency.sh
```

Both VM origins send 60 ICMP probes at one-second intervals concurrently, taking about a minute. The private source address and route are checked. Reports contain average/min/max/mdev RTT, packet loss, raw ping output, timestamps, CSV and HTML. No replies means unavailable RTT and failure; partial loss is explicit. Linux `ping` must be installed; the command checks without installing packages.

Each origin measures the full round trip, not one-way latency. ICMP treatment can differ from TCP. For a loaded measurement, start the updated bandwidth runner and run this in another terminal during an active stage:

```sh
./scripts/33_test_latency.sh --label loaded
```

Compare RTT timestamps against bandwidth stage windows, excluding cooldowns. The label checks whether a bandwidth runner is active at the start, not whether traffic persisted for the whole RTT run. `--count 120` extends the test to about two minutes (maximum 300 probes).

## Flow-log interpretation and native commands

The same mon resources capture smoke TCP 443, bandwidth TCP 5201 and ICMP RTT traffic. The current correlation helper prints matching TCP records for smoke/bandwidth; it does not yet provide ICMP correlation. For either TCP test, `--cloud aws` or `--cloud oci` inspects just that side. Add `--print-commands` to print the populated native AWS/OCI CLI query without executing it:

```sh
./scripts/31_show_flow_logs.sh --test artifacts/<echo-report>.json --cloud aws --print-commands
./scripts/31_show_flow_logs.sh --bandwidth-run artifacts/<bandwidth-run> --cloud oci --print-commands
```

The commands use `aws logs filter-log-events` and `oci logging-search search-logs`. Saved context freezes IPs, interface/log IDs and the invocation/run window; 120 seconds of tolerance covers aggregation/clock approximations. OCI search allows later ingestion while restricting packet capture times to that saved window. Query only fresh traffic sent after logging enablement; logs cannot reconstruct earlier traffic.

| Result | Meaning |
|---|---|
| `MATCHED`, exit 0 | Accepted records with a shared five-tuple found on both sides |
| `PENDING_OR_NOT_OBSERVED`, exit 9 | No matching record within the bounded wait; not proof of rejected/no traffic |
| Exit 6 | Configuration/access/lookup error; no delivery conclusion |

Only `ACCEPT` with `OK` satisfies success. Rejected and `NODATA`/`SKIPDATA` quality records do not. Flow logs aggregate packets and do not carry a Lambda nonce/request ID or prove a specific enforcement/drop point. Publishers batch records and may delay/skip delivery. Record delivery is separate from API configuration health. The old VNIC-scoped OCI attempt had no verified delivered records; VCN-level configuration is a new attempt to verify, not a claimed fix. [OCI record fields](https://docs.oracle.com/en-us/iaas/Content/Logging/Reference/details_for_vcn_flow_logs.htm), [AWS fields and delivery](https://docs.aws.amazon.com/vpc/latest/userguide/flow-log-records.html).

For OCI use Logging → Log Groups → `<LAB_ID>-flow` → `<LAB_ID>-vcn`. AWS uses CloudWatch Logs → `/aws/vpc/<LAB_ID>`. Smoke application logs remain separate under `/aws/lambda/<LAMBDA_FUNCTION_NAME>`.

## Teardown and rebuild

Finish tests, save wanted evidence, then remove test stacks **one at a time**, verifying each before changing the next state. A bandwidth verifier checks that net/smoke/mon states have not changed since its teardown manifest. Monitoring is deliberately retained until both workloads are gone.

### Remove bandwidth, retain monitoring and net

```sh
./scripts/41_delete_bandwidth.sh --plan-only
# Full single pair: 12 deletions.
./scripts/41_delete_bandwidth.sh --apply
python3 scripts/lib/verify_deleted_bandwidth.py artifacts/<bandwidth-destroy-run>/before-apply-manifest.json
```

Use the actual manifest path printed by destroy. The checker verifies VMs/disks/ENIs/IPs, package endpoint, AWS key registration/SG and OCI RTT NSG cleanup. Shared logs/dashboard stay in mon. Old pre-mon manifests still verify deletion of the old bandwidth-owned dashboard. Deleting smoke follows [its removal section](#remove-smoke-before-bandwidth); skip a stack already empty and verified.

### Remove monitoring, then net

Only after both test stacks are gone and verified:

```sh
./scripts/45_delete_mon.sh --plan-only
# Expect 6 deletions; export wanted shared log evidence first.
./scripts/45_delete_mon.sh --apply
```

Run the exact printed absence-check command:

```sh
./scripts/15_provision_mon.sh --verify-deleted artifacts/<mon-destroy-run>/before-apply-manifest.json
```

Require all checks before changing net. Then:

```sh
./scripts/50_delete_net.sh --plan-only
# Full network: 25 deletions.
./scripts/50_delete_net.sh --apply
```

Net refuses deletion while smoke, bandwidth or mon state still owns resources. Terraform removes the AWS acceptance/routing ownership before the OCI initiating circuit according to dependencies; independent objects can delete concurrently. Partner cleanup can take several minutes. Leave a progressing apply running and do not start a second one.

```sh
terraform -chdir=terraform/infra state list
terraform -chdir=terraform/bandwidth state list
terraform -chdir=terraform/mon state list
terraform -chdir=terraform/net state list
```

All should show no managed resources. Independently check AWS for the former interconnect, DXGW/VGW and VPC, and OCI for the former circuit, DRG and VCN using saved IDs. Empty state alone does not prove live absence. Preserve local state until verification completes. IAM/profiles/local SSH keys/compartment/images and saved reports remain reusable.

To rerun tests with net/mon retained, begin at smoke or bandwidth creation with fresh plans and verify new VM host identities. A full rebuild begins at net and needs a new activation key. Retaining net keeps circuit metering; retaining mon keeps logs/storage/dashboard usage. Compute, disks, endpoints, public IPs, transfer and monitoring can also incur charges.

## Billing

For the last 24 hours expanded to covering UTC calendar days:

```sh
./scripts/60_check_billing.sh --hours 24 --granularity daily --group-by both
```

This reports AWS account-wide costs across regions by service and usage type, including reported adjustments. Usage type is not a literal SKU. Costs are delayed/estimated, not a final invoice or real-time meter. OCI billing is not implemented. Billing failure must never block teardown.

Hourly data requires management-account opt-in in Cost Management preferences. If already enabled:

```sh
./scripts/60_check_billing.sh --hours 6 --group-by both
```

Hourly mode ends at the most recent completed UTC hour. There is no silent daily fallback. `--profile <billing-profile>` uses a separate authorized payer profile; `--print-command` prints the native query without calling AWS. Reports are saved to ignored artifacts. Cost Explorer requests and hourly retention can incur charges. [AWS hourly data](https://docs.aws.amazon.com/cost-management/latest/userguide/ce-services-hourly.html), [pricing](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/pricing/).

## Optional test variations and troubleshooting

Keep these separate from the main smoke → bandwidth workflow.

### Unpaced concurrency ramp

```sh
./scripts/32_test_bandwidth.sh --streams 1,2,4,8,16 --seconds 120 --direction both --cooldown 15
```

Allow about 24–25 minutes. No pacing target means unlimited TCP. Compare receiver throughput and retransmits as streams increase. Eight and sixteen are stream counts per pair, not VM counts. Only one bandwidth runner can run; RTT may coexist. Ctrl-C retains completed bandwidth samples; remote timeouts bound traffic.

### Smoke application timing and payload comparison

```sh
./scripts/30_test_connectivity.sh --count 10 --payload-bytes 1024
./scripts/30_test_connectivity.sh --count 10 --payload-bytes 65536
```

Compare median/p95 application round trip and payload goodput. This includes SDK/TLS/service/Lambda work and retries, not isolated network RTT. The first call can include setup/cold start; after-first-call statistics do not guarantee warm execution. Goodput counts original raw payload in both directions, excluding encoding/protocol overhead. These sequential Lambda calls do not measure circuit bandwidth.

### More VM pairs or different sizes

Only after the default single pair works, adjust `BANDWIDTH_PAIR_COUNT` (1–4), `BANDWIDTH_FIRST_HOST`, instance type or OCI OCPU/memory settings in `.env`, then plan/review. Subnets must be `/24`; reserved/in-use host offsets are refused. Default matching host suffixes are `.50`, `.51`, etc. Pacing is aggregate across all selected pairs/streams; `--pair` selects one. EC2 baseline bandwidth depends on instance type, and OCI shape bandwidth depends on size. The script checks the selected EC2 baseline; avoid attributing a plateau to the circuit alone.

OCI cloud-init `user_data` is creation-time configuration and is ignored for existing bandwidth VMs. Current client source is frozen per run, executed in memory, and hashed in the manifest. Package/sampler/service bootstrap changes require explicit bandwidth destroy/recreate; SSH authorized-key changes remain tracked. Replacement plans are refused, not automatically approved.

### Common failures

| Symptom | Action |
|---|---|
| Saved plan missing/stale/changed | Run `--plan-only` again; review before apply |
| Replacement/deletion refused | Inspect named resource and replacement paths; do not bypass the guard |
| Monitoring contract missing/mismatched | Apply/check mon against retained net before workload creation |
| Old monitoring owned by a test state | Finish that old stack's teardown first; no automatic imports/adoption |
| Another operation holds lock | Finish the current apply/test; do not run concurrent mutations |
| Unknown/changed SSH key | Verify the replacement through a trusted console path; never disable host checking |
| Private invocation failed | The wrapper prints a safe failure category; retain it and the test time. A successful retry alone does not identify the original cause |
| SSH timeout | Check fresh management IP, current operator `/32` and Terraform security/routing |
| Bootstrap marker absent | Inspect `sudo cloud-init status --wait` and `/var/log/cloud-init-output.log`; fix bootstrap and rebuild |
| Flow lookup empty | Check mon scope/filter/access, fresh traffic and delivery delay; retain pending evidence |
| OCI API unavailable | Preserve state; retry reads/plans after recovery; never treat failed inventory as empty |
| Partial destroy | Preserve state/inputs, inspect apply log, then fresh plan; never delete state files to claim success |

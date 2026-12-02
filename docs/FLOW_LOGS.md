# Show AWS and OCI flow logs for a test

OCI VNIC flow logging is now Terraform-managed in the `infra` stack. The simple workflow, from the Mac in the project directory, is:

```bash
./scripts/30_test_connectivity.sh --count 1
./scripts/31_show_flow_logs.sh --latest --cloud both --wait 600
```

The first command performs one authenticated private Lambda echo and saves a report. The second queries logs only; it does not send another test request. It polls for up to ten minutes for accepted records on both cloud interfaces with a shared TCP five-tuple (addresses, ports, protocol). Cloud publishers batch records, so delivery can take several minutes. Exit `0` means matching accepted records were found; `9` means pending/not observed within the wait; `6` means a lookup/configuration/access error. Do not interpret an empty result as rejected traffic or a free/no-traffic claim.

## Inspect each side separately

```bash
./scripts/31_show_flow_logs.sh --latest --cloud aws
./scripts/31_show_flow_logs.sh --latest --cloud oci
```

For a specific test, pass its report path instead of `--latest`:

```bash
TEST=artifacts/20261202T002315Z-private-echo.json
./scripts/31_show_flow_logs.sh --test "$TEST" --cloud aws
./scripts/31_show_flow_logs.sh --test "$TEST" --cloud oci
./scripts/31_show_flow_logs.sh --test "$TEST" --cloud both --wait 600
```

Artifact timestamps use UTC; this example was run on December 1 in New York. `--latest` selects the newest saved echo report when the command starts. An explicit path prevents another test from changing the intended lookup.

The report freezes start/finish timestamps, VM private IP/VNIC, endpoint private IPs/ENIs, account/compartment/regions, AWS log group and OCI log IDs. Lookup uses a 120-second capture-window tolerance for aggregation/clock approximations. The OCI ingestion search extends through the lookup time to allow delayed delivery, while packet capture times remain restricted to the saved test window. Reports from before OCI logging was enabled cannot acquire historical OCI entries; run a fresh test. Older reports without flow context are rejected with an instruction to rerun the test.

Example output shape:

```text
Accepted records: {"aws": 2, "oci": 2}
AWS: 10.55.1.119:<ephemeral-port> -> 10.44.1.153:443 TCP ACCEPT OK
OCI: 10.55.1.119:<ephemeral-port> -> 10.44.1.153:443 TCP ACCEPT OK
MATCHED; evidence: artifacts/<test>-private-echo-flows-both.json
```

Flow logs aggregate packets, rather than recording Lambda nonces/request IDs. Interface IDs, matching five-tuples and the test window corroborate the private path; closely spaced traffic can share an aggregation window. The original echo's nonce/hash/request ID remains separate application evidence. `REJECT` and `NODATA`/`SKIPDATA` records cannot satisfy accepted-flow success.

## Native AWS and OCI CLI commands

To display the exact native command for either cloud, populated from the chosen test report and configured profiles, without issuing a cloud request:

```bash
./scripts/31_show_flow_logs.sh --test "$TEST" --cloud aws --print-commands
./scripts/31_show_flow_logs.sh --test "$TEST" --cloud oci --print-commands
```

Copy and run the printed `aws ... logs filter-log-events` or `oci ... logging-search search-logs` command. These contain identifiers/query terms, never credentials. Native AWS results include raw records; the helper additionally validates the endpoint ENI, TCP 443 tuple and capture-time bounds. Native commands are generated at lookup time; regenerate the OCI command later if its ingestion time-end was generated before records arrived.

The AWS command uses this service and options:

```bash
aws --profile interconnect-lab --region us-east-1 logs filter-log-events \
  --log-group-name /aws/vpc/oci-aws-interconnect-lab \
  --start-time <test-start-minus-120-seconds-in-milliseconds> \
  --end-time <test-finish-plus-120-seconds-in-milliseconds> \
  --filter-pattern '"10.55.1.119"'
```

The OCI command uses `oci logging-search search-logs`, the configured OCI profile and Ashburn region, with `--time-start`, `--time-end`, and a query scoped to `compartmentOCID/logGroupOCID/logOCID`. Its `where` clause selects the VM/endpoint address pair, protocol 6, source/destination port 443 and the test's packet timestamps. Use `--print-commands` to avoid manually composing the long OCIDs or guessing field names. [OCI CLI search reference](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/logging-search/search-logs.html).

## OCI configuration and console

The `terraform/infra/oci_flow_logs.tf` file owns three additional objects:

- `oci_logging_log_group.flow`: `oci-aws-interconnect-lab-flow` in compartment `admin`.
- `oci_core_capture_filter.flow`: `FLOWLOG`, enabled include rules for TCP 443 between the lab subnets in both directions, accepted/rejected traffic, sampling interval 1 (one in one), followed by exclusion of other traffic.
- `oci_logging_log.probe_flow`: enabled service log, category `vnic`, on the probe's primary VNIC, with 30-day retention.

A data source discovers the VM's attached primary VNIC, so recreation gets the new VNIC automatically. No agent, AWS key, VM restart, security rule or route change is required. Current infra has 13 managed resources; the earlier ten-resource undo/redo rehearsal predates these logging additions. The log depends on the VNIC, log group and filter, so Terraform destroys it before those dependencies. Owned logs are deleted with infra; save evidence before teardown. The updated absence checker also checks the OCI log group/filter.

In the OCI console select **Ashburn → Observability & Management → Logging → Log Groups**, compartment **admin**, group **oci-aws-interconnect-lab-flow**, then log **oci-aws-interconnect-lab-probe-vnic**. Search fields include `data.sourceAddress`, `data.destinationAddress`, ports, `data.action`, and `data.status`. [Oracle flow-log fields](https://docs.oracle.com/en-us/iaas/Content/Logging/Reference/details_for_vcn_flow_logs.htm).

The operator needs networking/capture-filter access, management of log groups/objects, and `read log-content` for searches. If denied, the operator supplies the missing policy manually; the scripts never grant IAM access. OCI logging adds ingestion/storage usage; account allowances and final billing remain unverified. AWS retains its existing three-day flow-log policy, while this OCI log is configured for 30 days.

## Live verification of OCI enablement

**Current delivery verification:** AWS accepted records were observed for both fresh tests. OCI’s log is active and correctly scoped, but both the invocation-window search and a wider unfiltered search were empty during the bounded live checks. Two-cloud record delivery is therefore still unverified; the lookup correctly reports pending rather than `MATCHED`.

Terraform applied **3 additions, 0 changes, 0 deletions**; the existing VM, AWS endpoint and net state were retained. OCI returned `ACTIVE`, enabled, category `vnic`, on the expected VNIC with the expected capture filter. All nine infrastructure health checks passed. Fresh one-request echoes succeeded after enablement (`artifacts/20261202T002315Z-private-echo.json`) and after several minutes of warm-up (`artifacts/20261202T003120Z-private-echo.json`). Log delivery verification is recorded separately in that test's `-flows-both.json` evidence file; inspect its `status` rather than inferring delivery from log resource state.

Sources: [Oracle enablement and capture filters](https://docs.oracle.com/en-us/iaas/Content/Network/Tasks/vcn-flow-logs-enable.htm), [AWS fields/delivery timing](https://docs.aws.amazon.com/vpc/latest/userguide/flow-log-records.html).

## Enablement-point display investigation

For log `ocid1.log.oc1.iad.amaaaaaaic2wo2qa4in7jf2lalhpugs4mvovesionbhy7332ame637xw5seq`, the API `configuration.source.resource` was already the live primary VNIC for `10.55.1.119`; its capture filter also matched Terraform. The console list resolved the probe name, while the details page showed an empty enablement point.

Terraform added only `parameters.enablementPointType = "VNIC OCID"` to the existing log, preserving its OCID, VNIC target and filter. The refreshed console recognizes this type, but still shows no enablement point. This metadata change is **not a verified delivery fix**. An earlier candidate value `Vnic` was unrecognized and was superseded. No subnet fallback or log replacement was applied.

OCI delivery remains unverified. The operator reported an ongoing OCI outage; that is a possible explanation, not an established cause. Retain the capture configuration and run a fresh echo and bounded lookup after service recovery using the commands above. An active log or recognized type alone does not establish delivery.

## Earlier AWS-only check

Flow log `fl-04dd5f24a5944b223` is active with successful delivery to CloudWatch Logs in `us-east-1`. Its log group is `/aws/vpc/oci-aws-interconnect-lab`. It captures all traffic for the endpoint subnet, with a maximum aggregation interval of 60 seconds and three-day log retention.

## Console

1. Open AWS CloudWatch in **US East (N. Virginia)**, account `892954364430`.
2. Choose **Logs → Log groups → `/aws/vpc/oci-aws-interconnect-lab`**.
3. Choose **Search all log streams**, set a time range covering your test, and enter this filter:

```text
"10.55.1.119" "10.44.1.153"
```

These are the recreated OCI VM and endpoint ENI private addresses. Both directions match this filter. The current endpoint interface is `eni-005a68ac8ce2474eb`. Refresh IDs/IPs from Terraform outputs and the endpoint ENIs after any recreation.

## CLI from the Mac

```bash
aws logs filter-log-events \
  --profile interconnect-lab \
  --region us-east-1 \
  --log-group-name /aws/vpc/oci-aws-interconnect-lab \
  --filter-pattern '"10.55.1.119" "10.44.1.153"' \
  --limit 20 \
  --query 'events[].message' \
  --output text
```

Check the delivery configuration separately:

```bash
aws ec2 describe-flow-logs \
  --profile interconnect-lab \
  --region us-east-1 \
  --flow-log-ids fl-04dd5f24a5944b223 \
  --query 'FlowLogs[].{Status:FlowLogStatus,Delivery:DeliverLogsStatus,Error:DeliverLogsErrorMessage,Group:LogGroupName}'
```

Expected delivery is `ACTIVE` / `SUCCESS`. A delivery error is separate from a traffic `REJECT` record.

## Observed results

The read-only check found these records for the current endpoint:

```text
2 892954364430 eni-005a68ac8ce2474eb 10.55.1.119 10.44.1.153 54692 443 6 19 6286 1796166956 1796167022 ACCEPT OK
2 892954364430 eni-005a68ac8ce2474eb 10.44.1.153 10.55.1.119 443 54692 6 17 7699 1796166956 1796167022 ACCEPT OK
```

The first is OCI VM → endpoint TCP 443; the second is the return direction. `6` is TCP, `ACCEPT` means traffic was accepted, and `OK` means logging normally. The fields are:

```text
version account interface srcaddr dstaddr srcport dstport protocol packets bytes start end action log-status
```

Evidence: [flow-log check](../artifacts/20261201T231521Z-flow-log-check.json), [successful private echo](../artifacts/20261201T231521Z-private-echo.json). The original echo report correctly says flow logs had not yet been collected; this later observation is separate evidence. Matching addresses/port and accepted traffic corroborate the private path. Aggregated flow records do not identify a unique Lambda request ID or expose the encrypted application payload.

Flow logs are delayed and aggregate packets. AWS typically delivers CloudWatch records about five minutes after capture, with best-effort delays possible. `NODATA` means no traffic in that interval; `SKIPDATA` means some records were skipped. See [AWS flow-log fields and delivery timing](https://docs.aws.amazon.com/vpc/latest/userguide/flow-log-records.html).

For application logs, inspect `/aws/lambda/oci-interconnect-echo` and search for the request ID from the echo report (`94de6c58-e56c-4802-87fa-56ce55580619` for the first successful test). Those are Lambda execution logs, distinct from network flow logs.

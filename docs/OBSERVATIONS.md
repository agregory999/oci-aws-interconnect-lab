# Lab observations and representative results

These are **representative results from the completed 400/480/600 Mbps paced bandwidth test and idle RTT test**, not service benchmarks or guaranteed performance. The configured connection capacity is **500 Mbps**. The tables preserve the measured results; explanations of limits or enforcement remain unconfirmed. Sender retransmits are counts, not packet-loss percentages.

## Representative paced bandwidth results — December 2, 2026

Source: [paced HTML report](../artifacts/20261202T152640Z-bandwidth-run-u_lin9m3/report.html), with `manifest.json`, stage JSON and `summary.csv` in the same directory. This completed run covered **15:26:40–15:40:59 UTC** (10:26:40–10:40:59 EST), with no runner errors. It used one VM pair, eight TCP streams, 120 measured seconds plus five warmup seconds per stage, and 15-second cooldowns. The aggregate payload targets were 400, 480 and 600 Mbps, divided across the eight streams.

| Direction | Aggregate target Mbps | Receiver Mbps | Sender retransmits |
|---|---:|---:|---:|
| OCI → AWS (Ingress) | 400 | 399.99 | 13 |
| OCI → AWS (Ingress) | 480 | 479.96 | 15 |
| OCI → AWS (Ingress) | 600 | 567.81 | 48,299 |
| AWS → OCI (Egress) | 400 | 400.00 | 198 |
| AWS → OCI (Egress) | 480 | 433.04 | 112,317 |
| AWS → OCI (Egress) | 600 | 536.13 | 167,644 |

**Interpretation:** 400 Mbps tracked the target in both directions with relatively few retransmits. At 480 Mbps, OCI → AWS still tracked its target with few retransmits, while AWS → OCI reached only 433.04 Mbps and retransmits increased sharply. At 600 Mbps, both directions missed the target and showed many retransmits. This supports using 400 Mbps as the demonstrated low-retransmit baseline for this setup; it does not establish a precise loss threshold or its cause. `COMPLETED` means the runner finished successfully, not that every stage met its rate target.

The run used AWS `c7i.large` and OCI E4 Flex with one OCPU and 4 GB RAM. The paced stage records iperf 3.21. All ten saved cloud metric query statuses were `DATA`. The dashboard capture below provides visual evidence for the above-100% utilization observation.

### AWS dashboard capture for the paced ramp

![AWS dashboard showing the representative 400/480/600 Mbps paced ramp, EC2 network and CPU metrics, and Shared Interconnect bitrate and utilization](images/bandwidth-observations/representative-paced-aws.png)

Operator-supplied capture: `representative-paced-aws.png`, dashboard `oci-aws-interconnect-lab-bandwidth`, December 2, 2026, **10:20–10:50 local time**. Interpreting the local display as EST gives **15:20–15:50 UTC**, encompassing run `20261202T152640Z-bandwidth-run-u_lin9m3`. This is the paced aggregate-rate ramp, with eight streams held constant.

- The green EC2 inbound and blue circuit ingress traces cover OCI → AWS first; the red EC2 outbound and orange circuit egress traces cover AWS → OCI afterward. The changes and cooldown dips align with the six saved stage windows.
- The ingress peak near **10:32 EST** falls within the 600 Mbps target stage (10:31:27–10:33:32 EST, including warmup). The circuit charts reach approximately **584 Mbps** and **117% utilization**; the displayed upper axis labels are 584.2M bits/sec and 116.85%. The reverse 600 Mbps stage spans 10:38:36–10:40:41 EST and also rises above 100% utilization. These are visual readings, not exact tooltip datapoints.
- EC2 CPU stays below approximately **8%** on the displayed chart. This is an aggregate VM view and does not by itself rule out a per-core or network limit.
- Circuit/interface counters and receiver payload throughput measure different traffic. The screenshot complements the retransmit counts in the table; it does not identify the enforcement point or prove where packets were dropped. Utilization above 100% is retained as reported, without implying guaranteed capacity above the configured 500 Mbps.

The screenshot does not expose the circuit ID or widget period/statistic controls; use the saved manifest and raw metric responses for exact identity and interval comparisons.

## Representative idle RTT results — December 2, 2026

Source: [RTT HTML report](../artifacts/20261202T162925Z-rtt-pvh7e9ss/report.html), with `report.json`, `summary.csv` and raw endpoint results in the same directory. The test completed **16:29:25–16:30:25 UTC** (11:29:25–11:30:25 EST), labelled `idle`, with no bandwidth runner active at its start. Each origin sent 60 ICMP probes at one-second intervals between `10.55.1.50` (OCI) and `10.44.1.50` (AWS).

| Origin / full round-trip path | Replies / sent | Loss | Minimum ms | Average ms | Maximum ms | mdev ms |
|---|---:|---:|---:|---:|---:|---:|
| OCI → AWS → OCI | 60 / 60 | 0% | 1.000 | 1.066 | 1.138 | 0.024 |
| AWS → OCI → AWS | 60 / 60 | 0% | 0.995 | 1.081 | 1.136 | 0.031 |

These representative idle measurements show about **1.07–1.08 ms average RTT** with no lost probes. Each row measures the complete round trip, not one-way latency. This run occurred after the bandwidth test and does not establish latency under load or explain its retransmits. For a concurrent loaded measurement, follow [RTT testing](RUNBOOK.md#round-trip-latency-test) and correlate its timestamps with an active bandwidth stage.

The linked HTML reports and raw artifacts are local, ignored files and are not included in a normal Git checkout. The tables and findings here preserve the representative results in the project documentation. The representative paced AWS screenshot above is included. Additional evidence work is tracked in [TODO](../TODO.md).

## Findings and limits

- **400 Mbps:** both directions tracked the target with relatively few retransmits.
- **480 Mbps:** OCI → AWS tracked the target; AWS → OCI fell to 433.04 Mbps with sharply higher retransmits.
- **600 Mbps:** both directions missed the target and showed many retransmits.
- **Idle RTT:** averages were 1.066 ms from OCI and 1.081 ms from AWS, with all 60 probes received at each origin.
- **Cloud charts:** the AWS screenshot showed utilization above 100% of configured capacity. The cause, enforcement point and counter measurement boundaries are unconfirmed.

These individual runs do not establish repeatability, a precise loss threshold, latency under load, guaranteed bursting, a physical-link size or the location of packet drops. Follow the [runbook](RUNBOOK.md) to reproduce tests; proposed follow-up work belongs in [TODO](../TODO.md).

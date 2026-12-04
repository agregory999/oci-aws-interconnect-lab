# OCI–AWS managed interconnect lab

Create a private 500 Mbps OCI–AWS connection, test a private Lambda echo, then compare paced iperf3 bandwidth and round-trip latency between small VMs. Terraform separates shared `net` and `mon` from disposable smoke (`infra`) and bandwidth workloads. IAM is supplied manually.

Follow the runbook in order. When net is already ready, start with monitoring; retain both shared stacks across test rebuilds.

| Step | Runbook section |
|---|---|
| Understand ownership | [Architecture and state](docs/RUNBOOK.md#architecture-and-ownership) |
| Prepare profiles, image, keys and IAM | [Access and configuration](docs/RUNBOOK.md#access-and-configuration) |
| Create/pair the connection | [Provision net](docs/RUNBOOK.md#provision-net) |
| Enable shared logging/dashboard | [Provision monitoring](docs/RUNBOOK.md#provision-monitoring) |
| Run and remove the Lambda smoke workload | [Smoke test](docs/RUNBOOK.md#smoke-test) |
| Create VMs, log in and run the paced ramp | [Bandwidth test](docs/RUNBOOK.md#bandwidth-test) |
| Measure idle or loaded RTT | [Round-trip latency](docs/RUNBOOK.md#round-trip-latency-test) |
| Print logs for an invocation or bandwidth window | [Flow logs](docs/RUNBOOK.md#flow-log-interpretation-and-native-commands) |
| Remove workloads → monitoring → net | [Teardown and rebuild](docs/RUNBOOK.md#teardown-and-rebuild) |
| Inspect delayed account costs | [Billing](docs/RUNBOOK.md#billing) |
| Try unpaced ramps or diagnose a failure | [Variations and troubleshooting](docs/RUNBOOK.md#optional-test-variations-and-troubleshooting) |

[Representative observations and screenshots](docs/OBSERVATIONS.md) preserve measured results and their limits. [TODO.md](TODO.md) holds unimplemented work, including the OCI custom dashboard. Run artifacts, credentials and local state are ignored by Git. Apply commands stream progress and retain logs; review each saved plan before applying it.

![OCI and AWS side by side](docs/images/SidebySide_OCI_AWS.png)

# OCI–AWS managed interconnect lab

Terraform lab with separate network and workload stacks. The lab was deployed, tested with a successful private Lambda echo, and fully torn down. **Current status: both Terraform states are empty; 29 final state/live-inventory checks passed.** Both interconnect sides, workloads, logs and networks are absent or terminated. IAM and local profiles/keys remain for reuse. OCI flow-log delivery was not verified before teardown; AWS records were observed. Actual final billing remains unverified. See [teardown verification](docs/TEARDOWN_STATUS.md).

Start with the complete [reproduction runbook](docs/REPRODUCE.md), [AWS quickstart](docs/AWS_QUICKSTART.md), and [manual IAM setup](docs/IAM_SETUP.md). See [network status](docs/NETWORK_STATUS.md) and [infra status](docs/INFRA_STATUS.md) for observed evidence. Use [VM login and private invocation](docs/VM_TEST.md) for the next interactive steps.

See the [network architecture and lab traffic path](docs/NETWORK_DIAGRAM.md) for Oracle's physical-connectivity diagram and how it maps to this lab.

![Oracle reference: redundant interconnect between AWS and OCI](docs/images/oracle-aws-interconnect-architecture.png)

Oracle reference image; [source and lab-specific differences](docs/NETWORK_DIAGRAM.md#managed-interconnect-overview). This lab uses an AWS Virtual Private Gateway in place of the pictured Transit Gateway.

When finished, follow [full cleanup in order](docs/REPRODUCE.md#full-lab-cleanup-and-commit-preparation): destroy infra with `40_delete_infra.sh`, verify its live absence, then destroy networking/interconnect with `50_delete_net.sh`. IAM users, roles, policies and keys remain available for reuse. Keep local Terraform state until cleanup is verified.

The intended result is a private Lambda echo invocation from an OCI VM through Oracle Interconnect for AWS. Provision and destroy resources only with Terraform. Keep network and workload infrastructure in separate Terraform states. Use AWS and OCI CLIs for access validation, discovery, diagnostics, inventory, and billing reads. The operator grants IAM permissions manually.

## Start

1. Open this project directory and read [docs/REPRODUCE.md](docs/REPRODUCE.md).
2. Read `PLAN.md`, particularly the Terraform pairing feasibility check and authorization limitations.
3. Copy `.env.example` to `.env`, restrict it to the local user, and populate it locally. Do not paste keys into chat.
4. Run `./scripts/00_validate_access.sh`, update the missing local settings, and rerun. The starter always reports incomplete authorization; it cannot approve a live apply. Use the reproduction runbook for the implemented steps; `START_HERE.md` preserves the original implementation brief.

## Intended workflow

```text
00_validate_access
10_provision_net
20_provision_infra
30_test_connectivity
40_delete_infra
50_delete_net
60_check_billing
```

The first phase validates authentication and checks authorization to the extent cloud APIs permit. It must report unknown permissions honestly. It never grants permissions. A successful read-only check or Terraform plan cannot prove that every later create/delete action will be authorized.

## Contents

For manual AWS permissions and role setup, see [docs/IAM_SETUP.md](docs/IAM_SETUP.md) and its JSON files under `docs/iam/`.

| File or folder | Purpose |
|---|---|
| `PLAN.md` | Architecture, script contracts, state ownership, milestones, and acceptance criteria |
| `START_HERE.md` | First prompt for the new Codex project |
| `.env.example` | Local configuration and authentication inputs |
| `.gitignore` | Exclude credentials, Terraform state/plans, and local evidence |
| `docs/access-matrix.csv` | Permission families and evidence expectations for manual IAM setup |
| `docs/SOURCES.md` | Primary documentation and remaining implementation checks |
| `scripts/README.md` | Common operational conventions for the numbered scripts |
| `terraform/net/README.md` | Network stack ownership and pairing requirements |
| `terraform/infra/README.md` | Infrastructure stack ownership and dependency contract |

## Cost expectation

Use the eligible local AWS 500 Mbps free interconnect and the matching OCI circuit. OCI bills 500 Mbps at its 1 Gbps rate. OCI lab spend is acceptable to the operator, but all resources still need explicit lifecycle management. AWS interface endpoint, logging, Lambda, and billing API charges can remain. Account age is not evidence of free-tier eligibility; verify the current offer for the actual account and connection.

Retaining the network between infra rehearsals retains circuit metering. Fully remove net when finished. `50_delete_net` removes the managed connection; the planned `60_check_billing` entry point is not implemented yet.

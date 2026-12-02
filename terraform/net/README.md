# Network stack

> Current status: fully torn down; Terraform state is empty and live absence checks passed. Deployment descriptions below describe the earlier successful run. See [teardown verification](../../docs/TEARDOWN_STATUS.md).

The `net` Terraform state owns both sides of the network and interconnect. It is deployed: AWS connection available at 500 Mbps / billing tier 1, OCI provisioned / BGP up, final attachment routing applied, and prefixes verified both ways. `network.interconnect_ready=true`. See [live evidence](../../docs/NETWORK_STATUS.md) and the complete [reproduction sequence](../../docs/REPRODUCE.md).

## Files and ownership

See [the network diagram and lab traffic path](../../docs/NETWORK_DIAGRAM.md) for the vendor physical-connectivity overview and this configuration's VGW-based topology.

| File | Responsibility |
|---|---|
| `backend.tf` | Local state at `state/net/terraform.tfstate` |
| `versions.tf`, `.terraform.lock.hcl` | Terraform version constraint and pinned AWS 6.74.0, AWSCC 1.111.0, OCI 9.15.0 dependencies |
| `providers.tf` | Named-profile authentication, expected AWS account restriction, tags, phase flags |
| `variables.tf` | Account/tenancy/compartment, regions, CIDRs, SSH source, phase and private activation-key path |
| `aws.tf` | VPC, private subnet, route table/association, VGW/attachment, OCI route, DXGW/VGW association: nine objects |
| `oci.tf` | VCN/subnet, DRG/VCN attachment, management IGW/routes/security list, separate route-import distributions/tables: thirteen objects |
| `interconnect.tf` | OCI managed circuit proposal, AWSCC acceptance, and management of the service-created OCI circuit attachment's route table |
| `outputs.tf` | Safe network IDs/CIDRs and actual connection status, bandwidth/tier, readiness contract consumed by infra |

The complete state has 25 managed objects. It creates no IAM grants, VM, Lambda, VPC endpoint, NAT gateway or separately allocated public IP. The AWS subnet has no internet default route. OCI management/bootstrap uses its internet gateway; AWS-bound CIDRs use the DRG. Management SSH ingress is limited to the configured operator `/32`.

The circuit itself creates its OCI DRG attachment through the managed service. `oci_core_drg_attachment_management` assigns routing settings to that existing attachment; it does not create a duplicate physical/logical connection. Its pinned Delete method relinquishes management without deleting the service-owned attachment. The circuit owns the attachment lifecycle.

## Phases and commands

| Phase | Expected additions from the preceding phase |
|---|---|
| `foundation` | 22 base networking objects |
| `oci-proposal` | One private 500 Mbps OCI virtual circuit |
| `aws-acceptance` | One AWSCC interconnect acceptance attached to the lab DXGW |
| `interconnect` | One routing-management object for the automatically created OCI attachment |

```bash
./scripts/10_provision_net.sh --phase <phase> --plan-only
# Review artifacts/<run-id>/plan.txt and plan-summary.json.
./scripts/10_provision_net.sh --phase <phase> --apply
```

Follow [REPRODUCE.md](../../docs/REPRODUCE.md) in order for a new network. The operator manually copies the OCI activation key into owner-only `state/net/activation-key.txt` before AWS acceptance. The wrapper validates account/circuit/capacity and the native AWS proposal metadata before creation. It reads the consumed proposal by owned connection ID on later runs. Keys are redacted from human/JSON reports; sensitive state and binary plans remain private.

AWS Cloud Control can return create success while native AWS is still pending and billing tier is unset. Pending/requested is an intermediate result only. Available requires reported tier 1; routing advancement requires available/500 Mbps/tier 1 and an attached OCI circuit attachment. Final output readiness also requires OCI provisioned/BGP up and the managed attachment attached. Read-only route checks corroborate learned AWS/OCI prefixes; output readiness does not prove application packet delivery.

Normal reruns remember the highest attempted/applied phase:

```bash
./scripts/10_provision_net.sh --plan-only
```

The required `net_phase` variable has no default. Do not force a lower phase to inspect a live network. Implicit downgrades/replacements are rejected. The wrapper checks identities, compartment ancestry, CIDR collisions, resource-type allowlists and phase-specific mutations; each later phase must preserve its dependencies. Initialization uses the pinned lock file. The exact saved plan must be under one hour old and have matching identities/configuration/digests. Local operation locks serialize net and infra, alongside Terraform's backend lock. Failure preserves ownership/state for reconciliation.

The wrapper requires existing named AWS/OCI profiles, expected regions/account and `~/.oci/config`. The standalone validator can read alternate OCI config paths, but the pinned Terraform wrapper deliberately restricts configuration to the provider-supported named-profile path. Credentials are never copied into resource variables. A successful plan does not prove future mutation permissions, capacity or final billing.

## Cleanup

For paired-interconnect-only removal, preserving the foundation:

```bash
./scripts/10_provision_net.sh --phase foundation --remove-interconnect --plan-only
./scripts/10_provision_net.sh --phase foundation --remove-interconnect --apply
```

After AWS acceptance, OCI-only removal is refused. The OCI-only `--remove-oci-proposal` mode applies only before AWS acceptance. Explicit Terraform dependencies remove routing management/AWS acceptance before the OCI initiating resource. Partner deletion can cause eventual-consistency/peer-disappearance effects; use refreshed Terraform plans and retained state for recovery.

For full network removal after infra has been removed:

```bash
./scripts/50_delete_net.sh --plan-only
./scripts/50_delete_net.sh --apply
```

Full teardown refuses while infra state owns managed resources. Full two-sided network teardown has not yet been live-rehearsed; verify both cloud inventories after apply and keep lifecycle evidence for later billing checks. Empty state alone is not evidence of a final zero bill.

## Cost

Empty foundation networking was estimated at $0/hour. The retained OCI 500 Mbps circuit is billed at the public US 1 Gbps rate, budgeted at **$0.2125 per metered port-hour**. AWS reports local billing tier 1 and 500 Mbps; the published free offer is subject to customer/region/provider eligibility and service terms. Actual usage, discounts, credits and final bills are unverified. The estimate excludes infra resources, endpoint-hours, request/logging usage and unrelated account activity. See [source evidence and terms](../../docs/AWS_ACCEPTANCE.md).

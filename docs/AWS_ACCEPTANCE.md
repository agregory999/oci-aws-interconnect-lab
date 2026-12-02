# Terraform AWS acceptance and circuit routing

The operator authorized AWS acceptance on December 1, 2026. Acceptance and circuit routing are now applied: AWS `available`, 500 Mbps, tier 1; OCI `PROVISIONED`, BGP `UP`; learned prefixes verified in both directions and a final Terraform plan reports no changes. See [NETWORK_STATUS.md](NETWORK_STATUS.md) for evidence. The existing OCI proposal and manually copied private key are used; no second proposal or alternate bandwidth is created.

## Stages

```bash
./scripts/10_provision_net.sh --phase aws-acceptance --plan-only
# Review the saved plan and cost/target metadata.
./scripts/10_provision_net.sh --phase aws-acceptance --apply
```

This phase adds only `awscc_interconnect_connection.acceptance[0]`. Its activation key is read from owner-only `state/net/activation-key.txt`, marked sensitive in Terraform, and omitted/redacted from outputs and reports. The wrapper checks the key's account/circuit/capacity metadata and uses AWS `DescribeConnectionProposal` to verify provider OCI, location Ashburn, and 500 Mbps before acceptance. The CLI check uses a private temporary request file, deleted immediately afterward. A consumed key is not sent to the proposal API again once AWS acceptance is recorded in state; subsequent checks use the owned connection ID.

AWS acceptance depends explicitly on the OCI initiating resource and the existing local DXGW/VGW association. Terraform therefore removes the AWS connection before its OCI dependency on teardown. Runtime postconditions require the AWS ARN to match the lab account/region/provider and require reported bandwidth `500Mbps`. AWS Cloud Control can finish creation while the native connection is still `pending` with billing tier unset. Pending/requested with tier unset or `1` is accepted only as an intermediate result; an available connection must report billing tier `1`, and routing cannot advance until that condition holds. Any mismatch stops progression while preserving state for recovery.

The automatically created OCI virtual-circuit DRG attachment does not exist while the proposal is pending. Wait for service provisioning and that attachment before routing management:

```bash
./scripts/10_provision_net.sh --phase interconnect --plan-only
# Review the one routing-management resource addition.
./scripts/10_provision_net.sh --phase interconnect --apply
```

This phase adds `oci_core_drg_attachment_management.interconnect[0]` to assign the existing circuit attachment to the prepared route table that imports VCN routes. It updates routing through Terraform; it does not create a duplicate attachment. The pinned provider's Delete method is a no-op: removing this management resource relinquishes Terraform's settings ownership, while the circuit's lifecycle owns the service attachment.

Read-only checks must confirm AWS `available`, matching shared connection ID, 500 Mbps, tier 1, the expected DXGW, OCI `PROVISIONED` and BGP `UP`, and the intended attachment route table. Then rerun a Terraform plan for no unexpected changes. `network.interconnect_ready` is true only in the final routing phase when the reported status conditions pass. These are network control-plane checks; successful VM-to-Lambda application traffic remains a later test.

## Phase retention and cleanup

The wrapper remembers the highest attempted/applied phase and also inspects state, protecting against accidental downgrades. A normal `--plan-only` retains accepted resources. After acceptance, OCI-only removal is refused.

To remove the paired interconnect while preserving the foundation:

```bash
./scripts/10_provision_net.sh --phase foundation --remove-interconnect --plan-only
# Review deletion of only circuit, AWS acceptance, and routing management.
./scripts/10_provision_net.sh --phase foundation --remove-interconnect --apply
```

For complete networking teardown, after workloads are removed, use `50_delete_net.sh --plan-only` followed by `--apply`. Partner deletion can automatically remove its peer; retain state and use a refreshed Terraform plan to recover from eventual-consistency/peer-disappearance errors. Do not delete through the CLI or manually remove state as the normal workflow. Both cloud inventories must confirm absence before claiming cleanup complete. Cleanup planning is distinct from live teardown verification.

## Cost and source evidence

The OCI circuit's public US estimate remains **$0.2125 per metered hour**, about **$5.10 per metered day**. AWS's published offer covers one local Tier 1 500 Mbps connection per customer/region/generally available provider, subject to service terms. The wrapper rejects a new acceptance if another nondeleted 500 Mbps connection exists in the target environment; this does not establish organization-wide/customer-wide eligibility or a final bill. The actual tier is verified after acceptance; no zero-bill claim is made. Workloads, endpoints, logging, and other account activity are excluded from this network-only estimate.

Sources: [AWS acceptance API](https://docs.aws.amazon.com/interconnect/latest/api/API_AcceptConnectionProposal.html), [read-only proposal inspection](https://docs.aws.amazon.com/interconnect/latest/api/API_DescribeConnectionProposal.html), [AWS local/free-tier rules](https://docs.aws.amazon.com/interconnect/latest/userguide/interconnect-pricing.html), [OCI charging sources](OCI_PROPOSAL.md), [pinned attachment-management implementation](https://github.com/oracle/terraform-provider-oci/blob/v9.15.0/internal/service/core/core_drg_attachment_management_resource.go).

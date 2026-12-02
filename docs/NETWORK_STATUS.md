# Network status

Deployed December 1, 2026, in AWS account `892954364430` / `us-east-1` and the configured OCI compartment / `us-ashburn-1`.

**Interconnect accepted, provisioned, and BGP up. Final attachment routing applied through Terraform.**

AWS connection `mcc-tzqbzvy0` is `available`, reports `500Mbps` and local billing tier `1`, and attaches to the expected lab DXGW. OCI reports `PROVISIONED` with BGP `UP`; the shared circuit identifiers match. Terraform now manages the service-created OCI circuit attachment's route-table assignment. The network output reports `interconnect_ready=true`.

There are 25 Terraform-managed network resources: 22 foundation objects, one OCI circuit, one AWS acceptance, and one attachment-routing management resource. The latter updates the existing service-created attachment; it does not create a duplicate attachment. All foundation resources were retained.

AWS Cloud Control initially returned create success while the native connection remained `pending`, with billing tier unset. The first apply stopped on an overly early tier postcondition after recording the created connection in state. The guard now accepts pending/requested only as an intermediate state, and requires tier 1 once available. A fresh plan recovered the recorded resource without recreation. The completed poll subsequently confirmed both sides up.

Evidence: [final routing apply](../artifacts/20261201T225326Z-net-qqiytnzs/applied.json), [network outputs](../artifacts/20261201T225326Z-net-qqiytnzs/network-output.json), [completed provisioning check](../artifacts/20261201T223738Z-net-uk9ylta2/provisioning-health.json), [nine live health/route checks](../artifacts/20261201T225326Z-net-qqiytnzs/live-ready-checks.json), [final no-change plan](../artifacts/20261201T225513Z-net-zwkt1195/plan.txt). The activation key remains private and absent from reports. See [AWS_ACCEPTANCE.md](AWS_ACCEPTANCE.md) for phase commands and cleanup.

## Foundation deployment history

Terraform applied **22 additions, 0 changes, 0 deletions** using the saved plan reviewed before creation. This includes nine AWS objects and thirteen OCI objects: isolated networks/subnets, logical gateways, attachments/associations, routing/security objects, and OCI DRG route-import configuration. No IAM grants were changed, and no compute, Lambda, VPC endpoint, NAT gateway, public-IP allocation, or managed circuit was created.

## Verification

- All 16 local tests passed, including account mismatch, plan integrity/expiry, configuration changes, resource-type restrictions, CIDR overlap, and credential/environment handling.
- Fifteen read-only post-apply checks passed against live AWS/OCI APIs. They checked network/subnet availability, AWS VGW attachment and DXGW association, configured cross-cloud CIDR routes, the absence of an AWS default internet route, OCI VCN/DRG attachment, and SSH ingress limited to the operator /32.
- A fresh Terraform plan returned **No changes. Your infrastructure matches the configuration.**

These are foundation configuration checks, not proof of cross-cloud packet delivery. At that earlier foundation-only stage, `network.interconnect_ready` was `false`; it is now `true` after acceptance and routing.

## Local evidence

- [Applied-plan metadata and resource IDs](../artifacts/20261201T215435Z-net-xtxlzwm9/applied.json)
- [Network output contract](../artifacts/20261201T215435Z-net-xtxlzwm9/network-output.json)
- [Live read-check results](../artifacts/20261201T215435Z-net-xtxlzwm9/post-apply-checks.json)
- [Post-apply no-change plan](../artifacts/20261201T215741Z-net-i3mc0nr1/plan.txt)

Evidence files and Terraform state are deliberately ignored by version control. Preserve `state/net/` and these artifacts locally.

## Operations and remaining work

Rerun `./scripts/10_provision_net.sh --plan-only` to check the remembered network phase. It makes read-only discovery/plan requests and should show no changes while the configuration matches live resources. See [the network runbook](../terraform/net/README.md) for saved-plan application and cleanup commands. Cleanup code is implemented but has not been live-executed for this deployment.

The foundation-only estimate was **$0/hour**. The newly created OCI circuit is budgeted at the public US 1 Gbps rate of **$0.2125 per metered port-hour**, because the 500 Mbps shape is billed at that rate. Actual pending-state metering, discounts/credits, and bill totals have not been verified. See the current price sources in [OCI_PROPOSAL.md](OCI_PROPOSAL.md); no zero-bill claim is made.

The network is now ready for the separate infra stack. The operator-authorized manual handoff replaces automatic key retrieval for this run; the [historical fully automatic pairing gaps](INTERCONNECT_FEASIBILITY.md) remain documented. The infra stack is implemented and requires live-ready matching network outputs before deployment; see [its runbook](../terraform/infra/README.md).

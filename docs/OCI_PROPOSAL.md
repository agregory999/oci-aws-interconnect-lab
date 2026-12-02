# OCI-first interconnect proposal and manual key handoff

The operator authorized an OCI-first Terraform proposal on December 1, 2026, followed by manual retrieval of its activation key from the OCI console. This is an intentional change from requiring automatic key retrieval before creation. All resource creation and deletion remains Terraform-owned in the existing `net` state.

**Live result:** the OCI-only plan was applied successfully: one circuit added, no existing resources changed/deleted. The provider returned `PENDING_PROVIDER` after two seconds, with BGP `DOWN`. Ten live checks passed; a normal rerun showed no changes, and a circuit-only removal plan preserved all foundation resources. The copied key has already been validated and saved privately to `state/net/activation-key.txt`. AWS acceptance and final routing have since completed, with AWS available/tier 1 and OCI BGP up. Use [paired cleanup](AWS_ACCEPTANCE.md) for the current accepted connection; OCI-only cleanup below applies only before acceptance. See [NETWORK_STATUS.md](NETWORK_STATUS.md) for evidence.

## Create the OCI proposal

```bash
./scripts/10_provision_net.sh --phase oci-proposal --plan-only
# Review the saved plan and plan-summary.json.
./scripts/10_provision_net.sh --phase oci-proposal --apply
```

The phase discovers the exact `aws` / `OCI AWS Interconnect` private Layer 3 service and validates its `500 Mbps` shape. It creates one `oci_core_virtual_circuit.aws[0]` attached to the existing lab DRG, addressed to AWS account `892954364430` in `us-east-1`. The expected result is API state `PENDING_PROVIDER` (shown as pending partner in the console) with BGP down until AWS acceptance. The provider's create waiter supports that state.

The existing 22 foundation resources must remain unchanged. The wrapper rejects any foundation mutation or AWS connection resource in this phase. It repeats account, tenancy/compartment, inventory, and AWS environment availability checks before saving/applying a plan. A successful plan is not proof of create permission or service quota availability.

Creation records safe circuit identifiers and phase/status outputs. `network.interconnect_ready` stays `false`. The future circuit-side DRG attachment must be assigned the prepared `oci_drg_from_interconnect_table_id` during the acceptance/health phase; no forwarding/BGP success is claimed for this proposal.

## Cost reviewed before creation

Oracle's interconnect documentation bills `500M` at the `1G` rate. The November 1, 2026 public US price list gives **$0.2125 per port-hour** for FastConnect 1 Gbps, SKU **B88325**: about **$5.10 per 24 metered hours**, excluding tax, credits, discounts, and other services.

The precise start of billing for this managed pending proposal is not verified; do not infer a zero charge from its pending state. Oracle's generic FastConnect FAQ describes metering for provider virtual circuits at provisioning, but this assessment does not independently establish how every managed-interconnect pending state is metered. Treat the public hourly rate as the budget estimate and remove an unused proposal through Terraform.

This step does not accept/create the customer-side AWS connection through Terraform, create a VM, allocate public addresses, or create a Lambda endpoint. AWS eligibility/tier and final connection status remain checks for the AWS acceptance phase.

Sources: [interconnect workflow and bandwidth charging](https://docs.oracle.com/en-us/iaas/Content/multicloud/interconnect-aws.htm), [current US public price list, page 69](https://www.oracle.com/asean/a/ocom/docs/corporate/pricing/oracle-paas-and-iaas-global-price-list.pdf#page=69), [FastConnect billing FAQ](https://www.oracle.com/cloud/networking/fastconnect/faq/).

## Copy the key without putting it in chat

1. In the OCI console, select **US East (Ashburn)** and the configured lab compartment.
2. Open **Networking → Customer connectivity → FastConnect**.
3. Open **`oci-aws-interconnect-lab-aws-interconnect`**.
4. Select **Copy activation key** in the details-page banner.
5. Save the clipboard to an ignored, owner-readable local file, for example on this Mac:

```bash
umask 077
pbpaste > state/net/activation-key.txt
chmod 600 state/net/activation-key.txt
```

Tell the agent that the file is ready; do not paste its contents into chat. AWS acceptance will use Terraform after reviewing that separate plan. Do not accept the connection manually in AWS, as that would create an object outside the intended Terraform lifecycle.

Terraform state and binary plans can contain a provider-returned key even though it is not an output. Keep `state/` and `artifacts/` private and ignored. Human plan/error output and JSON reports are redacted for key fields; no key is copied into tracked files or the network output contract. Avoid enabling Terraform/provider debug logging for this workflow.

## Remembered phase and cleanup

Before AWS acceptance, after a proposal is attempted, the wrapper remembers `oci-proposal`; a normal `--plan-only` rerun retains it. It also inspects state, so a missing/stale phase marker cannot cause an existing circuit to be dropped accidentally. Explicitly selecting `foundation` will stop unless circuit removal is requested.

Only **before AWS acceptance**, remove the OCI-only proposal while preserving the foundation:

```bash
./scripts/10_provision_net.sh --phase foundation --remove-oci-proposal --plan-only
# Confirm only oci_core_virtual_circuit.aws[0] is deleted.
./scripts/10_provision_net.sh --phase foundation --remove-oci-proposal --apply
```

To remove the entire network stack after workloads are absent:

```bash
./scripts/50_delete_net.sh --plan-only
./scripts/50_delete_net.sh --apply
```

Use saved plans, preserve state, and verify the circuit is terminated after deletion. Circuit removal stops its ongoing resource lifecycle; disabling BGP or deleting a route does not. Neither cleanup path has been live-executed for this proposal. If creation partially fails, keep the state and recorded phase, inspect the resource, and generate a fresh Terraform recovery plan. Do not create/delete a replacement through the CLI or discard the saved resource ID.

# Historical Terraform interconnect feasibility assessment

**Subsequent operator decision:** on December 1, 2026, the operator authorized creating the OCI proposal with Terraform and manually copying its activation key for a separate Terraform AWS acceptance. The [manual handoff](OCI_PROPOSAL.md) removes automatic key retrieval as a prerequisite for creating the OCI side. Historical evidence gaps below remain applicable to fully automatic pairing, not a prohibition on this explicitly authorized proposal phase.

**Subsequent live evidence:** Terraform has now created that OCI proposal successfully and returned at `PENDING_PROVIDER` with BGP `DOWN`. The copied console key was validated against the matching circuit/account/capacity and stored privately. Terraform AWS acceptance has now returned successfully through Cloud Control while the native connection was initially `pending`; it subsequently reached `available`, 500 Mbps, tier 1, with OCI BGP `UP`. Final attachment routing and bidirectional prefix checks passed. Two-sided live teardown remains untested. See [NETWORK_STATUS.md](NETWORK_STATUS.md).

Checked December 1, 2026, using Terraform **1.7.5**, AWS account **892954364430**, AWS region **us-east-1**, and the configured OCI profile/compartment in **us-ashburn-1**.

**Historical verdict at assessment time: NOT CLEARED FOR PROVISIONING.** Provider schemas and live regional discovery pass. The complete create/accept lifecycle is not yet established: OCI-first still needs confirmation of the generated activation-key response field, and AWS-first still needs confirmation of Cloud Control's proposal stabilization behavior. This is an evidence gap, not proof that the providers cannot support the workflow. No connection creation was attempted, so there is no observed pairing failure or confirmed provider defect.

Subsequent implementation note: this verdict applies to the **managed interconnect**. The [foundation network phase](../terraform/net/README.md) was implemented after this assessment, with its own saved plan and apply evidence. It excludes both connection resources and reports `interconnect_ready=false`. Historical statements below about the root containing only provider pins describe the configuration at assessment time.

Only provider installation/schema loading, local configuration validation, public-source reads, and cloud read/discovery APIs were used. No plan, apply, import, refresh, destroy, connection proposal, infrastructure creation, or IAM modification was performed.

## Provider and schema checks

| Component | Pinned version | Result |
|---|---|---|
| `hashicorp/aws` | `6.74.0` | Required VPC/subnet/routes/VGW/DXGW, Lambda, VPC endpoint, security-rule, log-group, and flow-log resources present |
| `hashicorp/awscc` | `1.111.0` | `awscc_interconnect_connection` present; managed Interconnect fields verified |
| `oracle/oci` | `9.15.0` | `oci_core_virtual_circuit` present; provider/remote-region/account/key fields verified |

Exact constraints are in [versions.tf](../terraform/net/versions.tf), with package checksums in [.terraform.lock.hcl](../terraform/net/.terraform.lock.hcl). HashiCorp signatures were verified for AWS/AWSCC; OCI was verified as partner-signed. All three provider binaries successfully exported schemas using Terraform 1.7.5. This verifies local compatibility, not every combination permitted by the version constraint.

At the original assessment time, the network root contained provider requirements only. It is not an implemented deployable network stack. Terraform `validate` succeeds for that root and for separate placeholder-only OCI-first and AWS-first models. Both candidate validations report zero errors and zero warnings. Neither model was planned or applied. Passing these checks establishes field/type compatibility only.

AWSCC has `attach_point`, `environment_id`, `bandwidth`, `remote_account.identifier`, and `activation_key`; it exposes `connection_id`, `state`, `shared_id`, and `billing_tier`. The live regional CloudFormation registry advertises `AWS::Interconnect::Connection` as public, live, and fully mutable. Its schema agrees with the relevant pinned fields.

OCI has `provider_service_id`, `provider_remote_region`, `remote_account_id`, `provider_service_key_name`, `bandwidth_shape_name`, and `gateway_id`. Its exported status includes `state`, BGP state, provider state, service type, and shared connection UUID. The optional/computed key field accepts an input key and can be populated from a response; this schema alone does not establish what key is returned when OCI initiates.

Sources: [AWSCC pinned schema](https://github.com/hashicorp/terraform-provider-awscc/blob/v1.111.0/internal/service/cloudformation/schemas/AWS_Interconnect_Connection.json), [OCI pinned resource](https://github.com/oracle/terraform-provider-oci/blob/v9.15.0/internal/service/core/core_virtual_circuit_resource.go), [CloudFormation connection contract](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-interconnect-connection.html).

## Live regional discovery

| Check | Observed result |
|---|---|
| AWS environment | `mce-aws-oci-iad-prod`, provider `oci`, type `Multicloud`, state `available`, remote location `us-ashburn-1` |
| AWS bandwidth | `500Mbps` listed as available and supported |
| OCI service | Provider `aws`, service `OCI AWS Interconnect`, type `LAYER3`, private circuits, provider-managed private BGP |
| OCI bandwidth | Shape **`500 Mbps`**, numeric capacity **500** Mbps |
| OCI remote region | `us-ashburn-1` pairs with provider region `us-east-1` |
| Existing AWS connections | No connections returned for that environment in this lab account/region |
| Existing OCI circuits | Inventory response could not be interpreted by the first query; no absence claim is made |

The discovered OCI provider-service OCID and sanitized API evidence are recorded under ignored `artifacts/terraform-feasibility-20261201/`. Do not guess provider IDs, use a similarly named classic Direct Connect interconnect, or substitute a different region or bandwidth.

Remote-region discovery used the signed read-only `ListProviderRemoteRegions` GET endpoint because the installed OCI CLI has no corresponding named subcommand. Its path was checked against the pinned OCI SDK. Read-only discovery outside Terraform is permitted by the project contract.

## OCI-first lifecycle

The candidate dependency order is:

```text
OCI DRG + AWS DXGW prerequisites
  → Terraform creates OCI PRIVATE circuit using AWS provider service,
    remote AWS account, remote region, and "500 Mbps"
  → obtain OCI-generated activation key through a verified read contract
  → Terraform AWSCC acceptance using activation_key + DXGW attach point
  → bounded read-only health checks on both sides
```

**Verified:** the OCI provider's create waiter accepts API state `PENDING_PROVIDER` or `PROVISIONED` as success. It waits through `VERIFYING` and `PROVISIONING`. Thus it is not inherently required to wait for a fully paired circuit before returning. Oracle's console guide calls the unaccepted condition “PENDING PARTNER”; API/provider code uses `PENDING_PROVIDER`. The provider also has an optional multicloud creation integration-test step, but that test does not assert activation-key export or cross-cloud acceptance.

**Unverified and blocking:** the public contract inspected does not explicitly establish that the OCI-generated activation key appears in `provider_service_key_name` before acceptance. `shared_connection_uuid` is a correlation identifier, not a documented substitute for the activation token. Do not synthesize a key from it.

The data source `oci_core_fast_connect_provider_service_key` does not resolve this: it requires a key as input and validates/retrieves metadata for that key. It does not obtain a newly generated activation token from a circuit ID.

Required confirmation to clear this path: identify the supported signed read operation and response field that returns the OCI-created activation key while the circuit is `PENDING_PROVIDER`. If it is `GetVirtualCircuit.providerServiceKeyName`, obtain an explicit API/provider contract or existing sanitized integration-test evidence confirming that behavior for **OCI AWS Interconnect**. This would make OCI-first the preferred path without relying on AWS-first proposal stabilization.

Sources: [OCI waiter/source](https://github.com/oracle/terraform-provider-oci/blob/v9.15.0/internal/service/core/core_virtual_circuit_resource.go#L337), [multicloud test](https://github.com/oracle/terraform-provider-oci/blob/v9.15.0/internal/integrationtest/core_virtual_circuit_test.go#L736), [key data source](https://github.com/oracle/terraform-provider-oci/blob/v9.15.0/internal/service/core/core_fast_connect_provider_service_key_data_source.go), [Oracle pairing procedure](https://docs.oracle.com/en-us/iaas/Content/multicloud/interconnect-aws.htm).

## AWS-first lifecycle

The alternate dependency order is:

```text
AWS DXGW prerequisite
  → Terraform AWSCC proposal: environment + 500Mbps + OCI tenancy identifier
  → obtain AWS activation key
  → Terraform OCI circuit acceptance using provider_service_key_name
  → bounded read-only health checks on both sides
```

**Verified:** the AWS Interconnect API exposes `activationKey`, and AWSCC declares `activation_key` optional/computed. OCI supports an input provider-service/activation key. The AWSCC provider calls Cloud Control `CreateResource`, then waits for its operation status to reach `SUCCESS` before publishing a complete resource state. It does not itself treat an Interconnect's `requested` state as a special early-completion case.

**Unverified and blocking:** the inspected public CloudFormation schema does not say whether its managed handler reports `SUCCESS` while the proposal is still `requested`, or waits until acceptance/availability. The provider's generic waiter cannot answer that service-handler question. The pinned repository contains schema/generated binding code, not the managed service handler implementation.

If Cloud Control waits for partner acceptance, a normal Terraform dependency graph cannot create the OCI accepting resource because AWSCC has not returned the key. Splitting this into sequential applications does not fix an initiating create operation that cannot finish. Do not build a workaround around deliberate timeouts, background CLI mutations, tainted resources, or extracting provisional IDs after failure.

Required confirmation to clear this alternate path: AWS must establish that `AWS::Interconnect::Connection` reaches Cloud Control `SUCCESS` in the proposal/requested phase, and that the activation key is readable at that point. Existing handler source, official lifecycle documentation, or sanitized integration-test evidence can establish this without creating resources in this lab.

Sources: [AWSCC create/wait implementation](https://github.com/hashicorp/terraform-provider-awscc/blob/v1.111.0/internal/generic/resource.go#L468), [AWS CreateConnection](https://docs.aws.amazon.com/interconnect/latest/api/API_CreateConnection.html), [AWS connection fields/states](https://docs.aws.amazon.com/interconnect/latest/api/API_Connection.html).

## Updates, state ownership, and deletion

AWS's attach point, environment, activation key, and remote account are create-only in the CloudFormation schema; changing them requires replacement. Bandwidth and description are mutable. OCI's provider-service ID, provider remote region, and remote account are replacement fields in pinned provider code; bandwidth, gateway, and provider key have update handling. API acceptance and operational behavior of such updates are still not live-tested. The lab should pin the pairing inputs and reject unexpected speed/tier changes.

Both sides belong to the existing `net` state; workload resources belong to `infra`. There is no reason to introduce a third deployment state. If the chosen initiation create returns successfully before its peer is ready, explicit full-plan phases may separate prerequisites, proposal, acceptance, and health verification. Do not assume phases cure a blocking create waiter.

Both Terraform resources implement deletion. OCI waits for `TERMINATED`; its shared CRUD helper handles missing-resource errors. AWSCC waits for the Cloud Control delete request and treats an asynchronous delete `NotFound` result as complete. An immediate Cloud Control delete API error is propagated, so a peer disappearing during destruction must be considered.

Oracle documents automatic peer deletion, while AWS's generic delete contract says a partner may need further cleanup. These are not sufficient to declare the two-resource Terraform destroy sequence live-verified. Once pairing is cleared, the destroy graph must remove the accepting resource before its initiating dependency, then refresh/read the peer and confirm both inventories. Account for automatic peer removal and retry with a fresh Terraform plan if needed. Do not use CLI deletion or state removal as normal cleanup.

Sources: [OCI CRUD handling](https://github.com/oracle/terraform-provider-oci/blob/v9.15.0/internal/tfresource/crud_helpers.go), [AWSCC delete](https://github.com/hashicorp/terraform-provider-awscc/blob/v1.111.0/internal/service/cloudcontrol/delete.go), [AWSCC waiter](https://github.com/hashicorp/terraform-provider-awscc/blob/v1.111.0/internal/service/cloudcontrol/waiter.go), [AWS delete semantics](https://docs.aws.amazon.com/interconnect/latest/api/API_DeleteConnection.html).

## Free-tier and cost constraints

AWS documents one free, local Tier 1 500 Mbps interconnect per customer, per AWS Region, per generally available CSP, subject to service terms. OCI reached AWS Interconnect general availability in July 2026. Live discovery supports the intended 500 Mbps regional pairing, and this lab account returned no existing connections for it. This is consistent with the offer but is not an account/customer-specific eligibility guarantee. It does not establish usage in other accounts or provide a billing-tier result for a connection that does not exist.

Keep AWS resources in `us-east-1`, use the local VGW/DXGW topology, require actual bandwidth `500Mbps`, and verify the resulting `billing_tier` is 1 before reporting an eligible free AWS connection. `billing_tier` is read-only, not a configurable Terraform guarantee. OCI lists **`500 Mbps`** as its shape name and documents charging it at the 1 Gbps rate. No numeric price estimate or zero-cost claim is made by this assessment. OCI compute/circuit and AWS endpoint/logging/Lambda charges require the concrete pre-apply estimate later.

Sources: [AWS free offer](https://aws.amazon.com/about-aws/whats-new/2026/05/aws-interconnect-multicloud-offers-free-500-mbps-tier/), [AWS pricing/tier rules](https://docs.aws.amazon.com/interconnect/latest/userguide/interconnect-pricing.html), [OCI general availability announcement](https://aws.amazon.com/about-aws/whats-new/2026/07/aws-announces-AWS-interconnect-multicloud-OCI-GA/), [Oracle 500 Mbps charging note](https://docs.oracle.com/en-us/iaas/Content/multicloud/interconnect-aws.htm).

## Evidence and reproduction

Tracked evidence: [feasibility-evidence.json](feasibility-evidence.json), provider pins, and the lockfile. Large downloaded public source files, full exported schemas, sanitized discovery responses, and candidate HCL/validation results remain ignored under `artifacts/terraform-feasibility-20261201/`. No activation keys were generated or retrieved. Candidate models use placeholders and must never be planned or applied.

To repeat the non-mutating provider checks:

```bash
terraform -chdir=terraform/net init -backend=false -input=false
terraform -chdir=terraform/net providers schema -json > /tmp/interconnect-provider-schemas.json
terraform -chdir=terraform/net validate
terraform -chdir=terraform/net fmt -check
```

Schema export/validation may require the host to permit local provider-plugin communication sockets. The initial sandboxed schema export failed to start the plugins; repeating outside that sandbox succeeded. Do not interpret that local sandbox restriction as a cloud/provider incompatibility.

**Next decision:** obtain the OCI activation-key read contract for the preferred path, or AWS Cloud Control early-completion confirmation for the alternate path. If either confirms a usable lifecycle, finish Terraform health/destroy orchestration and permission/eligibility checks, then present the real plan and cost estimate before the first apply. If the required operation is genuinely absent, document a provider extension proposal and stop under the existing Terraform-only constraint.

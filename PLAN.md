# OCI–AWS managed interconnect lab implementation plan

Prepared December 1, 2026. This document defines implementation and live-test acceptance criteria. No cloud resources have been provisioned by this planning package.

Implementation update, December 1, 2026: the network foundation has subsequently been implemented and deployed (22 resources), with live read verification and a no-change post-apply plan. The managed interconnect has subsequently been accepted through Terraform and reached AWS available / 500 Mbps / tier 1 and OCI provisioned / BGP up. Attachment routing is applied. Workload deployment, infra-only teardown/recreation, live API checks and one private Lambda echo have since succeeded. OCI VNIC flow logging and per-test two-cloud flow lookup have since been implemented; live delivery evidence is tracked separately. The billing entry point remains outstanding; the sections below preserve the broader target contract. See [docs/NETWORK_STATUS.md](docs/NETWORK_STATUS.md); the sections below remain the full target contract, not a claim that every milestone is complete.

## 1. Objective and scope

Provision Oracle Interconnect for AWS between AWS N. Virginia (`us-east-1`) and OCI Ashburn (`us-ashburn-1`). From a small OCI VM, privately invoke an AWS Lambda echo function through a Lambda interface VPC endpoint in a new AWS VPC. Validate routing, authentication, payload round trips, and observable private traffic. Delete workload infrastructure, delete network infrastructure, and inspect delayed billing using the CLIs.

The operator has an OCI lab where paid resources are acceptable. Optimize unnecessary AWS cost, but prioritize an understandable, reproducible lab over a zero-cost claim. Use the eligible AWS local 500 Mbps interconnect and matching OCI 500 Mbps virtual circuit; OCI bills that circuit at its 1 Gbps rate. Verify actual eligibility and prices for the accounts before creating the connection.

This tests cross-cloud private connectivity, not the customer-facing internet-egress relay or production performance. It does not introduce TGW, Cloud WAN, a CDN, NAT gateways, API Gateway, or a load balancer.

## 2. Architecture

```text
Local operator
  | SSH management, restricted to operator /32
  v
OCI probe VM in VCN/subnet
  | HTTPS to the specific Lambda endpoint DNS name -> AWS private ENI address
  v
OCI VCN route -> DRG -> managed interconnect virtual circuit
                         |
                         v
AWS Interconnect -> Direct Connect gateway -> VGW -> AWS VPC/subnet
                                                    |
                                                    v
                                     Lambda interface VPC endpoint
                                                    |
                                                    v
                                          Lambda Invoke API
                                                    |
                                                    v
                                             Echo function
```

The Lambda function need not be VPC-attached: its interface endpoint supplies the private entry point into the Lambda service. A Lambda Function URL is not an acceptable substitute because it is a public endpoint. Use IAM-authenticated SDK `Invoke` calls against the interface endpoint's regional endpoint-specific DNS name. That name is publicly resolvable to private ENI addresses, avoiding a paid Route 53 Resolver for this lab. Preserve hostname/SNI certificate validation; do not disable TLS verification or substitute a bare private IP as the HTTPS URL.

The OCI VM may have a public management address and internet access for SSH/bootstrap. That does not make the test invocation an internet test: the probe must resolve and connect to the AWS endpoint's private addresses, and evidence must corroborate that path. The AWS endpoint subnet has no AWS internet gateway or NAT route. Allow HTTPS from the OCI probe subnet only. Return routing from AWS to OCI must be explicit.

AWS VGW/DXGW are the access pattern for this single-region lab. One managed interconnect already includes redundant infrastructure and ECMP; do not provision an extra circuit merely to duplicate that built-in redundancy.

## 3. Mandatory implementation feasibility check

Before any billable network creation, validate pinned provider versions and schemas for:

1. Standard AWS networking, Lambda, VPC endpoint, and logging resources in `hashicorp/aws`.
2. Managed connection creation/acceptance in `hashicorp/awscc` using `awscc_interconnect_connection` (`AWS::Interconnect::Connection`). Verify `activation_key`, `environment_id`, `attach_point`, bandwidth, remote account, and observable billing tier/state. Do not use the similarly named classic Direct Connect partner interconnect resources.
3. OCI virtual-circuit provisioning in `oracle/oci`. The current public `oci_core_virtual_circuit` schema documents provider service, remote region/account, bandwidth shape, and provider service/activation key. Confirm these fields actually select the managed Oracle–AWS service and support the required create/accept flow. Generic FastConnect schema support is not proof of this particular service workflow.
4. Activation-key retrieval and handoff, pending-partner states, provider create waiters, update behavior, and destroy behavior. A create operation that waits for acceptance can deadlock a cross-provider dependency graph if its counterpart waits on an output only available after create completes.

Prefer a verified OCI-initiated proposal and AWS acceptance if its Terraform lifecycle exposes the key without a waiter deadlock. Select the initiation direction only after verifying the schemas and APIs; do not hardcode a guessed activation-key output. Read-only CLI/API discovery or a Terraform external data source may retrieve metadata when necessary, but must not mutate resources.

Keep two top-level states (`net`, `infra`). If pairing requires multiple Terraform applications, `10_provision_net` may orchestrate explicit phases within the network stack using an enum/feature variable and full saved plans. Avoid routine `-target`, taint, ad hoc state removal, and abandoned untracked circuit proposals. Record phase completion and resource IDs so an interrupted pairing can be resumed or destroyed from Terraform.

If the current providers cannot represent the complete managed workflow, report the precise missing capability and stop before connection creation. All provisioning must remain Terraform. A reviewed Terraform provider extension could be a future solution; CLI `create` commands hidden in a Terraform provisioner are not a permitted workaround.

## 4. Repository to implement

```text
.env.example
.gitignore
README.md
PLAN.md
requirements.txt                  # Pinned helper dependencies, if used
scripts/
  00_validate_access.sh
  10_provision_net.sh
  20_provision_infra.sh
  30_test_connectivity.sh
  40_delete_infra.sh
  50_delete_net.sh
  60_check_billing.sh
  lib/                           # Shared env, identity, Terraform, reporting helpers
terraform/
  net/                           # Network state; both cloud providers
  infra/                         # Workload state; both cloud providers
app/
  lambda_echo/                   # Deterministic echo code and package build
  probe/                         # OCI-side SDK probe and bootstrap assets
docs/
  access-matrix.csv
  IAM_SETUP.md                    # Concrete policies/templates the operator applies
  RUNBOOK.md
  SOURCES.md
tests/                           # Local tests with fake CLI responses
state/                           # Ignored, restrictive local permissions
artifacts/<run-id>/               # Ignored, sanitized reports and lifecycle manifest
```

Use Bash wrappers compatible with macOS's default Bash where practical and Python helpers for dotenv parsing, JSON, payload validation, and reports. Check Terraform, AWS CLI v2, OCI CLI, Python, and SSH versions before use. Pin provider versions and commit `.terraform.lock.hcl` in each stack. Choose runtime/image versions during implementation and record them rather than relying on an unbounded `latest`.

## 5. Configuration, credentials, and IAM ownership

`.env.example` is the configuration contract. Parse `.env` as data with a dotenv parser and an allowlist; do not execute it as shell code. Export only configured, nonempty authentication values so blank profile placeholders do not override valid credentials. Resolve paths relative to the project root. Reject conflicting AWS profile and explicit-key modes. Support session tokens and a locally assumed provisioning role. Check credential expiry where available.

Keep OCI API private keys and SSH private keys in local files referenced by the environment. Never place AWS/OCI operator credentials into Terraform resource variables, instance user data, command output, test reports, or git. Provider authentication may consume environment configuration, but resources must not receive those secrets. Activation keys and Terraform plans/state can themselves be sensitive: keep local state, plan files, and artifacts ignored and owner-readable. Mask credentials and activation keys in logs; never use shell tracing around secrets.

The operator manually creates/grants:

- AWS provisioning permissions for the exact resources and tags in the plan.
- A Lambda execution role with trust for Lambda and scoped log-writing permissions.
- A test role allowing invocation of this lab's known function name/ARN and trust allowing the local operator to assume it.
- A VPC flow-log delivery role with the necessary service trust and log permissions.
- OCI networking, compute, logging/metrics, compartment read, and usage/billing permissions as applicable.
- Optional AWS policy simulation and Cost Explorer access.

Terraform references these roles; scripts do not create, attach, broaden, or repair IAM policies. `iam:PassRole` must be checked for each supplied AWS service role, with service/context restrictions accounted for. If optional monitoring is omitted, record the narrower evidence available rather than claiming it was verified.

For the remote probe, assume the dedicated test role locally and supply short-lived credentials to the OCI process over SSH stdin. The remote process keeps them in memory and never writes them to disk or cloud-init. The operator's provisioning credentials must never be forwarded. Session output must exclude request-signing headers, tokens, and credential-bearing JSON. The test function returns only application payload and harmless execution metadata.

OCI profile support in the starter validator: prefer `OCI_CLI_PROFILE` to select an existing profile in `~/.oci/config`, optionally overridden with `OCI_CLI_CONFIG_FILE`. Individual OCI authentication fields are then unnecessary, and tenancy comes from the profile. `OCI_EXPECTED_TENANCY_OCID` is an optional independent check in profile mode. Keep `OCI_COMPARTMENT_OCID` and the lab region explicit. Session profiles use `OCI_CLI_AUTH=security_token`. See `docs/RUNBOOK.md` for behavior and limitations.

## 6. Terraform state ownership

| Stack | Owns | Outputs |
|---|---|---|
| `net` | AWS VPC, endpoint subnet, route tables, VGW, DXGW, association, managed interconnect; OCI VCN, subnet, DRG/attachment, managed virtual circuit, required cross-cloud routes, OCI management internet gateway/routes | Network IDs, CIDRs, safe connection identifiers, phase/status metadata, actual bandwidth/tier |
| `infra` | Lambda package/function/log group, Lambda interface endpoint and its security group, VPC flow log and destination using precreated role, OCI probe VM/boot volume/management IP/NSG, test bootstrap | Function ARN, endpoint-specific hostname/private ENIs, VM management/private IP, SSH user, logging IDs |

Each resource has exactly one state owner. Do not mix inline security rules owned by `net` with standalone rules managed by `infra` on the same object. Net does not consume infra outputs; infra consumes a defined net output contract using local remote-state data or a validated generated input file. Use separate local state paths, locking, and identity metadata. Do not put credentials in the output contract.

Preserve state and lifecycle evidence after deletion. `50_delete_net` refuses to proceed while infra still owns live dependent resources. After partial failures, use Terraform refresh/plan and state-aware recovery; do not delete resources manually via CLI.

## 7. Numbered script contracts

### `00_validate_access.sh` — read-only preflight

Validate local tools, configuration, image/shape compatibility, CIDR overlap, expected AWS account/OCI tenancy, region subscriptions, and available service/connection quotas. Authenticate AWS with `sts get-caller-identity`; authenticate OCI with a signed permitted API request to the configured compartment, supplemented by identity lookup if allowed. A missing IAM user-read permission must not be mistaken for invalid credentials.

Generate a per-action report with `VERIFIED`, `SIMULATED_ALLOW`, `DENIED`, and `UNVERIFIED`, including the exact action, scope, evidence, and remediation. Use safe read/list calls, documented service dry-run support where available, and AWS policy simulation when permitted. For temporary assumed roles, resolve the appropriate IAM role ARN for simulation rather than passing the STS session ARN.

Check creation, association, update, read, and deletion permission families for both stacks, service-role `PassRole`, probe-role `AssumeRole`, function invocation, and separate billing permissions. Scope simulations to expected ARNs/tags and required context. OCI policy listing, if permitted, is advisory; it is not a universal effective-permission simulator.

AuthZ caveat: there is no universal read-only preflight that conclusively proves every future create/delete operation. AWS simulation can differ from live decisions, and OCI does not provide a general dry-run for every planned mutation. Terraform plan is also not a create-permission test. Report unknowns and require a documented explicit operator acknowledgment of those unknowns before the first apply. Never turn an unchecked action into a pass.

Return a distinct nonzero status for denied permissions or incomplete required authorization evidence. Permit reruns after manual grants. Missing billing access should block billing verification, not destroy an otherwise functioning cleanup path. Always emit a usable missing-permissions report; never modify IAM. Where feasible, discover eligibility inputs, but distinguish documented free-tier criteria from account-specific eligibility that is not queryable.

### `10_provision_net.sh` — Terraform network stack

Run non-billing authentication/target checks and the provider feasibility check, initialize the net stack, validate, and generate a saved plan. Provide `--plan-only`; an explicit `--apply` applies the exact saved plan after checking its age, target identities, configuration hash, and relevant validation report. Do not silently replace an approved plan with a different one.

Discover the correct Oracle/AWS service pairing, initialize both sides at 500 Mbps, and follow the verified Terraform phase sequence. Configure private, nonoverlapping routes and the VGW/DXGW association. Use one managed connection with built-in redundancy. Apply consistent `LabId`, `Stack`, and project tags where supported; do not auto-create tag namespaces.

Wait with bounded polling for AWS available state, OCI provisioned/BGP-up state, expected provider, and private route availability. Confirm actual bandwidth and Tier 1/free-tier criteria. A billable speed change, unexpected tier, or uncertain eligibility is a reported stop condition, not a silent fallback to 1 Gbps on AWS. Persist start time, IDs, exact stage, and incurred-resource inventory even if pairing fails.

### `20_provision_infra.sh` — Terraform workload stack

Require healthy net outputs with matching identities and `LAB_ID`. Package a minimal echo Lambda with a supported pinned runtime, bounded memory/timeout/concurrency, and no Function URL. Create one interface endpoint in one AZ for this lab, its restrictive security group, CloudWatch logging/flow logs, and the small OCI probe VM. Use the precreated execution/logging roles.

Bootstrap the OCI probe with a pinned SDK/dependencies and test program. Do not embed AWS credentials. Management SSH is restricted to the configured operator CIDR; verify host identity using a trusted cloud/console mechanism rather than blindly disabling host-key checking. VM internet access is for bootstrap/management, not the Lambda invocation target.

Expose safe outputs and update the resource manifest. Support plan-only and apply modes with the same saved-plan rules as net. End with an infrastructure-readiness report, not a successful connectivity claim.

### `30_test_connectivity.sh` — private invocation and evidence

Read Terraform outputs; do not guess hostnames or invoke the default public Lambda endpoint. Resolve the endpoint-specific DNS name from the OCI VM and confirm all selected addresses match the expected private endpoint ENIs/AWS subnet. Verify TCP 443 and TLS hostname validation. Obtain short-lived test-role credentials locally and forward them only to the probe process.

Invoke with unique nonces and configured small payloads; verify exact echoed bytes/hash, function identity, SDK request ID, status, and response count. Instrument the client or use socket evidence to show its destination private IP. Collect endpoint ENI flow-log evidence, relevant interconnect/DRG metrics when available, and the Lambda log/request correlation after bounded delays. A traceroute alone is not proof of path; MACsec/BGP devices need not appear as hops.

Require direct private endpoint targeting and successful payload results for connectivity success. Report monitoring evidence separately as observed, pending, or unavailable. If a controlled negative-path test is implemented, change routing/security only through a reversible Terraform plan, restore it, and rerun the positive test; never use CLI mutations or leave the lab disabled after failure. No unbounded load generation.

Produce sanitized JSON plus a short human-readable result in the run artifact directory. Separate network, authorization, DNS, TLS, Lambda, and observability failures.

### `40_delete_infra.sh` — Terraform infrastructure destroy

Snapshot safe resource IDs and the UTC deletion-start timestamp before destroying. Generate and apply a Terraform destroy plan for infra only. A deletion flag such as `--apply` is the operator's explicit action; avoid additional interactive prompts during an already-authorized scripted run.

Delete VM and boot-volume/public-IP resources, endpoint/ENIs, Lambda, flow logs, owned log groups, and security resources according to dependencies. Do not delete the operator's existing IAM roles, compartment, or unrelated network resources. Preserve local manifests and billing windows. Poll through normal eventual consistency and report remaining IDs; an empty state alone is insufficient evidence if cloud inventory still shows lab resources.

### `50_delete_net.sh` — Terraform network destroy

Refuse while lab infra remains live. Snapshot both connection identifiers and then destroy the network stack, including any partial create/accept proposal. Handle paired-side dependency order through verified provider behavior or explicit Terraform phases. Do not assume destroying one cloud's object automatically removed its peer; verify both.

Confirm the managed AWS connection and OCI virtual circuit are deleted and lab-owned network resources are absent. Mark a deprovisioned timestamp only after the inventories agree. Preserve state history and the safe resource manifest for billing queries. A stopped VM or disabled BGP session does not stop the circuit's recurring charge.

### `60_check_billing.sh` — read-only CLI reporting

Query AWS Cost Explorer with `aws ce get-cost-and-usage` and OCI Usage API with `oci usage-api usage-summary request-summarized-usages`. Use the recorded lifecycle window with configurable UTC overrides and day-boundary padding. Query after teardown and rerun later because both systems have reporting lag. Do not automatically enable Cost Explorer or change billing settings; report prerequisites for the operator.

Group by service and usage type/meter where supported, and resource/tag/compartment when available. AWS cost-allocation tags may need prior activation and are not universally available retroactively. Distinguish exact lab attribution from account-level service totals; this otherwise-empty AWS account makes a baseline comparison useful but does not prove every charge belongs to the lab.

Report gross usage/cost, credits/discounts where available, currency, estimated status, query interval, data freshness, and attribution confidence. Separate AWS Interconnect, PrivateLink endpoint-hours/data, Lambda/logging, and other unexpected services. OCI lab credits or internal charging can make net amounts misleading; show usage even where computed cost is zero or not visible. CLI pricing/cost queries can themselves have small API charges.

Statuses must distinguish `PENDING_DATA`, `ACCESS_DENIED`, `BILLING_NOT_ENABLED`, `REPORTED_COST`, `NO_REPORTED_CHARGE_YET`, and `CONFIRMED_RESOURCE_ABSENT`. Do not label an empty result a confirmed free connection or a final zero bill. Report teardown inventory separately from billing observations. No long-running automatic billing monitor is required; the operator reruns the script after usage data arrives.

## 8. Common operational behavior

- Every script finds the project root consistently and supports `--help`; provisioning/deletion scripts support `--plan-only` and `--apply`.
- Derive a stable `LAB_ID` and separate per-invocation run ID. Serialize Terraform operations with an OS-level lock in addition to backend locking.
- Check account/tenancy/region before every operation, especially deletes. An account mismatch is a hard failure.
- Refuse to adopt or overwrite an existing same-name resource unless Terraform state and lab ownership match. Existing unrelated VPCs, functions, roles, and compartments are outside this project's destroy scope.
- Use UTC timestamps, bounded retries/backoff, nonzero failures, sanitized structured artifacts, and resumable stage markers. Do not retry authorization denials indefinitely.
- Preserve failure evidence and exact resource ownership. Terraform state remains the resource lifecycle authority; the manifest is evidence for discovery/billing, not an alternative creator/deleter.
- Keep access checks stage-aware. Expired credentials require reauthentication; lack of optional billing/simulation access must not make it impossible to remove already-owned resources.
- Costs begin when billable resources are provisioned, including resources created before a later failure. Report retained resources and the exact cleanup command after failures.

## 9. Implementation milestones

1. **Terraform pairing feasibility:** verify current provider schemas, pairing/waiter strategy, deletion lifecycle, and free-tier configuration. Document exact versions and any gap before network apply.
2. **Local configuration and access validation:** implement dotenv handling, identity guards, permission matrix, manual policy templates, sanitized artifacts, and local tests.
3. **Network stack:** implement plan/apply/destroy and resumable managed pairing, route validation, state/output contract, and lifecycle manifest.
4. **Infrastructure stack:** implement Lambda package, endpoint, flow logs, OCI VM/bootstrap, security, and precreated-role references.
5. **Private probe:** implement IAM-authenticated endpoint-specific invocation, nonce/hash verification, peer-IP evidence, and bounded metrics/log correlation.
6. **Teardown and billing:** implement both destroy scripts and read-only cost reporting, including partial-failure cleanup and delayed-data statuses.
7. **Live rehearsal:** after configuration and manual permissions are ready, run the numbered workflow, retain evidence, and document what passed, failed, or remains unverified.

## 10. Acceptance criteria

- All seven scripts exist with the specified responsibilities, help text, useful exit statuses, and an operator runbook.
- Terraform owns every created/updated/deleted cloud resource. No hidden CLI provisioning or IAM self-escalation occurs.
- Provider capability and authorization gaps are explicit; validation never claims certainty it does not have.
- The network stack pairs the supported regions at the intended 500 Mbps/local Tier 1 configuration and exposes safe outputs.
- OCI privately invokes the echo Lambda through the expected interface endpoint; nonce/hash and private-address evidence pass.
- Authentication material never appears in tracked files, generated VM user data, resource arguments, or reports. Temporary probe credentials are not stored on the VM.
- Repeating provision scripts produces no unintended changes; repeating delete scripts is safe when already absent. A failed pairing/test has a documented cleanup route.
- Infra deletion leaves the reusable net stack; net deletion then removes both sides of the managed interconnect and all lab-owned networking.
- Billing reports retain their query window after deletion and distinguish delay/denial from zero cost. No unresolved live lab resources are hidden behind an empty billing result.
- Meaningful local tests cover env parsing/redaction, account mismatch, expired/denied auth, simulated versus unverified AuthZ, dependency ordering, partial provisioning, payload mismatch, private-IP enforcement, empty/delayed billing, and teardown idempotence.

## 11. First-run command sequence after implementation

```bash
cp .env.example .env
chmod 600 .env
# Populate .env locally and manually grant the documented IAM permissions.
./scripts/00_validate_access.sh
./scripts/10_provision_net.sh --plan-only
./scripts/10_provision_net.sh --apply
./scripts/20_provision_infra.sh --plan-only
./scripts/20_provision_infra.sh --apply
./scripts/30_test_connectivity.sh
./scripts/40_delete_infra.sh --apply
./scripts/50_delete_net.sh --apply
./scripts/60_check_billing.sh
# Rerun 60 later when billing records have arrived.
```

If an apply requires a valid existing saved plan, the wrapper must generate the appropriate destroy plan for the explicitly requested delete operation or explain the necessary plan step. Do not depend on a provisioning plan for a deletion. Never rerun provisioning solely to make a cleanup script work.

See `docs/SOURCES.md` for the technical basis and implementation checks that remain open.

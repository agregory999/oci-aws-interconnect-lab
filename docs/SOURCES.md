# Technical sources and remaining checks

Reviewed December 1, 2026. These are references for implementation, not evidence of a live deployment. Recheck the provider versions and account-specific service availability in the new project.

## Managed interconnect and minimum capacity

- [Oracle Interconnect for AWS setup](https://docs.oracle.com/en-us/iaas/Content/multicloud/interconnect-aws.htm): supported Ashburn/N. Virginia region pair, VCN/DRG and VPC/DXGW prerequisites, managed redundancy/ECMP, and the 500 Mbps option billed at OCI's 1 Gbps rate.
- [AWS 500 Mbps free interconnect offer](https://aws.amazon.com/about-aws/whats-new/2026/05/aws-interconnect-multicloud-offers-free-500-mbps-tier/): one eligible local connection per provider/region, subject to terms. Eligibility is not established merely by owning an old AWS account.
- [AWS Interconnect pricing and topology](https://docs.aws.amazon.com/interconnect/latest/userguide/interconnect-pricing.html): hourly capacity/geographic tier model and local VGW/TGW association constraints.
- [Oracle public price list](https://www.oracle.com/europe/a/ocom/docs/corporate/pricing/oracle-paas-and-iaas-global-price-list.pdf): FastConnect 1 Gbps reference rate and applicable regional internet transfer rates. OCI lab cost is acceptable, but actual usage is still reported.

## Terraform provisioning

The December 1, 2026 pinned-source/schema and read-only discovery assessment is in [INTERCONNECT_FEASIBILITY.md](INTERCONNECT_FEASIBILITY.md). It records successful schema checks and the remaining activation-key/Cloud Control lifecycle evidence gaps; it does not certify pairing or authorize provisioning.

- [HashiCorp awscc managed connection resource](https://raw.githubusercontent.com/hashicorp/terraform-provider-awscc/main/docs/resources/interconnect_connection.md): `awscc_interconnect_connection`, activation-key acceptance, attachment, bandwidth, remote account, and read-only connection/tier metadata.
- [AWS CloudFormation managed connection](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-interconnect-connection.html): creation versus activation-key acceptance properties and asynchronous connection states.
- [Oracle virtual-circuit Terraform resource](https://raw.githubusercontent.com/oracle/terraform-provider-oci/master/website/docs/r/core_virtual_circuit.html.markdown): provider service/activation key, bandwidth shape, remote region/account, DRG gateway, and BGP state. This generic resource documentation does not independently establish end-to-end managed OCI–AWS pairing support.

Open implementation check: select and pin actual releases; inspect `terraform providers schema -json`; verify resource waiters, activation metadata visibility, service selection, two-sided pairing, and complete destroy behavior. Do not promise a one-apply graph based solely on the names of these resources.

## Private Lambda test

- [Lambda interface endpoints](https://docs.aws.amazon.com/lambda/latest/dg/configuration-vpc-endpoints.html): private Lambda Invoke API access through endpoint ENIs, endpoint policies, and PrivateLink billing.
- [Lambda Function URLs](https://docs.aws.amazon.com/lambda/latest/dg/urls-configuration.html): function URLs are public and are not a private endpoint substitute.
- [AWS interface endpoint DNS](https://docs.aws.amazon.com/vpc/latest/privatelink/privatelink-access-aws-services.html): endpoint-specific DNS names resolve to private ENI addresses from outside the VPC; default private service names use VPC-private DNS behavior.
- [PrivateLink pricing](https://aws.amazon.com/privatelink/pricing/): interface endpoint-hours and per-GB processing charges apply independently of the interconnect's free tier.

## Authentication and authorization validation

- [AWS IAM policy simulation](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_testing-policies.html): simulation evaluates modeled permissions without making the service call; AWS cautions that live results can differ.
- [Simulator permission requirements](https://docs.aws.amazon.com/IAM/latest/UserGuide/permissions-required_policy-simulator.html): simulator access itself requires permission and must not be assumed.

Do not infer OCI mutation permissions from a successful list request or from the ability to list policy text. Record unverified actions explicitly. The operator applies policies manually in both clouds.

## Billing checks

- [AWS Cost Explorer API](https://docs.aws.amazon.com/cost-management/latest/userguide/ce-api.html): cost/usage queries and separate required billing access.
- [Enabling Cost Explorer](https://docs.aws.amazon.com/cost-management/latest/userguide/ce-enable.html): initial data availability and subsequent updates are not immediate.
- [OCI CLI summarized usage](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/usage-api/usage-summary/request-summarized-usages.html): CLI command for usage/cost aggregation, intervals, and supported grouping/filter options.
- [OCI Cost Reports](https://docs.oracle.com/en-us/iaas/Content/Billing/Concepts/costusagereportsoverview.htm): report production and late-arriving records; reports may be delayed up to 24 hours.

Cost Explorer tags may require prior activation and may not attribute historical charges. Preserve resource IDs and lifecycle timestamps before destroy. A successful deletion check and a delayed or empty cost query are different observations.

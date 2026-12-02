# Network architecture

This describes the lab topology when deployed, rather than its current live resource inventory. Resource IDs and assigned IPs change after recreation; use Terraform outputs for those values.

## Managed interconnect overview

![Oracle reference architecture showing AWS Direct Connect gateway linked to an OCI DRG across redundant interconnect locations](images/oracle-aws-interconnect-architecture.png)

Source: Oracle, [Interconnect for AWS — Architecture](https://docs.oracle.com/en-us/iaas/Content/multicloud/interconnect-aws.htm). Original, unmodified [image](https://docs.oracle.com/en-us/iaas/Content/multicloud/images/aws-interconnect-architecture.png), retrieved December 1, 2026. Copyright Oracle and/or its affiliates. Stored locally so this documentation remains viewable offline.

This vendor diagram illustrates the service's redundant physical paths. The lab provisions a single logical 500 Mbps interconnect; the service supplies the underlying device/location redundancy. **The diagram's AWS Transit Gateway is not part of this lab: the lab uses a Virtual Private Gateway (VGW).** The provider-managed physical devices shown are not individual Terraform resources in this project.

## This lab's private invocation path

Read from the OCI VM toward Lambda; response traffic returns over the same logical path:

```text
OCI Ashburn (us-ashburn-1)                    AWS N. Virginia (us-east-1)

Probe VM, Oracle Linux 10
  VNIC in 10.55.1.0/24
  VCN     10.55.0.0/16
       |
       | subnet route: 10.44.0.0/16 -> DRG
       v
      DRG
       | virtual-circuit attachment
       v
 OCI FastConnect ===== private 500 Mbps ===== AWS Interconnect connection
 virtual circuit                                      |
                                              Direct Connect gateway
                                                      | DXGW association
                                                      v
                                              Virtual Private Gateway
                                                      |
                                              VPC 10.44.0.0/16
                                              Subnet 10.44.1.0/24
                                              Lambda interface endpoint
                                                      |
                                                      | AWS PrivateLink
                                                      v
                                              Regional Lambda API
                                                      | signed Invoke
                                                      v
                                              Echo Lambda (outside VPC)

AWS return route: 10.55.0.0/16 -> VGW. Responses return over the interconnect.
```

The Lambda function is outside the VPC; the interface endpoint exposes the regional Lambda API privately inside the VPC. HTTPS/TCP 443 carries the signed invocation from the OCI VM. The endpoint security group permits the configured OCI probe subnet. The AWS endpoint subnet has no internet default route.

The VM's public management address and OCI internet gateway support operator SSH and bootstrap downloads. That management path is separate from the private Lambda test path shown above. Temporary AWS test-role credentials reach the VM through SSH stdin for each test; no permanent AWS access key is installed on the VM.

## Terraform ownership and evidence

| Component | Stack | Configuration |
|---|---|---|
| OCI VCN/subnet, DRG, routes, internet gateway | `net` | [oci.tf](../terraform/net/oci.tf) |
| AWS VPC/subnet, VGW, DXGW, routes | `net` | [aws.tf](../terraform/net/aws.tf) |
| OCI circuit, AWS acceptance, circuit attachment routing management | `net` | [interconnect.tf](../terraform/net/interconnect.tf) |
| Probe VM, Lambda API endpoint, Lambda, security groups, AWS flow logs | `infra` | [main.tf](../terraform/infra/main.tf) |
| OCI VNIC flow log, capture filter, log group | `infra` | [oci_flow_logs.tf](../terraform/infra/oci_flow_logs.tf) |

AWS flow logs capture the endpoint subnet; OCI flow logs target the probe VNIC. [Flow-log commands](FLOW_LOGS.md) select a saved invocation window. Private echo and AWS accepted records have been observed; OCI record delivery remains unverified. The diagram describes the configured path and does not imply that OCI logging delivery has been proven.

Creation is phased within one `net` state: foundation, OCI proposal, AWS acceptance after the activation-key handoff, then circuit routing. Workloads use a separate `infra` state. For cleanup, [remove infra and verify absence before removing net](REPRODUCE.md#full-lab-cleanup-and-commit-preparation). Net destroy relinquishes attachment routing management, removes AWS acceptance before the OCI circuit according to Terraform dependencies, and removes the remaining networks. Oracle also documents automatic deletion of the remote cloud's paired connection; Terraform reconciles its owned resources through the providers.

To update this document, check the linked Terraform files and the [network runbook](../terraform/net/README.md). Keep the vendor image unchanged and update its attribution/source if replacing it. Sample CIDRs above match the lab defaults; customized deployments must use their own configured values.

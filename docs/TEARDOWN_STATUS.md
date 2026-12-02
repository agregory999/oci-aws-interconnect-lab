# Final teardown verification

The lab was fully torn down on December 1, 2026, New York time (UTC artifacts dated December 2). Both Terraform destroy operations recorded success. Both `infra` and `net` states contain zero managed resources.

Read-only inventory checks against the saved lab resource IDs passed: **29 checks**, including the two empty-state checks. AWS account identity and OCI compartment ownership were verified before querying the configured regions.

| Cloud | Verified absent, deleted or terminated |
|---|---|
| AWS | VPC, subnet, route table, VGW, Direct Connect gateway and association, interconnect connection, Lambda, interface endpoint and ENIs, endpoint security group, VPC flow log and both log groups |
| OCI | VCN, subnet, DRG and VCN attachment, virtual circuit, internet gateway, route table, security list, probe NSG, VM, boot volume, capture filter and flow-log group; management public IP released |

Child rules/routes and the contained OCI service log are covered by deletion of their parent resources. Terminated OCI instance/volume records may remain visible as historical entries. The check covers this lab's saved resource IDs in the configured account/region and compartment/availability domain; it is not an audit of unrelated resources or other regions.

Local evidence (ignored by Git):

- [Infra destroy completion](../artifacts/20261202T014309Z-infra-_vdv1t3z/applied.json)
- [Net destroy completion](../artifacts/20261202T014812Z-net-q75jl9_g/applied.json)
- [29 final state/live-inventory checks](../artifacts/20261202T014812Z-net-q75jl9_g/full-lab-live-deletion-checks.json)

IAM users, roles, policies, access keys, local CLI profiles, SSH keys, OCI compartment and image remain intentionally. Actual final billing is not verified; previously incurred usage can appear later.

For recreation, follow [REPRODUCE.md](REPRODUCE.md) from the foundation phase with fresh plans. Keep the existing local state/input records. The new OCI proposal generates a new activation key: replace the old local activation-key file with that new key before AWS acceptance. Re-read new VM/endpoint IDs and addresses and verify the replacement VM's SSH host identity. OCI flow-log delivery still requires a fresh post-recreation test.

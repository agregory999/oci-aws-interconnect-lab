# Access validation while account setup is in progress

For the authorized OCI-first circuit proposal and manual activation-key handoff, follow [OCI_PROPOSAL.md](OCI_PROPOSAL.md). The proposal remains in the network state; continue with [AWS acceptance and circuit routing](AWS_ACCEPTANCE.md), both through Terraform.

The Terraform interconnect feasibility assessment is [INTERCONNECT_FEASIBILITY.md](INTERCONNECT_FEASIBILITY.md). The operator-authorized manual activation-key handoff enabled Terraform pairing. AWS acceptance and attachment routing have now completed, with live 500 Mbps/tier 1, BGP-up and route checks. The report preserves historical gaps for fully automatic key retrieval. See [live network status](NETWORK_STATUS.md).

Run from the project folder:

```bash
./scripts/00_validate_access.sh --local-only
./scripts/00_validate_access.sh
```

Both commands are safe to repeat. The first makes no cloud requests. The second can issue only AWS STS caller-identity and OCI VCN-list requests when the required inputs exist. Neither installs software, creates infrastructure, changes IAM, nor queries billing. Reports go to ignored `artifacts/<run-id>/validation.txt` and `validation.json`, with restrictive file permissions. Configuration values, credentials, CLI responses, and raw CLI errors are omitted.

This is a **starter validator**, implementing only part of `PLAN.md` section 7. It checks tool presence, missing configuration, referenced files, configured network ranges, and basic signed reads. It always returns nonzero: it cannot yet establish provisioning readiness. Every permission family from `access-matrix.csv` remains explicitly `UNVERIFIED`; these rows are requirements, not observed denials. Tool versions, permissions simulation, service-role trust, quotas, live network overlap, image/shape compatibility, pricing/eligibility, and provider pairing feasibility still need integration into this entry point. Scripts `10_provision_net.sh` and `50_delete_net.sh` now implement the foundation plan/apply/destroy lifecycle with their own identity/inventory guards. The managed circuit uses separate OCI-proposal, AWS-acceptance, and attachment-routing phases. `20_provision_infra.sh` and `40_delete_infra.sh` now implement the separate workload lifecycle; see [infra instructions](../terraform/infra/README.md). For the implemented connectivity driver, see [VM login and testing](VM_TEST.md). Flow-log correlation and the billing entry point remain outstanding.

Exit codes: `2` missing/invalid local setup; `3` identity target mismatch or root identity; `4` observed access denial; `5` remaining unverified checks. If several conditions exist, they take precedence in that order. Always read the report for all findings. A signed read proves only that particular read succeeded.

## OCI profile access

Select an existing profile from `~/.oci/config`; no credential duplication is needed. List only its profile names, without cloud requests:

```bash
./scripts/00_validate_access.sh --list-oci-profiles
```

Set these in `.env` using your profile name and lab compartment. The tenancy comes from the profile:

```dotenv
OCI_CLI_PROFILE=DEFAULT
OCI_REGION=us-ashburn-1
OCI_COMPARTMENT_OCID=ocid1.compartment.oc1..replace_me
```

Leave the individual OCI credential fields blank. In profile mode the validator takes credentials and tenancy from the selected profile and removes credential environment overrides from its OCI subprocess. It checks required profile fields and referenced key files locally, including in `--local-only` mode. Profile existence does not prove authentication. Optionally set `OCI_EXPECTED_TENANCY_OCID` as an independent check: a mismatch prevents the OCI request. Region and compartment select where this lab runs.

`OCI_CLI_CONFIG_FILE` optionally selects a different config file. Set `OCI_CLI_AUTH=security_token` for a session-token profile; otherwise authentication defaults to `api_key`. Missing or expired sessions require your normal OCI sign-in flow. Explicit API-key fields remain supported when no profile is selected. See [Oracle's CLI environment and profile settings](https://docs.oracle.com/en-us/iaas/Content/API/SDKDocs/clienvironmentvariables.htm).

## AWS account access

Once account sign-in works, follow [IAM_SETUP.md](IAM_SETUP.md) to grant the demo user's service access and precreate the three lab roles. It includes the JSON policies and console steps for this account.

The management account root user cannot use the console's Switch Role feature. Sign in with a non-root management-account identity that has `sts:AssumeRole` permission on the member account's access role. The target role must also trust that identity/account. For a member account **created through AWS Organizations**, the default role is `OrganizationAccountAccessRole`, unless a different role name was chosen. Invited accounts do not automatically receive that role.

Use the **new member account ID**, not the management account ID, in Switch Role. Once switched, confirm the console shows the member account before configuring lab access. If role assumption succeeds but creating an IAM user fails, that is a separate authorization issue: inspect the error and applicable identity policies, permissions boundaries, and organization controls. No IAM grants are modified by this project.

An IAM user in the member account is not required for this validator. An IAM Identity Center profile or a role profile can provide temporary access. For an organization using IAM Identity Center, configure and log in to a profile assigned to the lab account:

```bash
aws configure sso --profile interconnect-lab
aws sso login --profile interconnect-lab
aws sts get-caller-identity --profile interconnect-lab
```

Identity Center requires an existing setup and account assignment; `aws configure sso` does not create these. Alternatively, configure an AWS CLI role profile using an existing non-root source profile and the member account's role ARN. Follow your authentication method's MFA requirements. This starter does not directly implement `AWS_PROVISION_ROLE_ARN` assumption: put the target role in your CLI profile and leave that variable blank.

Install AWS CLI v2 using [AWS's macOS installation instructions](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html). A browser console login alone does not authenticate this script.

In the local `.env`, set these first:

```dotenv
AWS_PROFILE=interconnect-lab
AWS_EXPECTED_ACCOUNT_ID=123456789012
AWS_REGION=us-east-1
```

Replace the example ID with your member account's 12-digit ID. Leave the explicit AWS key fields blank when using a profile. Fill the OCI authentication and compartment fields locally to enable the OCI signed read; complete the remaining fields as setup progresses. Do not paste credentials into chat. Blank `.env` entries preserve nonempty inherited environment values, so remove inherited key variables if selecting profile mode.

The dotenv parser accepts `KEY=value`, quoted values, and comments. It rejects unknown/duplicate keys, shell substitutions, and escape sequences; it never sources the file. Use literal paths or `~`; relative key paths resolve from the project folder.

AWS references: [Switch Role restrictions](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_switch-role-console.html), [member-account role access](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_accounts_access-cross-account-role.html), [IAM Identity Center CLI setup](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html).

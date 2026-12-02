# AWS setup once, then reuse it

The main simplification is to keep AWS account access and IAM outside the daily create/delete loop. For this working lab, retain `lab-user`, CLI profile `interconnect-lab`, its two attached policies, and the three service/test roles. Neither Terraform stack owns or deletes them. Infra undo/redo should require no AWS console work and no new access key.

## Initial account access

Complete the new account's signup/payment/verification first. For the existing Organizations-created lab account, use the authorized management-account IAM or federated administrator session to switch into **OrganizationAccountAccessRole**, account **892954364430**. An account-root console session cannot switch roles; sign in through an authorized IAM/federated identity instead. [AWS role switching instructions](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_switch-role-console.html).

Use that administrative session for the manual `lab-user` and three-role setup in [IAM_SETUP.md](IAM_SETUP.md). The current demo uses direct attachments of `PowerUserAccess` and `InterconnectLabIAM` to `lab-user`. A group can hold those two policies for multiple lab operators later; copying permissions is unnecessary for repeat infra runs. The three service/test roles remain distinct from the user's policy attachments. No role or permission change was made by the automation.

## Configure the CLI once

The macOS installation used for the lab is:

```bash
brew install awscli
aws configure --profile interconnect-lab
# Enter the lab-user key interactively, region us-east-1, output json.
aws sts get-caller-identity --profile interconnect-lab
```

Expected identity is account `892954364430` and `arn:aws:iam::892954364430:user/lab-user`. `.env` needs the profile name and expected account, plus the precreated role ARNs; leave explicit AWS key fields and `AWS_PROVISION_ROLE_ARN` blank. Keys remain in the local CLI credential store. A console role switch does not change the CLI profile's identity. [AWS named-profile configuration](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html).

The deployed demo uses `LAMBDA_RESERVED_CONCURRENCY=-1`. Its account quota is 5 concurrent executions, so it cannot reserve one execution while leaving the AWS-required 100 unreserved. Keeping the existing cap avoids a quota-increase detour for this small serial test. If the account quota is raised above 5, explicitly revisit the function limit; the wrapper refuses uncapped demo mode in a larger account. [AWS concurrency rules](https://docs.aws.amazon.com/lambda/latest/dg/configuration-concurrency.html).

## Every subsequent run

```bash
aws sts get-caller-identity --profile interconnect-lab
./scripts/20_provision_infra.sh --plan-only
./scripts/20_provision_infra.sh --apply
./scripts/20_provision_infra.sh --check
```

The net state must already be healthy. The wrapper reads profile credentials, validates the actual account, reuses roles, builds the Lambda archive, and produces one saved Terraform plan for both clouds. The AWS managed-interconnect acceptance is also Terraform-managed; only copying OCI's activation key is manual on a new circuit.

Keep the network between short infra rehearsals if desired, while accounting for its circuit cost. Use the infra destroy/recreate sequence in [REPRODUCE.md](REPRODUCE.md); avoid rebuilding the account, user, roles or interconnect each time. Fully tear down net when finished with the lab.

A future team-oriented bootstrap could package the operator-owned IAM setup as a separately reviewed administrative template. It would need explicit authorization and ownership separate from the two Terraform stacks. This run reuses the already working IAM setup and introduces no new IAM provisioning path.

# AWS lab-user access setup

These instructions are for lab account **892954364430**, user **lab-user**, region **us-east-1**, and function **oci-interconnect-echo**. The JSON files contain account/resource identifiers, not credentials. Apply these changes manually while switched into the lab account as `OrganizationAccountAccessRole`. Keep your CLI profile `interconnect-lab` pointing at `lab-user`.

## 1. Attach the existing service-access policy

In **IAM → Users → lab-user → Permissions → Add permissions → Attach policies directly**, select **PowerUserAccess** and add it. Its ARN is:

```text
arn:aws:iam::aws:policy/PowerUserAccess
```

This is a pragmatic demo-account setup with broad service create/read/update/delete access throughout the account, across regions. It is not a least-privilege policy or restricted to lab tags. It includes `sts:AssumeRole` and service access such as EC2, Lambda, logging, Direct Connect, and Cloud Control. IAM, Organizations, and account administration are largely excluded, with exceptions including service-linked-role management. It does not supply the lab's `iam:PassRole` and simulator permissions. Existing explicit denies, organization policies, permissions boundaries, resource policies, and service prerequisites can still prevent an operation.

If you only want to validate identity today, no additional policy is needed for `sts:GetCallerIdentity`. Attach the policies here when preparing `lab-user` to operate the demo. A future least-privilege replacement must be derived from the actual pinned Terraform resources and verified API inventory; that implementation is still pending.

## 2. Create and attach the IAM supplement

Open **IAM → Policies → Create policy → JSON**. Paste the contents of [iam/lab-user-iam.json](iam/lab-user-iam.json). Name the policy **InterconnectLabIAM** and create it. Return to **Users → lab-user → Permissions → Add permissions → Attach policies directly**, select **InterconnectLabIAM**, and add it.

The supplement permits policy simulation for this user and the test role, read-only inspection of the three named roles and lab policy documents, and passing each service role only to its intended service. It does not grant creation/editing of IAM users, custom roles, policies, or policy attachments. `PowerUserAccess` already grants broad STS operations; the supplement does not narrow those grants. The test role's own trust policy controls who may assume it.

These two policies are attached to `lab-user`. Do not attach the service-role permissions below to the user.

## 3. Precreate the three lab roles

Remain in the administrator console session. For each role, open **IAM → Roles → Create role → Custom trust policy** and paste its trust JSON from the table. Continue without selecting a managed permissions policy, create the role with the exact name shown, then open that role's **Permissions → Add permissions → Create inline policy → JSON** and paste its permissions JSON. Give its inline policy the same name as the role plus `Permissions`.

| Role name | Custom trust JSON | Inline permissions JSON | Purpose |
|---|---|---|---|
| `InterconnectLabLambdaExecution` | [lambda-trust.json](iam/lambda-trust.json) | [lambda-permissions.json](iam/lambda-permissions.json) | Lambda can write its own function logs |
| `InterconnectLabTest` | [test-trust.json](iam/test-trust.json) | [test-permissions.json](iam/test-permissions.json) | `lab-user` obtains temporary credentials that can invoke only the echo function |
| `InterconnectLabFlowLogs` | [flow-logs-trust.json](iam/flow-logs-trust.json) | [flow-logs-permissions.json](iam/flow-logs-permissions.json) | VPC Flow Logs can deliver logs for this account/region |

Create these roles with the default `/` path. Custom paths/names require matching ARN changes in the supplement and `.env`. The test trust names the existing `lab-user` exactly. The flow-log trust checks the source account and regional flow-log ARN.

Terraform must create the log groups before the function/flow-log delivery uses them. The logging roles deliberately omit `logs:CreateLogGroup` because log-group lifecycle belongs to Terraform. The implemented Terraform uses these exact names (or update these policies first):

```text
/aws/lambda/oci-interconnect-echo
/aws/vpc/oci-aws-interconnect-lab
```

## 4. Configure the role references

After creating the roles, add/update these fields in the local `.env`:

```dotenv
AWS_PROFILE=interconnect-lab
AWS_EXPECTED_ACCOUNT_ID=892954364430
AWS_AUTHZ_POLICY_SOURCE_ARN=arn:aws:iam::892954364430:user/lab-user
AWS_LAMBDA_EXECUTION_ROLE_ARN=arn:aws:iam::892954364430:role/InterconnectLabLambdaExecution
AWS_TEST_ROLE_ARN=arn:aws:iam::892954364430:role/InterconnectLabTest
AWS_VPC_FLOW_LOG_ROLE_ARN=arn:aws:iam::892954364430:role/InterconnectLabFlowLogs
```

Keep `AWS_PROVISION_ROLE_ARN` and explicit AWS credential fields blank when using this CLI profile. Role references are not proof the roles exist or their policies are correct.

## 5. Verify from the terminal

These commands read AWS metadata only:

```bash
aws sts get-caller-identity --profile interconnect-lab
aws ec2 describe-vpcs --region us-east-1 --profile interconnect-lab --query 'Vpcs[].VpcId'
aws iam get-role --role-name InterconnectLabLambdaExecution --profile interconnect-lab --query 'Role.Arn'
aws iam get-role --role-name InterconnectLabTest --profile interconnect-lab --query 'Role.Arn'
aws iam get-role --role-name InterconnectLabFlowLogs --profile interconnect-lab --query 'Role.Arn'
./scripts/00_validate_access.sh
```

Use this simulation to check the modeled Lambda role handoff without provisioning anything:

```bash
aws iam simulate-principal-policy \
  --profile interconnect-lab \
  --policy-source-arn arn:aws:iam::892954364430:user/lab-user \
  --action-names iam:PassRole \
  --resource-arns arn:aws:iam::892954364430:role/InterconnectLabLambdaExecution \
  --context-entries ContextKeyName=iam:PassedToService,ContextKeyValues=lambda.amazonaws.com,ContextKeyType=string \
  --query 'EvaluationResults[].{Action:EvalActionName,Decision:EvalDecision,MissingContext:MissingContextValues}'
```

Expect `allowed` with no missing context. Simulation does not prove live permissions, service trust, quotas, provider compatibility, or eligibility. The starter validator currently checks only AWS identity and local role-field presence; it does not yet execute the role/simulation commands above. No IAM changes are made by the validator.

Billing access and Cost Explorer enablement can have separate prerequisites. Do not treat a billing access failure as a reason to skip teardown.

## Evidence and remaining work

The operator created and attached these policies/roles manually. The agent subsequently verified the three role ARNs/trust documents through read-only IAM calls. Terraform successfully created the Lambda, endpoint, and flow logs using the supplied roles. The successful resource creation does not establish that the remote test-role invocation or every future delete/billing action is authorized. No IAM grants were changed by automation. Broad `PowerUserAccess` remains a pragmatic demo choice; a future least-privilege replacement requires a separate policy review.

For the simpler repeat workflow, see [AWS_QUICKSTART.md](AWS_QUICKSTART.md). Retain the existing user/profile/roles across infra teardown/recreation; no new key or role switch is needed for an already working CLI profile.

References: [PowerUserAccess contents](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/PowerUserAccess.html), [PassRole scoping](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_passrole.html), [simulator access](https://docs.aws.amazon.com/IAM/latest/UserGuide/permissions-required_policy-simulator.html), [Lambda execution role](https://docs.aws.amazon.com/lambda/latest/dg/lambda-intro-execution-role.html), [flow-log delivery role and trust](https://docs.aws.amazon.com/vpc/latest/userguide/flow-logs-iam-role.html).

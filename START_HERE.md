# Original implementation brief (historical)

For the current implemented workflow and observed rehearsal results, use [docs/REPRODUCE.md](docs/REPRODUCE.md), [docs/NETWORK_STATUS.md](docs/NETWORK_STATUS.md), and [docs/INFRA_STATUS.md](docs/INFRA_STATUS.md). The text below preserves the original brief.

Implement the lab described in `PLAN.md` in this project directory.

Read the entire plan and the local configuration contract in `.env.example`. I will populate `.env` locally and add IAM permissions manually. Never print credentials or copy them into Terraform resource arguments, VM user data, reports, or chat. Do not create or modify operator IAM grants. Reuse the precreated Lambda execution role, probe role, and flow-log role specified in the environment.

Build the seven numbered scripts named in the plan, with separate Terraform `net` and `infra` stacks and independent states. Use Terraform for every cloud resource creation, update, and deletion. CLI/SDK operations may authenticate, read/discover, observe, obtain temporary credentials, invoke the test Lambda, and query billing; they must not create or delete infrastructure. Do not hide provisioning in `local-exec`, `remote-exec`, or a shell command invoked by `terraform_data`.

Start by resolving the managed-interconnect create/accept workflow with pinned Terraform provider schemas and lifecycle behavior. Validate the OCI resource fields, activation-key handoff, asynchronous create waiters, destroy order, and AWS free-tier configuration. The existence of a resource name alone is not proof that one cross-provider apply can pair both sides. Keep the two top-level states, but use explicit Terraform phases within `net` if the verified lifecycle requires them. If a provider gap prevents Terraform-only provisioning, explain the precise gap and stop before incurring network charges; do not substitute CLI provisioning without a new decision from me.

Implement and locally verify the project, permission report, dry-run/plan mode, tests, and cleanup behavior. When `.env` is populated, run `00_validate_access` and report missing, denied, and unverified permissions so I can add them. Show the concrete Terraform plan, identity targets, and current cost estimate before the first live apply. Do not assume this planning package authorizes immediate cloud provisioning.

Deliver working scripts, reproducible Terraform, a concise runbook, meaningful local tests, and evidence from any live stages actually executed. Distinguish implemented, locally validated, and live-tested work. Never report a zero bill or completed cleanup solely because a billing query returned no rows.

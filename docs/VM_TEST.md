# Log in to the OCI VM and invoke Lambda privately

The infra undo/redo completed successfully. The operator then logged into the recreated VM, confirmed cloud-init finished and `Probe ready`, and ran a successful one-request private Lambda echo test on December 1, 2026. The interconnect remains running by explicit request.

## Find the current VM

At the successful test:

| Setting | Value |
|---|---|
| OCI region | US East (Ashburn), `us-ashburn-1` |
| Compartment | `admin` |
| Instance name | `oci-aws-interconnect-lab-probe` |
| Availability domain | `xqpC:US-ASHBURN-AD-1` |
| SSH user | `opc` |
| Public management IP | `157.151.242.89` |
| Private OCI IP | `10.55.1.119` |
| AWS endpoint private IP | `10.44.1.153` |
| Lambda function | `oci-interconnect-echo` |

The current instance ID is `ocid1.instance.oc1.iad.anuwcljtic2wo2qcz2marpf5sil3wy3uhlnkxo2qjyeqmpcexi65ncvuxwhq`. In the OCI console select Ashburn, Compute → Instances, compartment `admin`; clear status/name/availability-domain filters if necessary. The first VM was terminated during the rehearsal, so do not look for its old ID/address.

These addresses can change after another infra recreation. Read the current output and generate the login command instead of hardcoding an old IP:

```bash
# On the Mac, from the project directory:
terraform -chdir=terraform/infra output -json infra
./scripts/30_test_connectivity.sh --show-login
```

The second command prints the exact current SSH command without connecting or issuing cloud requests. Copy and run that printed command.

## First SSH login and host identity

Use the private key already configured by `SSH_PRIVATE_KEY_PATH`; this lab currently uses `/Users/agregory/.ssh/id_rsa`. The uploaded public key must match it. The printed command uses only that identity, disables agent forwarding, saves lab host trust under ignored `state/infra/known_hosts`, and prompts for first-use verification.

Compare a new host-key fingerprint through a trusted OCI console/boot-log path before accepting it. OCI's [console history instructions](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/displayingconsole-capturing.htm) describe viewing recent serial boot output; the current console flow may first require an instance console connection. Look for the boot log's SSH host-key fingerprints if emitted by the image. The serial-console connection server's fingerprint is a different key from the VM's SSH host key. If the VM's fingerprint is unavailable, establish it through a trusted administrator/console path rather than treating a network key scan as proof. See Oracle Linux's [known_hosts guidance](https://docs.oracle.com/en/operating-systems/oracle-linux/openssh/openssh-WorkingWithknownhosts.html).

For the completed test, the operator had already logged in using a saved host entry. That existing local entry was copied into `state/infra/known_hosts`; no network key scan or automatic trust acceptance was used. Automated tests use strict host checking and refuse an unknown/changed key.

An illustrative login with today's address is:

```bash
ssh -i /Users/agregory/.ssh/id_rsa \
  -o UserKnownHostsFile="$PWD/state/infra/known_hosts" \
  -o StrictHostKeyChecking=ask \
  opc@157.151.242.89
```

Direct SSH currently allows the operator's configured public IPv4 `/32`. Public SSH from OCI Cloud Shell uses a different source and is not covered by that rule. A Cloud Shell serial-console connection is a separate access path; it is not required for the normal Mac-to-VM SSH login. Make any network-rule changes through a reviewed Terraform plan.

## Check bootstrap on the VM

At the `opc@oci-aws-interconnect-lab-probe` prompt:

```bash
sudo cloud-init status --wait
# Expected: status: done

test -f /opt/interconnect/bootstrap-complete && echo "Probe ready"
# Expected: Probe ready

/opt/interconnect/venv/bin/python -c 'import boto3; print(boto3.__version__)'
# Expected: 1.42.0
```

These first two checks were run successfully by the operator. Cloud-init installed the pinned, hashed SDK dependencies and probe code. There are no AWS credentials in user data or the VM image. Do not run `aws configure` or save provisioning credentials on this VM.

If bootstrap failed, inspect `sudo tail -n 80 /var/log/cloud-init-output.log` and the cloud-init status. Fix the bootstrap source/redeploy through Terraform rather than silently treating a partially installed VM as ready.

## Make the authenticated private test call

Leave the VM session open if desired and use a second Mac terminal, or run `exit` to return to your Mac. From the project directory:

```bash
./scripts/30_test_connectivity.sh --check-bootstrap
./scripts/30_test_connectivity.sh --count 1
```

The helper:

1. Reads the current Terraform outputs and verifies the account/compartment and ready network contract.
2. Reads the actual available Lambda endpoint and its ENIs, requiring the expected VPC/subnet.
3. Assumes `InterconnectLabTest` locally through profile `interconnect-lab` for a 900-second session.
4. Sends only those temporary test-role credentials to the probe over SSH stdin. It never sends the provisioning user's keys, writes credentials to disk, or places them in a command argument.
5. Calls the regional endpoint-specific Lambda API hostname with normal TLS verification, after resolving it on the VM and checking its private addresses against the approved ENIs.
6. Verifies the echoed nonce, base64 payload, SHA-256 hash, function ARN, request ID and response count. It saves a sanitized report under ignored `artifacts/`.

Successful output:

```text
Verified 1 private-endpoint echo responses. Report: .../artifacts/<timestamp>-private-echo.json
A subsequent read-only check observed accepted TCP 443 traffic in both directions; see [FLOW_LOGS.md](FLOW_LOGS.md).
```

The operator's successful report is [20261201T231521Z-private-echo.json](../artifacts/20261201T231521Z-private-echo.json). It reports `ECHO_VERIFIED` against the endpoint-specific hostname with private address `10.44.1.153`. A successful echo is recorded separately from CloudWatch flow-log correlation; the helper does not claim to have collected that correlation.

Inspect the newest test on both sides:

```bash
./scripts/31_show_flow_logs.sh --latest --cloud both --wait 600
# Or choose --cloud aws / --cloud oci to inspect one side.
```

Repeat the configured ten small requests with:

```bash
./scripts/30_test_connectivity.sh
```

## Optional DNS/TLS checks from the VM

For the currently deployed endpoint:

```bash
LAMBDA_HOST=vpce-0bbebf917fffb597c-rl9dhr30.lambda.us-east-1.vpce.amazonaws.com
getent ahostsv4 "$LAMBDA_HOST"
# Expected addresses must be the approved endpoint ENIs; currently 10.44.1.153.

timeout 15 openssl s_client \
  -connect "$LAMBDA_HOST:443" \
  -servername "$LAMBDA_HOST" \
  -verify_hostname "$LAMBDA_HOST" \
  -verify_return_error \
  -CAfile /etc/pki/tls/certs/ca-bundle.crt </dev/null
```

DNS/TLS checks do not invoke Lambda. An unsigned `curl` call is not the IAM-authenticated echo test. Do not replace this hostname with a bare IP or the default public Lambda endpoint. The public VM address is for SSH/bootstrap; the invocation uses the private endpoint address and existing cross-cloud routes.

## Common failures

| Symptom | Check |
|---|---|
| VM missing in console | Ashburn region, `admin` compartment, current instance ID, cleared filters |
| SSH timeout | Current management IP, operator IPv4 `/32`, SSH route and rule; Cloud Shell's public source differs |
| `Permission denied (publickey)` | User `opc`, the private key matching the uploaded public key, and local key permissions |
| Unknown/changed SSH host key | Verify the replacement VM through the trusted channel; do not disable host checking |
| Bootstrap marker missing | cloud-init status/output and package-repository access |
| AssumeRole/access failure | CLI identity, existing test-role trust and invoke policy; grant IAM manually |
| DNS/private-IP mismatch | Fresh Terraform outputs/ENIs after recreation, endpoint-specific regional hostname |
| Invocation timeout | BGP/routes, endpoint SG TCP 443 from the OCI subnet, endpoint/ENI availability |
| Echo verification failure | Correct function/package and matching nonce/payload/hash/function identity |

The script suppresses credential-bearing/raw remote errors. Its invocation count is bounded and it creates no cloud infrastructure. Infrastructure changes remain Terraform-owned. For teardown/recreation see [REPRODUCE.md](REPRODUCE.md).

For console/CLI flow-log lookup, field meanings, and the observed accepted traffic, see [FLOW_LOGS.md](FLOW_LOGS.md).

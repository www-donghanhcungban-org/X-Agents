# OCI Auto VPS — v0.4 development preview
Local Vietnamese dashboard, assisted Oracle signup, PAYG checklist, CLI provisioning, Docker Compose and optional SMTP/Telegram notification. No automatic Oracle account submission, verification bypass or mass account creation. Official signup is completed by the account owner. Signup form values stay in the browser; ZIP must be verified by the user. No real personal information in this public repository.

## Docker (Linux)
Create data and oci directories, copy config.example.json to data/config.json, copy .env.example to .env and set a strong unique DASHBOARD_TOKEN (openssl rand -hex 32). Place the authorized OCI config and API key in oci/; set key_file in that config to /home/app/.oci/your-key.pem and place the SSH public key in data/ with ssh_public_key_file set to /data/your-key.pub. Grant UID 10001 only the access it needs; never publish those files.
Run docker compose up --build -d and open http://127.0.0.1:8080. For remote access use SSH port forwarding, not a public dashboard port. Start/Stop requires token. No unattended auto-start after a container restart; inspect state first.

## CLI
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp config.example.json config.json
python worker.py
python worker.py --preflight
python worker.py --apply

## Safety
Verify actual current PAYG, pricing, tenancy-wide remaining free CPU/RAM/storage and network/image eligibility in Console. Enter remaining verified allowances and timezone-aware verified_at_utc (UTC ISO 8601); confirmation expires after 24h. Local guard is not a billing guarantee. Default dry-run and zero allowance fail closed. A single host and configuration directory only. The paid-tenancy policy caps manual allowances at 3,000 OCPU-hours, 18,000 GB-hours and 200 GB combined boot/block storage, with a conservative 744-hour forecast (not actual billing). Verify all usage, including other compartments, volumes and services, before entering remaining allowance. Free-only accounts have different allowances. Do not reset uncertain/submitted/stopped state blindly: inspect OCI first. Stop during submission can leave uncertain state. Notifications distinguish launch accepted and Running with public IP. Neither verifies SSH. No live cloud testing, automatic billing check, automatic ZIP lookup, or automatic signup yet.

## Read-only discovery and monitoring
```sh
python discovery.py --profile DEFAULT --compartment <compartment-ocid>
python monitor.py
```
Use discovered IDs in config.json; verify image, subnet, region and price before applying. On Docker use docker compose exec dashboard python /app/discovery.py (or monitor.py with --config /data/config.json --state /data/state.json). Discovery only lists existing resources. Monitoring never creates resources. The worker observes Running plus public IP for up to ten minutes after accepted launch, then exits; later status checks are read-only.

## Registration
The local dashboard prepares a single owner's genuine signup data; submit on Oracle's official website and complete the bank, identity, terms and PAYG checks yourself. Do not commit registration data or credentials. No automatic postal lookup or remote browser control is included yet.

## Local signup assistant (registration.py)

Run on a desktop with a visible browser, not in the headless Docker service:

```bash
python -m pip install playwright python-dotenv
python -m playwright install chromium
python registration.py --self-test
python registration.py --init
# edit ~/.config/oci-auto-vps/.env.registration locally
python registration.py --check
python registration.py
```

The private configuration is created with mode 0600. Fill the true owner information, confirm eligibility, and supply a verified five-digit postal code or a locally verified official CSV (columns ward,city,postal_code,source). The assistant opens a dedicated Chromium profile and fills recognized empty non-payment fields on the official signup origin when you press Enter. Review the country and permanent home region before submitting. No automatic account submission, payment autofill implementation, email verification, or PAYG upgrade. Complete those steps in the official interface; browser-native payment autofill may be used if available. Never store PAN, CVV, OTP or passwords in dotenv or Git. The profile is outside the repository and must remain private. The form selectors have not been tested on live Oracle pages; custom widgets and changed labels require manual handling. No retries of account creation.


## Provisioning recovery and verification (v0.4)

- `--preflight` uses read-only OCI calls to confirm the configured home region, availability domain, subnet availability/public-IP eligibility and A1 image compatibility. It does not check billing, capacity, routing/firewalls, SSH or IAM permissions for launch.
- `--apply` persists a private state file before submission, explicitly disables SDK launch retries, and binds the request to the tenancy, region, shape, subnet, image and actual SSH public key. Capacity and rate-limit retries reuse the same token and stop at the token's 24-hour window or the allowance verification deadline. Any ambiguous failure remains uncertain.
- `python worker.py --config /path/to/config.json --reconcile` only lists instances in the configured compartment; it adopts exactly one instance tagged with the saved job token, updating local state. Name-only, missing or multiple matches require manual review. It never creates, deletes or changes cloud resources. An empty list is not proof of a failed launch. Use `monitor.py` for lifecycle and IP checks.
- State and lock files are beside the resolved config file, not the shell's current working directory. Relative SSH public-key paths are config-relative. Keep a private local directory on a Linux filesystem; this is not distributed locking.
- **Upgrade warning:** v0.3 state does not bind the real tenancy or SSH key and has no token timestamp. v0.4 intentionally refuses legacy state. Preserve it, inspect the Oracle Console and billing, and only prepare a separate clean job directory after manually confirming it is safe. Never discard an uncertain job to force another launch.

Oracle references (verify the current terms for your account):
- [Free Tier resources and home-region volume limits](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
- [Cloud price list, paid A1 allowances](https://www.oracle.com/cloud/price-list/)
- [Python SDK ComputeClient and retry-token lifetime](https://docs.oracle.com/en-us/iaas/tools/python/latest/api/core/client/oci.core.ComputeClient.html)

## Offline tests

`python -m unittest -v` covers validation, state persistence, duplicate prevention, retries, reconciliation, preflight and monitoring. `python registration.py --self-test` covers signup helper logic. No live launch, account creation or billing validation is performed by CI.

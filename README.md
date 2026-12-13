# OCI Auto VPS — MVP

CLI Linux provisioning worker for an existing authorized OCI account. No signup automation. Default is dry-run. No cloud resources are created without --apply and explicit manual verification of PAYG, current pricing, remaining tenancy-wide allowances (including existing volumes), network and image eligibility. The local guard is not a billing guarantee. Use a dedicated least-privilege OCI profile. Never commit private keys or config.json.

## Setup
```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp config.example.json config.json
```
Fill OCI IDs from Console, supply a public SSH key path, and verify current allowances independently. Set verified_free_* to remaining amounts, not advertised totals. Set confirmed_payg_and_zero_cost only after verification.
```sh
python worker.py
python worker.py --apply
```
Run on a single Linux host and working directory. State and lock prevent concurrent execution there; do not run other provisioners. On an ambiguous outcome the worker stops; reconcile in OCI Console before any manual reset. Do not delete state to retry blindly. Successful submission is not proof of Running or SSH. No dashboard, notifications, automated cost verification or live OCI test yet.

This replacement branch preserves the original X-Agents history. Review before merging into main.

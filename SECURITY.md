# Security

Report a vulnerability privately to the maintainers. Do not open a public issue that includes keys, patient data or a working exploit.

- Provider keys are encrypted with `CLINESTRA_MASTER_KEY` and never returned. Production mode refuses a master key stored next to the database.
- Outbound AI defaults to `send_patient_identifiers: false`. An external model route also needs `inference_geo`.
- `CLINESTRA_DEV_AUTH=1` trusts identity headers. Use it on localhost only.
- Do not commit `*.db`, `*.key`, `keys.json` or `.env*`.

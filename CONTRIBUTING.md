# Contributing

Contributions are welcome under the Apache License 2.0 (inbound = outbound).

- Open an issue first for anything larger than a small fix.
- Keep the runtime standard-library only (Python) so it installs nowhere and runs everywhere.
- Add or update tests: `cd fabric && python3 -m unittest discover -s tests`.
- Validate infrastructure changes: `bicep build infra/main.bicep`. Test the scripts: `infra/scripts/scripts.test.sh` (needs `jq`).
- Never commit secrets, organization names, project names, host names or personal data. Use placeholders such
  as `YOUR_ORG`.
- Sign off your commits (`git commit -s`) to certify the Developer Certificate of Origin.

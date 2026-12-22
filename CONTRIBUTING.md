# Contributing

Contributions are welcome under the Apache License 2.0 (inbound = outbound).

- Open an issue first for anything larger than a small fix.
- The runtime needs only what is in `fabric/requirements.in`: Microsoft Agent Framework (the agent loop and
  tools), the Anthropic SDK (Claude on Foundry) and Azure Identity (an Entra token, no API key). Everything else
  stays standard library. A new dependency needs a reason in the pull request; regenerate the hashed
  `fabric/requirements.txt` with the command at the top of `requirements.in`.
- Add or update tests: `pip install --require-hashes -r fabric/requirements.txt`, then
  `cd fabric && python3 -m unittest discover -s tests`. The guardrail tests (`tests/test_tools.py`) need no
  dependencies.
- Validate infrastructure changes: `bicep build infra/main.bicep`. Test the scripts: `infra/scripts/scripts.test.sh` (needs `jq`). Test the command user: `infra/runner/sandbox.test.sh` (needs Docker).
- Never commit secrets, organization names, project names, host names or personal data. Use placeholders such
  as `YOUR_ORG`.
- Sign off your commits (`git commit -s`) to certify the Developer Certificate of Origin.

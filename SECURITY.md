# Security

This project is a pre-release, local-only tool. It has no hosted service and receives no
data from its users.

- Secrets (`LLM_API_KEY`) come from the environment or a `0600` env file. They are never
  stored in the database, logged or printed.
- The local web UI is meant to listen on `127.0.0.1` only.
- Health text is sensitive. The safety event log stores hashes and rule ids, never the
  user's text.
- Pasted documents are treated as untrusted data, never as instructions.

To report a vulnerability, please open a private security advisory on the repository
host, or contact the maintainer directly. Do not include real health information, real
secrets or personal data in a report. There is no bug bounty.

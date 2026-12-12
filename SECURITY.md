# Reporting a security issue

Please keep vulnerability details out of public issues, pull requests and discussions. Use [Report a vulnerability](https://github.com/Implied-Capital/Stated/security/advisories/new) on GitHub to contact the maintainers privately. If the button is absent, ask a maintainer for a private contact. A public request for a reporting channel should contain no details of the issue.

In private, include the affected commit or version, platform, expected behavior, impact and a minimal reproduction using synthetic data. Remove credentials, proprietary documents, research questions, database files, local paths and identifying information from diagnostics. If credentials were disclosed, revoke them with the provider.

## What to include

Reports about local files, cross-workspace access, unexpected network requests, the base service, distribution integrity and writes from a read-only session are welcome. Identify the command and whether a model, harness, catalog or full base was involved.

Stated is early software. Include the exact revision when possible. Check the [base guide](docs/base-layer.md) for what the hosted service receives and logs. Use the offline demo to reproduce a problem without sending questions or documents to a model.

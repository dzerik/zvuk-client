# Security policy

Security fixes target the latest release on the current major line. Before the
first publication, report problems against the default branch.

## Automated checks

GitHub runs CodeQL for Python and Actions. Dependabot checks Python packages
and Actions weekly and can open security updates as advisories become available.
The dependency review check fails on new vulnerabilities of low severity or higher.

The [security workflow](.github/workflows/security.yml) audits a fresh resolution
of all extras, runtime, test and build dependencies on Python 3.11–3.14.
It runs daily, on pull requests, on pushes to main and before publication.
The audit blocks publication for any runtime or build vulnerability, including
transitive dependencies. It also blocks high, critical, unclassified and
fixable findings across all extras and test tools. Missing metadata, incomplete
scans and lookup failures fail the check.

A finding limited to optional or test dependencies produces a visible warning
only if a reviewed GitHub advisory confirms low or medium severity for that
package and version, and neither source lists a patch. The pull request
dependency review still blocks newly introduced vulnerabilities at low severity
or higher. Applications should audit their installed versions separately.

Advisory feeds may lag disclosure. Regression tests cover the HTTP response
handling associated with [CVE-2026-142228](https://github.com/advisories/GHSA-f8mw-528c-5fc8)
and [CVE-2026-142229](https://github.com/advisories/GHSA-43xr-r7wq-4q5v).
Use the default transport or a transport that preserves the raw response stream.

## Reporting a vulnerability

Use **Security → Report a vulnerability** on the repository when available.
If private reporting is unavailable, ask for a private contact in a new issue
without describing the vulnerability. Wait for a private channel before sharing
details. Include the affected version, Python and OS versions, expected impact
and a minimal reproduction with dummy values.

Do not attach tokens, cookies, QR codes, sign-in or playback URLs, account
responses, migration exports, session files or unfiltered logs. If a token
leaks, invalidate the session with the provider. The CLI's `logout` only removes
the selected local copy. It cannot revoke an already disclosed token.

## Local sign-in

The CLI saves a bearer token in plaintext. Keep the profile directory private.
Use `--local` only in a trusted working directory. Avoid shared, synced or
backed-up folders and terminal recording. POSIX permissions and the generated
Git ignore rule are safeguards. Anyone who can read the file can use the token.
On Windows restrict access to the folder using your account permissions.

The library does not automatically load CLI files. Pass credentials explicitly
to the Python client. Keep signed stream links out of logs even after expiry.

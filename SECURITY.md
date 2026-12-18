# Security policy

Security fixes target the latest release on the current major line. Before the
first publication, report problems against the default branch.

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

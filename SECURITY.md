# Security and privacy reports

KidGuard Local handles photographs of children, so a privacy defect is a security
defect here.

## Reporting privately

Please do not open a public issue for a vulnerability. Use GitHub's private
reporting: **Security → Advisories → Report a vulnerability** on this repository.
If that is unavailable, open a minimal issue asking for a private channel and
nothing else.

Include what you did, what happened, and what you expected. A proof of concept
against a throwaway data folder (`KIDGUARD_DATA_DIR=/tmp/kg-demo`) is ideal —
never against real photos of a real child.

## What counts as a vulnerability

- Any path that sends a vault original, or an un-stripped copy, off the machine.
- Any path that writes a photo or a finding to a third party without the parent
  asking for it.
- Path traversal, or evidence files written outside `data/`.
- Anything that lets a scanned page execute code in the app, or read files from
  the vault.
- Evidence bundles that can be altered without the notarised digest changing.

## What is not a vulnerability

- A scan finding nothing. Public indexes are incomplete by nature.
- A provider answering with a captcha. That is reported as a partial scan.
- Someone being able to view `data/` on a machine they already control. KidGuard
  is a local app with no user accounts by design; protect the disk with disk
  encryption.

## Supported versions

`main` only. Fixes land there; there are no backports.

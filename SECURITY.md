# Security

## Reporting a vulnerability

Please report security problems privately, through GitHub's private vulnerability reporting: the **Security** tab, then **Report a vulnerability**. Don't open a public issue or pull request for one.

A useful report says what is affected (a service, the gateway, the sign-in or the deploy), how to reproduce it, and what an attacker could do with it. Reports are read by the repository's owner, usually within a few days.

## Scope

In scope: the code in this repository and the site it runs, namuroh.com, including `auth.namuroh.com`.

Please don't:
- test against accounts you don't own, or try to guess passwords. Sign-in is rate-limited, and an account locks for a while after repeated failures;
- run denial-of-service or load tests;
- access, change or delete data that isn't yours.

Automated scans that respect those limits are fine.

## Supported versions

Only what runs in production is supported: the latest release built from `main`. There are no older release lines.

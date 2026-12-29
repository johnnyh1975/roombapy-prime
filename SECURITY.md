# Security

## Reporting a vulnerability

Please report a security issue in this library **privately**, not in a
public issue:
[Report a vulnerability](https://github.com/johnnyh1975/roombapy-prime/security/advisories/new)
on the repository's *Security* tab. A flaw in iRobot's service or app is
iRobot's.

You get an answer within 7 days. The fix is prepared in the advisory's
private fork, released to PyPI, and the advisory is published after the
release, with credit to you unless you prefer otherwise.

Only the **latest release** gets security fixes, the latest pre-release
as well while one is current.

Releases are published from GitHub Actions through PyPI's trusted
publishing, with no token stored anywhere; PyPI shows the attestation of
each file, and the GitHub release assets can be checked with
`gh attestation verify <file> -R johnnyh1975/roombapy-prime`.

## How credentials are handled

- **User name and password stay in memory** as long as the `CloudAccount` lives.
  It needs them to log in again when the login runs out, after about an hour.
  They go to iRobot's login service only and are never written or logged. What
  else is kept: [`docs/DATA_PRIVACY.md`](docs/DATA_PRIVACY.md).
- **Certificates are checked** on every connection. MQTT uses the root certificates of
  `certifi`; login and REST use those of the aiohttp session you pass in, normally
  Python's. `SSL_CERT_FILE` replaces both. This library has no switch to turn it off.
- **Redirects are not followed** by the login and by signed requests, so that password
  and session token stay with iRobot's host.
- **Downloads are unpacked up to 64 MiB**, so that a small file cannot fill the memory.
- **Secrets do not show when printed.** `CloudCredentials`, `ConnectionToken` and
  `RobotLoginEntry` leave their secret fields out of `repr()`. Signed addresses
  lose their signature in errors, and robot ids are shortened in the log.
- **Ids are encoded before they go into an address**, so that one with `/` cannot lead
  a request somewhere else; `.` and `..` are refused.
- **The examples and the tools** take the password from the environment or ask for
  it. Never pass it as an argument: it would stay in the history of your shell.
- **`--dump-config` of the tools** blanks known secrets. It cannot know every field of
  a model nobody has seen yet, so read the file before you share it.

The password of your iRobot account opens every robot on it. While you try things
out, a password you can change afterwards is a good idea.

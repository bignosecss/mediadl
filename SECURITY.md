# Security policy

## Supported versions

Security fixes are applied to the latest released minor version. Older
versions may not receive fixes.

| Version | Supported |
|---|---|
| 0.3.x | yes |
| < 0.3 | no |

## Reporting a vulnerability

Please report security issues privately through GitHub's private vulnerability
reporting:

<https://github.com/bignosecss/mediadl/security/advisories/new>

Do not open a public issue for a security problem. If private reporting is
unavailable, contact the maintainer through the repository and ask for a
private channel before sharing details.

Please include:

- a description of the issue and its impact,
- the affected version or commit,
- steps to reproduce, with secrets and personal data removed,
- any suggested fix.

You can expect an initial acknowledgement within a reasonable time. This is a
small project, so a specific response window cannot be promised.

## Do not share credentials

Never include cookies, browser profile data, `--cookies-from-browser` output,
tokens, or account details in a report, issue, pull request, log paste, or
manifest shared publicly. `mediadl` reads cookies locally and sends them only
to the site being accessed, but a copied manifest or command line can still
contain URLs and metadata you may not want to publish. Redact them before
sharing.

## Scope

In scope:

- the `mediadl` CLI and library code in this repository,
- handling of cookies, browser profiles, and request headers,
- path handling and file naming for downloads,
- dependency vulnerabilities that affect `mediadl` as distributed.

Out of scope:

- the terms-of-service or access-control policies of Pinterest, X, or any other
  site,
- vulnerabilities in yt-dlp, ffmpeg, or other upstream projects when they do not
  affect `mediadl` itself (report those upstream),
- content you do not have permission to download.

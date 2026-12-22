# Security

pdftunnel serves documents to the public internet, and has a panel to upload them. Its
promise:

- only switched-on documents are reachable, each under its own host name and address, and
  one with a start time not before that moment;
- the public process cannot change them;
- a document marked `access: true` is served only with a valid Cloudflare Access login;
- no public entry leads to the panel, and it has one password;
- the secrets (the tunnel token, the panel's password hash, the API token) never leave the
  container's environment: they are in no log line and on no command line.

A report that breaks any of these is what this policy is for. Two things are not, because the
documentation says them plainly: the public server reached on a mapped port, which bypasses
Cloudflare; and a panel that was put behind a tunnel entry or opened to the internet, which
the documentation forbids.

## Reporting a vulnerability

Report it privately through GitHub: the *Security* tab of the repository, *Report a
vulnerability*, or https://github.com/EduOnieva/pdftunnel/security/advisories/new.
Please do not describe it in a public pull request. Expect an answer within a week.

## Supported versions

The newest release only: `latest`, which is also the newest `X.Y` tag. A fix ships as a new
release. The weekly rebuild of the release tags picks up fixes in the base image and the
Alpine packages on its own, and the newest cloudflared: every build takes it from Cloudflare's
own image. A security fix for a Python package that is a patch update is merged and published
by a workflow once the tests pass; a bigger one waits for the maintainer. Older releases are
not rebuilt: the tag `1.1` stays as its last build.

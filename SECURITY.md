# Security policy

## Supported version

SimReplay is currently a research preview. Security fixes are applied to the latest commit on
`main`; no older release line is supported.

## Private reporting

Please use GitHub's private vulnerability-reporting flow for
[`matthew-zhao/simreplay`](https://github.com/matthew-zhao/simreplay/security/advisories/new).
Do not open a public issue containing:

- sealed-suite or private-bank material;
- credentials, signing keys, HMAC roots, or provider tokens;
- a sandbox escape or evaluator-isolation bypass;
- a release-signature or receipt-forgery technique; or
- an undisclosed reward exploit that could contaminate a private attack reserve.

Include the affected commit, reproduction steps, impact, and whether the issue is already public.
Please do not access data or systems beyond what is necessary to demonstrate the issue.

SimReplay is maintained by one person and does not currently promise a response-time SLA. Reports
will be acknowledged and triaged as capacity permits. A security-sensitive benchmark release will
not be described as official while a material unresolved issue is known.

## Non-security scientific issues

Incorrect simulator assumptions, questionable task realism, scoring disagreements, and ordinary
documentation errors should be reported through a normal GitHub issue without sensitive data.

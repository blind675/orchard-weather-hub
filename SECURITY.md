# Security Policy

## Reporting

Please report security issues privately through GitHub Security Advisories. Do not open a public issue containing credentials, session material, station data, or exploitable details.

## Deployment requirements

- Never commit `config.yaml`, `.env`, databases, raw responses, browser profiles, cookies, or tokens.
- Configure a strong `ORCHARD_INGEST_TOKEN` in both the cloud service and local collector.
- Use HTTPS for `/api/ingest`; non-local plain HTTP is refused unless explicitly overridden.
- Put the dashboard behind an authenticated reverse proxy, Cloudflare Access, or a private network such as Tailscale.
- The browser collector uses undocumented web behavior and may break when the upstream application changes. Prefer the official API when HMAC credentials are available.
- Stop on CAPTCHA or MFA; do not bypass either.

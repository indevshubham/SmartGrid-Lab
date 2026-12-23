# SmartGrid managed onboarding (local implementation)

The live pilot stays invite/provision-only. The new code is disabled unless `SMARTGRID_SAAS_ONBOARDING=1` is explicitly set in named OIDC mode. Do not turn it on on the public service before the independent review and remedial retest.

## Current flow

1. A person signs in with a trusted OIDC provider, verifies email and completes verified MFA. OIDC issuer, client audience, nonce, PKCE, signed ID token and recent authentication checks still apply.
2. A new verified subject receives a ten-minute server-side onboarding session, which has no access to meter data. It may create a workspace as owner or redeem a private, email-bound, single-use team invite. An existing authorized account continues to its existing workspace.
3. An owner can create a one-time invitation code for a verified address and the role analyst or viewer, see their company members and pending invites, cancel invitations, switch non-owner roles, or revoke a non-owner. Sharing the invitation is a deliberate owner action; no email is automatically sent. Each invitation expires after 24 hours.
4. A viewer can open saved analyses; an analyst can also upload; owners can manage the team and delete analyses. Each access request and data mutation uses the server-derived tenant; a browser cannot choose a different tenant ID. Revocation removes active sessions.
5. Invite/session tokens are stored as digests; verified emails in new member/invite records are AES-GCM-encrypted (email lookup digests and operational metadata remain in SQLite). Audit events hold opaque IDs rather than addresses or secrets. Backups and restores strip active and pending login sessions and outstanding invitations, which must be reissued after recovery.

Initial pilot limits: one workspace per provider subject, max 100 workspaces total and 25 active members plus open invitations per tenant, current CSV/retention/storage limits. No cross-workspace switching, self-service billing, ownership transfer, tenant deletion or owner-led reactivation of revoked subjects yet. These are deliberate launch-scope limitations, not production guarantees. Existing operator-provisioned users keep their access; a legacy member may be labeled without an email.

## Before enabling on a public domain

- Keep the independent audit/retest as the launch gate. Test a **separate** staging identity application, verified-email registration and mandatory MFA. Configure ZITADEL self-registration/verification there, and confirm `email` and boolean `email_verified` are present in its signed ID token. A provider that does not return these claims fails closed for onboarding. Do not bypass MFA or use unverified form addresses as identity.
- Register the exact HTTPS callback for the chosen domain, configure correct issuer and expected audience and run genuine new-user, intended invitee, revoked-user and restore tests in staging. Review provider registration and terms/privacy notice, account recovery, quotas and abuse monitoring.
- Select an owner-controlled domain with approved cost; configure DNS/TLS and exact hosting/identity settings. No domain or billing change was made by this local implementation.
- Approve customer-facing terms and privacy/retention/delete procedures, support, incident response, a second secure recovery-key custody arrangement and monitored backup rotation. Scope organization ownership approval before accepting real data.
- Enable the flag only after these checks and explicit go-live approval. Disable the flag to suspend new registration and team UI; already granted accounts remain managed through existing audited operator commands.

Tests: `OMP_NUM_THREADS=2 python -m unittest discover -s tests -v`. The local SaaS tests use only synthetic identities and a disposable SQLite database; they do not prove production identity-provider integration or replace an independent audit.

## Sample-only beta (2026-12-22)

The staging identity provider test completed new-user email verification, mandatory MFA, signed token validation and owner workspace creation. The local Mac needed its existing CA bundle (`SSL_CERT_FILE=/etc/ssl/cert.pem`); TLS verification remained enabled. Production uses its HTTPS container environment.

The hosted self-registration release is explicitly restricted to `SMARTGRID_SAAS_ONBOARDING=1` with `SMARTGRID_PUBLIC_BETA=1`: the real-file endpoint rejects every request without reading the body, and sample analysis requires an authenticated owner/analyst, a same-origin empty request, and rate limits. It generates 1,008 synthetic hourly observations on the server and saves only that sample. Existing workspace records are preserved and tenant-scoped. Private data entry is discouraged by the beta notice. Browser and automated tests confirmed the sample workflow and cross-workspace access gate. Real customer data still requires independent review and fixes; this beta is not production fault detection.

## Public trial (2026-12-23)

With explicit owner approval, `SMARTGRID_BETA_TEST_UPLOADS=1` enables user-supplied non-confidential test CSVs in public beta alongside the built-in sample. The user must affirm that the file is non-confidential test data. MFA, tenant scoping, owner/analyst permissions, upload limits, encryption and retention remain in place. This does not replace independent security review or approve confidential production data. Set the test upload flag to 0 to restore sample-only operation.

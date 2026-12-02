# Security notes

## In place
- Passwords: scrypt with a per-user salt. Session cookie: HMAC-signed, HttpOnly, SameSite=Strict, 8 hours, bound to a password version. Logout and password change end the session server-side.
- Login: 5 wrong passwords per username lock it for 10 minutes (same message for unknown users, correct password refused while locked), plus 20 attempts per IP per 10 minutes.
- CSRF token on every POST (login and public booking forms included) plus an Origin check.
- Every POST field is on an allow-list per route. Unknown or duplicated fields are rejected and logged. Prices, fees, amounts, statuses and refund decisions are never read from a form: they are recomputed from the pitch settings and the server clock.
- Booking pages use a random 144-bit token. Staff pages are scoped by owner on the server; cross-owner access is rejected and logged.
- Input validation: Egyptian mobile numbers (010/011/012/015, normalised, junk rejected, customers de-duplicated by number), names, dates (60 days ahead), slot grid, numeric ranges, free text without markup characters. Everything is HTML-escaped on output.
- SQL is parameterised. Slot double-booking is blocked by a database unique index and an immediate transaction.
- Headers: CSP (no inline script or style), X-Frame-Options, nosniff, no-referrer, no-store. Static files served from a fixed list only. Errors show a generic page; details go to the server console.
- Rejected requests are written to the audit table (platform screen: سجل الأمان).
- `secret.key` and the database are created with owner-only permissions.

## Open items (need a decision or a live change)
See the report from the build. Summary: TLS and MALAEB_HTTPS (High before going live), setup code (High if exposed before setup), username lockout can be used to lock someone out for 10 minutes (Medium), in-memory rate limits reset on restart (Low), customer phone numbers are stored in clear text, no backup job, server local time drives the refund cutoff.

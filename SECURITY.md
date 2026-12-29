# Security Policy

## Supported Versions

| Version | Supported |
| ------- | --------- |
| `0.5.x` | ✅ Yes    |
| `< 0.5` | ❌ No     |

## Reporting a Vulnerability

If you discover a security vulnerability—especially anything involving API key
leakage, prompt injection bypassing grounding guards, or unsafe file/SQL
handling—**please do not open a public GitHub issue**.

Instead, report it privately via **GitHub Security Advisories** on this
repository (`Security` → `Report a vulnerability`), and include:

1. A concise description of the vulnerability and its impact.
2. Steps to reproduce (or a minimal proof of concept).
3. Affected file(s) or endpoint(s), if known.

We aim to acknowledge reports within **72 hours** and share a remediation plan
as soon as the issue is verified.

## Security Design Principles

- **BYOK (Bring Your Own Key) at Runtime:** User API keys travel only in the
  `X-LLM-Key` HTTP header, are stored only in browser `sessionStorage`, are
  wrapped in Pydantic `SecretStr`, and are redacted via `redact_secrets()` before
  entering any error message, SSE frame, or log.
- **No Committed Secrets or Raw Runtime Data:** `.env` and `data/` are
  git-ignored. Never commit API keys, session databases, or unverified dumps.
- **Zero-Hallucination Grounding Gate:** Scripture text is hydrated byte-for-byte
  from SQLite; server-side sanitization (`ArabicStrippingSanitizer` +
  `clean_answer`) drops unapproved `[[REF:doc_id]]` sentences before streaming.

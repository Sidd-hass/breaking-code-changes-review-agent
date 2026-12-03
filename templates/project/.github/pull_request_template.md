## What does this change?

<!-- One or two sentences. -->

## Production impact

- [ ] Database migration (is it backward compatible with the currently running version?)
- [ ] API / event contract change (are old clients and in-flight messages still supported?)
- [ ] New environment variable or secret (already set in every environment?)
- [ ] New or upgraded dependency

## Rollback plan

<!-- How do we undo this if it breaks production? -->

---
prod-guard reviews this PR automatically for breaking changes, security issues, vulnerable
dependencies, leaked secrets and code quality. Fix what it reports, or explain in a reply why
a finding does not apply. For a breaking change that is intentional and planned, add
`[ALLOW-BREAKING-CHANGE]` to this description.

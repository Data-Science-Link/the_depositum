# Decision log

Append-only. Newest at the bottom.

## Template

```
### YYYY-MM-DD — Short title
- **Decision:** what we chose
- **Decided by:** owner (quote or link) / manager (sequencing or technical call)
- **Why:** one or two sentences
- **Alternatives:** what we rejected (optional)
- **Revisit when:** trigger to reconsider (optional)
```

## Log

### 2026-12-12 — Adopted Software Factory
- **Decision:** Initialize `the_depositum` as a factory **product** repo (`.factory/mode.yml` → `product`) with workflow callers pinned to `Data-Science-Link/software_factory_template@v0.1.2`.
- **Decided by:** owner (adoption bootstrap)
- **Why:** Run factory workers on GitHub issues with local config only; scripts and harness details come from the pinned template release.
- **Alternatives:** Full copy-paste of template files until #156 lands (still valid; this bootstrap prepares the per-repo config and caller stubs).
- **Revisit when:** Reusable workflows and sync PRs ship (#156) or the pin tag changes.

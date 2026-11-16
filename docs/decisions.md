# Decisions log

Every non-obvious choice, assumption or deviation from a spec goes here, newest at the bottom.
Code that relies on an assumption is marked `# ASSUMPTION:` and points to the entry.

## Template

### YYYY-MM-DD — Short title
- **Phase:** N
- **Decision:** what we chose.
- **Options considered:** A, B, C.
- **Reason:** why this one.

---

### 2026-11-16 — Force LF line endings with `.gitattributes`
- **Phase:** 0
- **Decision:** `.gitattributes` sets `* text=auto eol=lf`.
- **Options considered:** rely on each person's `core.autocrlf`; force LF in the repo.
- **Reason:** on Windows, `core.autocrlf=true` checks out `init-firewall.sh` and the `Makefile` with CRLF,
  which breaks them inside the Linux container. Forcing LF works the same on every machine.

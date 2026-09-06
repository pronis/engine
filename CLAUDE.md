# EvolveJarvis — the owner's local fork of open-jarvis/OpenJarvis

- Off GitHub since 2026-09-04: not hosted anywhere. It travels between the owner's two
  boxes over Syncthing (working tree and `.git`), like the hai-* repos — vault note
  `HAI OS repos off GitHub`. There is no `origin`; the private `evolve` work is never
  pushed to any GitHub remote.
- `main` tracks the public upstream. Pull with `git fetch upstream && git merge --ff-only
  upstream/main` — no push; the other box gets the merge through Syncthing. `upstream` is
  `open-jarvis/OpenJarvis`, which pulls fine without owning a fork.
- Setup: `uv sync -p 3.12 --python-preference only-managed --extra dev --extra framework-comparison --extra server`, then `uv run maturin develop --manifest-path rust/crates/openjarvis-python/Cargo.toml`.
- Never run the `uv sync` half alone: without the `maturin develop` that follows it, 114 tests fail with `MemoryBackendUnavailable` and the gate reverts your commit. Check with `.venv/bin/python -c "from openjarvis._rust_bridge import RUST_AVAILABLE; print(RUST_AVAILABLE)"`.
- Dropping `--extra dev` deletes pytest from this venv, which `hai-os`'s gate also runs from — that breaks a second repo, not just this one.
- Never use system python: 3.12.3 fails generator-finalization tests that pass on managed 3.12.14 and in CI.
- Test gate: `uv run pytest tests/ -n auto -q -m "not live and not cloud and not hub" --deselect tests/server/test_connectors_router.py::test_connect_news_rss_requires_and_persists_feeds`.
- The deselected test needs `example.com` to resolve; this box's DNS does not resolve it.
- Invariant gate: `tests/security/test_security_invariants.py` states the security contract patches #2-#5 exist to hold (tainted content needs an approval, the background lane passes the gate, a stranger never computes, an MCP tool added after the grant is not callable, flags off = upstream). Run it with every patch that touches taint, trust, approvals or tool resolution: `uv run pytest tests/security/test_security_invariants.py -q`.
- Baseline 2026-08-31 on `evolve` (72033b8e + patch #1): 8073 passed, 62 skipped, 33–100 s wall. A change that lowers the pass count is not done.
- Lint: `uv run ruff check src/ tests/` (CI runs it before tests).
- Inside a sandboxed conductor child, snap `uv` does not run — use `.venv/bin/pytest` / `.venv/bin/ruff` with the same args (the venv is already built in the worktree), or a standalone `~/.local/bin/uv`.
- Inside the sandbox, tests fail for environment reasons only in three classes: reading /sys (powercap), running npm install on a read-only filesystem, and reaching the live network. Judge the gate by `N passed` against the floor plus your own new tests; any failure outside those three classes is real. Don't spell a count here — it rots; conductor's unsandboxed run is what decides.

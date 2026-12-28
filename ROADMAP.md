# Contributor roadmap

These are proposed improvements, not claims of implemented features.

## Good first issue: optional JSON report

**Goal:** Allow automation to consume the same aggregates without parsing Markdown.

- Add `--format json` with a versioned schema; leave default Markdown unchanged.
- Preserve warning/exit semantics and `--redact-columns`.
- Show deterministic fixture output and verify raw values/absolute filenames are absent.
- Add CLI tests for warning, success, and redaction.

## Help wanted: explicit multi-file split support

**Goal:** Profile a split made of several explicitly supplied local shards.

- Allow repeated split names only under a documented opt-in mode; sum row counts, reconcile column sets, and count absent keys correctly across shards.
- Reject duplicate references or clearly define duplicate-file semantics.
- Ensure the scan cap applies to the whole split; no card-declared paths or globs are followed.
- Add mixed CSV/JSONL, different-column, empty-shard and row-cap cases.

## Help wanted: richer card metadata checks

**Goal:** Make diagnostics more informative for multi-configuration and ambiguous YAML metadata while maintaining offline security.

- Propose a constrained, tested parsing approach and document supported cases; do not silently treat unsupported YAML as valid.
- Add fixture cases for multiple config names, inline sequences, path lists and unsupported anchors.
- Avoid data-file traversal and raw metadata leaks.
- Discuss optional dependencies before adding them.

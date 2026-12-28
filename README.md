# HF Dataset Card Check

A small, independent command-line tool for Hugging Face dataset publishers and data engineers who want to review local tabular samples before sharing them.

Check explicit dataset-card split declarations against your local files, count missing/absent cells, spot schema drift between splits, and produce a Markdown summary suitable for review. No accounts, API keys, downloads, dependencies or model inference required.

**Status:** initial working release. This community utility is not affiliated with Hugging Face and is not its official validator.

## Quick start

Python 3.10 or newer is all you need. Clone this repository, change into it, then run:

```sh
python cardcheck.py --card examples/DATASET_CARD.md --split train=examples/train.csv --split test=examples/test.jsonl --strict
```

The synthetic sample produces:

| Split | Rows scanned | Columns | Missing cells |
| --- | ---: | ---: | ---: |
| train | 3 | 3 | 1 |
| test | 2 | 3 | 1 |

The report also lists each observed column's missing count; the `reading` field is missing once in each split. Recognizable license metadata is present, and the two configured split names match the explicitly supplied files. There are no warnings from the supported checks.

For your own local files:

```sh
python cardcheck.py --card README.md --split train=my_train.csv --split validation=my_validation.jsonl --limit 1000 --redact-columns > audit.md
```

- By default, supply one explicit local file per uniquely named split. Use `--shards` for multiple files per split.
- Add `--limit N` to profile the first N data records of each split (not a random sample). A longer split generates a row-cap warning.
- Add `--redact-columns` to replace column labels with numbers in the report.
- Add `--strict` when review warnings should cause a CI failure.
- Add `--format json` to generate a machine-readable report instead of Markdown.
- By default a report goes to stdout and input errors to stderr; only the shell redirection writes a report file.

Exit statuses: **0** report produced, **1** report produced with warnings under `--strict`, **2** malformed arguments or input.

## Local shards of the same split

If a split is stored across several files, add `--shards` and repeat its name.
For example, these CSV and JSONL inputs form one logical `train` split:

```sh
python cardcheck.py --card README.md --shards --split train=first.csv --split train=second.jsonl --limit 1000
```

Files are read in argument order within each split. Rows are added together;
columns observed in only one shard count as absent in the other rows. A
header-only CSV can contribute columns, and an empty JSONL contributes no
rows. A split warns about empty data only when all its shards are empty.

`--limit` applies once **per split**, not per shard. A warning means at
least one more nonblank record exists. A later shard's header is not added
after the limit is reached. Only explicit local filenames are accepted:
no card-declared paths or glob expansion by the tool. Supplying the same file
twice within a split (including path aliases) is an error, even after the
row limit; separate split names stay independent. Without `--shards`,
repeated names are still rejected. Add `--format json` for the same aggregated split profiles; `--redact-columns` and `--strict` work with either format.

## JSON report

Use `--format json` with any of the same inputs and flags. The default is unchanged.
The JSON object has `schema_version: 1`, a `metadata` object with `license_present`
and `declared_split_count`, a `profiles` array sorted by split name, and a
`warnings` array (empty when there are none).

Each profile contains `split`, `rows`, `columns` (the number of observed columns),
`missing_cells` (the total) and `column_profiles`, a sorted array of
`{"column": "name", "missing": 0}` objects. With `--redact-columns`, names are
replaced with the same numbered labels as in Markdown. The report never includes
input filenames, paths or row values as separate data. Unredacted column and
split names can still be sensitive. Warning exit status and input-error behavior
are identical to Markdown.

## What it checks

- Top-level recognizable non-empty license identifier in simple dataset-card metadata.
- Explicit split names in the documented block-list `configs` > `data_files` > `split` form, compared with the names you supply. Multiple configs are treated as a union; they are not resolved separately.
- Local CSV header, duplicate column names, field counts; JSONL/NDJSON object records, duplicate keys, invalid JSON.
- Row counts, observed column sets and missing-value counts, plus observed schema differences between supplied splits.

For missing counts, empty CSV/JSON strings (including whitespace-only strings), JSON null and absent JSON keys count as missing. Zero, false, empty lists and empty objects do not. Blank physical lines outside records are ignored. A valid quoted CSV field may contain line breaks.

## Scope and privacy

Hugging Face documents a dataset card as the dataset repository's README and supports YAML metadata and optional explicit data-file configuration. The Hub can infer splits from file/directory names without explicit entries. See its official [Dataset Cards](https://huggingface.co/docs/hub/datasets-cards), [Manual Configuration](https://huggingface.co/docs/hub/datasets-manual-configuration) and [repository licenses](https://huggingface.co/docs/hub/repositories-licenses) guidance.

This tool is a **limited heuristic**, not a general YAML parser. It recognizes a leading delimited metadata block, straightforward scalar or simple-list license identifiers, and the documented block-list split form. It doesn't interpret YAML anchors, aliases, multiline scalars, flow-form configs, nested feature declarations, per-configuration mappings, dataset_info row totals, custom loaders, glob/path patterns, or official license validity. It never opens files discovered in the card. If it cannot recognize declarations, it warns; that warning need not imply a Hub error. Missing cells are reported as counts rather than an automatic quality failure.

Only comma-separated UTF-8 CSV and UTF-8 JSONL/NDJSON are supported. CSV cells remain strings; JSON values aren't type-checked against the card. Files are scanned sequentially, with up to 10,000 distinct observed column names remembered; a single very large record can still consume considerable memory. Use small representative files and resource limits for untrusted input. Row counts describe the local supplied files, not necessarily complete Hub splits. Reported schema equality means observed top-level names match, not that field types are identical.

No rows, values, file contents or absolute input paths are printed in normal reports. Column names, split names and aggregate counts can themselves be sensitive; use `--redact-columns`, neutral split names, and review all generated reports before publishing. This utility does **not** detect personal data, verify permissions to share a dataset, validate licenses, or establish compliance. Do not pass real confidential records to public issue threads.

## Development

```sh
python -m unittest discover -s tests -v
```

Find scoped contribution ideas in [ROADMAP.md](ROADMAP.md). Fork the repo, use synthetic fixtures, and submit a pull request with reproduction steps and test output.

- [Contributing](CONTRIBUTING.md)
- [Security and privacy reporting](SECURITY.md)
- [MIT license](LICENSE)

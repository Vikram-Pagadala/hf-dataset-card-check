"""Offline dataset-card and table profile checks for Hugging Face users."""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys

SPLIT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
TOP_KEY = re.compile(r"^([A-Za-z_][\w-]*):\s*(.*)$")
NULL_LIKE = {"", "null", "~", "''", '""'}
MAX_CARD_CHARS = 1_000_000
MAX_COLUMNS = 10_000
ROW_CAP_WARNING = "Row cap reached; counts cover a prefix only."


class AuditError(Exception):
    """An error safe to print without exposing input values."""


@dataclass
class Card:
    license_present: bool = False
    declared_splits: set[str] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)


@dataclass
class Profile:
    rows: int = 0
    columns: set[str] = field(default_factory=set)
    present_nonmissing: Counter[str] = field(default_factory=Counter)
    warnings: list[str] = field(default_factory=list)

    def add_columns(self, columns):
        self.columns.update(columns)
        if len(self.columns) > MAX_COLUMNS:
            raise AuditError("Column limit exceeded (10,000 distinct names).")

    def add_row(self, row):
        self.add_columns(row)
        self.rows += 1
        self.present_nonmissing.update(
            name for name, value in row.items()
            if value is not None and not (isinstance(value, str) and value.strip() == "")
        )

    def missing(self, name):
        return self.rows - self.present_nonmissing[name]


def read_local(path: Path):
    # No glob resolution, URLs, declared metadata file traversal or device reads.
    if not path.is_file():
        raise AuditError("An explicit input is not a regular file.")
    return path.open(encoding="utf-8-sig", newline="")


def simple_scalar(raw):
    """Only recognize basic scalars; do not claim to parse general YAML."""
    raw = re.split(r"\s+#", raw.strip(), maxsplit=1)[0].strip()
    if not raw or raw.lower() in NULL_LIKE:
        return None
    if raw[0:1] in {"'", '"'}:
        if raw[-1:] != raw[0] or len(raw) < 2:
            return None
        raw = raw[1:-1]
    return raw or None


def inspect_card(path: Path) -> Card:
    card = Card()
    with read_local(path) as stream:
        lines = []
        count = 0
        first = stream.readline(MAX_CARD_CHARS + 1)
        if first.rstrip("\r\n") != "---":
            card.warnings.append("No leading YAML front matter found.")
            return card
        for line in stream:
            count += len(line)
            if count > MAX_CARD_CHARS:
                raise AuditError("Dataset-card metadata exceeds the supported size.")
            if line.rstrip("\r\n") == "---":
                break
            lines.append(line.rstrip("\r\n"))
        else:
            raise AuditError("Dataset-card metadata has no closing delimiter.")

    section = ""
    top_seen = set()
    unknown_split = False
    data_files_indent = None
    for i, line in enumerate(lines):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        # A tab-indented or inline flow/block YAML representation requires
        # a full YAML parser; avoid making false claims about its values.
        if "\t" in line[:len(line) - len(line.lstrip())]:
            card.warnings.append("Tab indentation found; metadata interpretation is incomplete.")
            continue
        match = TOP_KEY.match(line)
        if match:
            section, raw = match.groups()
            data_files_indent = None
            if section in top_seen:
                raise AuditError("Duplicate top-level dataset-card metadata key.")
            top_seen.add(section)
            if section == "license":
                value = simple_scalar(raw)
                if value and re.fullmatch(r"[\w.-]+", value, re.ASCII) and value.lower() not in {"null", "true", "false"}:
                    card.license_present = True
                elif value and value.startswith("[") and value.endswith("]"):
                    card.license_present = any(
                        bool(re.fullmatch(r"[\w.-]+", simple_scalar(part) or "", re.ASCII))
                        and (simple_scalar(part) or "").lower() not in {"null", "true", "false"}
                        for part in value[1:-1].split(",")
                    )
                elif not value:
                    # Conservative block list support. Do not scan into the
                    # next top-level field or nested maps.
                    for child in lines[i + 1:]:
                        if TOP_KEY.match(child):
                            break
                        if not child.strip() or child.lstrip().startswith("#"):
                            continue
                        item = re.match(r"^\s*-\s+(.+)$", child)
                        if not item:
                            break
                        val = simple_scalar(item.group(1))
                        if val and re.fullmatch(r"[\w.-]+", val, re.ASCII) and val.lower() not in {"null", "true", "false"}:
                            card.license_present = True
                            break
                else:
                    card.warnings.append("License metadata uses an unsupported representation.")
            if section == "configs" and simple_scalar(raw):
                unknown_split = True
            continue
        if section == "configs":
            # Recognize the documented block-list data_files form. We don't
            # follow paths or infer which config a split belongs to.
            indent = len(line) - len(line.lstrip())
            if re.match(r"^\s*-\s+config_name:", line):
                data_files_indent = None
                continue
            files = re.match(r"^\s+data_files:\s*(.*)$", line)
            if files:
                data_files_indent = indent
                if simple_scalar(files.group(1)):
                    unknown_split = True
                    data_files_indent = None
                continue
            if data_files_indent is not None and (indent < data_files_indent or (
                indent == data_files_indent and not line.lstrip().startswith("- ")
            )):
                data_files_indent = None
            split = re.match(r"^\s*-\s+split:\s*(.*)$", line)
            if split and data_files_indent is not None:
                val = simple_scalar(split.group(1))
                if val and SPLIT_RE.fullmatch(val):
                    card.declared_splits.add(val)
                else:
                    unknown_split = True
    if not card.license_present:
        card.warnings.append("No recognizable non-empty license identifier; review the card.")
    if unknown_split:
        card.warnings.append("Unsupported or invalid configs/split syntax; comparison may be incomplete.")
    if not card.declared_splits:
        card.warnings.append("No explicit block-list configs split names found; Hub split inference may still work.")
    return card


def csv_profile(path: Path, limit: int | None) -> Profile:
    profile = Profile()
    with read_local(path) as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, None)
        if not header or any(not col.strip() for col in header):
            raise AuditError("CSV requires a non-empty header with no blank column names.")
        if len(set(header)) != len(header):
            raise AuditError("CSV header contains duplicate column names.")
        profile.add_columns(header)
        for row in reader:
            if not row:
                continue
            if limit is not None and profile.rows >= limit:
                profile.warnings.append(ROW_CAP_WARNING)
                break
            if len(row) != len(header):
                raise AuditError(f"CSV row has the wrong field count near physical line {reader.line_num}.")
            profile.add_row(dict(zip(header, row)))
    return profile


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key.")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("Non-standard JSON constant.")


def jsonl_profile(path: Path, limit: int | None) -> Profile:
    profile = Profile()
    with read_local(path) as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            if limit is not None and profile.rows >= limit:
                profile.warnings.append(ROW_CAP_WARNING)
                break
            try:
                row = json.loads(line, object_pairs_hook=unique_object, parse_constant=reject_constant)
            except (ValueError, RecursionError):
                raise AuditError(f"Invalid JSON object at physical line {line_no}.") from None
            if not isinstance(row, dict):
                raise AuditError(f"JSONL record must be an object at physical line {line_no}.")
            profile.add_row(row)
    return profile


def profile_files(paths: list[Path], limit: int | None = None) -> Profile:
    """Profile the ordered shards of one split, using a single row allowance."""
    readers = {".csv": csv_profile, ".jsonl": jsonl_profile, ".ndjson": jsonl_profile}
    sources = []
    seen = set()
    for path in paths:
        reader = readers.get(path.suffix.lower())
        if reader is None:
            raise AuditError("Use a .csv, .jsonl or .ndjson input file.")
        if not path.is_file():
            raise AuditError("An explicit input is not a regular file.")
        stat = path.stat()
        identity = (stat.st_dev, stat.st_ino)
        if identity in seen:
            raise AuditError("The same file was supplied twice for one split.")
        seen.add(identity)
        sources.append((path, reader))

    result = Profile()
    for path, reader in sources:
        remaining = None if limit is None else limit - result.rows
        shard = reader(path, remaining)
        # With no allowance left, only probe for an extra record. Columns
        # from beyond the reported prefix must not change its missing counts.
        if remaining != 0:
            result.add_columns(shard.columns)
            result.rows += shard.rows
            result.present_nonmissing.update(shard.present_nonmissing)
        result.warnings.extend(shard.warnings)
        if ROW_CAP_WARNING in shard.warnings:
            break
    if result.rows == 0:
        result.warnings.append("No data rows were found.")
    return result


def profile_file(path: Path, limit: int | None = None) -> Profile:
    return profile_files([path], limit)


def markdown_text(value: str) -> str:
    # Represent column names (which may themselves contain private data)
    # as inert text, not Markdown links, pipes, HTML, control characters.
    output = []
    for char in value:
        if char.isascii() and (char.isalnum() or char in " ._"):
            output.append(char)
        elif char.isprintable():
            output.append(f"&#{ord(char)};")
        else:
            output.append(f"\\u{ord(char):04x}")
    return "".join(output) or "(empty)"


def report_warnings(card: Card, profiles: dict[str, Profile]):
    warnings = list(card.warnings)
    supplied = set(profiles)
    if card.declared_splits:
        if supplied - card.declared_splits:
            warnings.append(f"{len(supplied - card.declared_splits)} supplied split name(s) not found in recognized declarations.")
        if card.declared_splits - supplied:
            warnings.append(f"{len(card.declared_splits - supplied)} recognized declared split name(s) not supplied for audit.")
    union = set().union(*(p.columns for p in profiles.values()))
    if len(profiles) > 1 and any(p.columns != union for p in profiles.values()):
        warnings.append("Observed column sets differ across supplied splits.")
    for split, p in profiles.items():
        warnings.extend(f"{markdown_text(split)}: {w}" for w in p.warnings)
    return warnings


def render(card: Card, profiles: dict[str, Profile], redact_columns=False):
    lines = [
        "# Local dataset-card check", "",
        "> Review before sharing. This report contains aggregate counts and may expose column names.",
        "> It is not a Hugging Face validator, license review, or privacy/PII scan.", "",
        "## Metadata", "",
        f"- Recognizable license identifier: {'yes' if card.license_present else 'no'}",
        f"- Explicit config split names recognized: {len(card.declared_splits)}",
        "- Only simple YAML front matter is checked; declaration paths are never opened.", "",
        "## Local file profiles", "",
        "| Split | Rows scanned | Columns | Missing cells |",
        "| --- | ---: | ---: | ---: |",
    ]
    warnings = report_warnings(card, profiles)
    for split, p in profiles.items():
        total_missing = sum(p.missing(col) for col in p.columns)
        lines.append(f"| {markdown_text(split)} | {p.rows} | {len(p.columns)} | {total_missing} |")
    for split, p in profiles.items():
        lines.extend(["", f"### {markdown_text(split)}", "",
                      "| Column | Missing / absent |", "| --- | ---: |"])
        for i, name in enumerate(sorted(p.columns), 1):
            label = f"Column {i}" if redact_columns else markdown_text(name)
            lines.append(f"| {label} | {p.missing(name)} / {p.rows} |")
        if not p.columns:
            lines.append("| (no observed columns) | — |")
    lines.extend(["", "## Review notes", ""])
    if warnings:
        lines.extend(f"- {warning}" for warning in warnings)
    else:
        lines.append("- No warnings from the supported checks.")
    lines.extend(["", "Counts describe the explicitly supplied files only. Blank/whitespace strings, JSON null and absent JSON keys count as missing; zero and false do not. Blank physical lines are skipped. Review data rights and identifiable content separately.", ""])
    return "\n".join(lines), bool(warnings)


def render_json(card: Card, profiles: dict[str, Profile], redact_columns=False):
    """Render the same aggregates as Markdown without including file paths or values."""
    ordered = dict(sorted(profiles.items()))
    warnings = report_warnings(card, ordered)
    result = {
        "schema_version": 1,
        "metadata": {
            "license_present": card.license_present,
            "declared_split_count": len(card.declared_splits),
        },
        "profiles": [],
        "warnings": warnings,
    }
    for split, profile in ordered.items():
        columns = [
            {"column": f"Column {i}" if redact_columns else name,
             "missing": profile.missing(name)}
            for i, name in enumerate(sorted(profile.columns), 1)
        ]
        result["profiles"].append({
            "split": split,
            "rows": profile.rows,
            "columns": len(columns),
            "missing_cells": sum(column["missing"] for column in columns),
            "column_profiles": columns,
        })
    return json.dumps(result, indent=2) + "\n", bool(warnings)


def split_argument(value: str):
    name, separator, path = value.partition("=")
    if not separator or not SPLIT_RE.fullmatch(name) or not path:
        raise argparse.ArgumentTypeError("Expected SPLIT=LOCAL_PATH (simple split names only).")
    return name, Path(path)


def positive(value: str):
    try:
        count = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Expected a positive integer.") from None
    if count <= 0:
        raise argparse.ArgumentTypeError("Expected a positive integer.")
    return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card", type=Path, required=True, help="Explicit local dataset README.md file")
    parser.add_argument("--split", type=split_argument, action="append", required=True,
                        help="SPLIT=LOCAL_CSV_OR_JSONL (repeat for different splits, or for shards with --shards)")
    parser.add_argument("--shards", action="store_true",
                        help="treat repeated names as ordered local shards of the same split")
    parser.add_argument("--limit", type=positive, help="Maximum records scanned per split; warns if a longer file remains")
    parser.add_argument("--redact-columns", action="store_true", help="Replace column names with numbers")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown",
                        help="Report format (default: markdown)")
    parser.add_argument("--strict", action="store_true", help="Exit 1 on audit warnings")
    args = parser.parse_args(argv)
    try:
        card = inspect_card(args.card)
        splits = {}
        for name, path in args.split:
            if name in splits and not args.shards:
                raise AuditError("Each supplied split name must be unique.")
            splits.setdefault(name, []).append(path)
        profiles = {name: profile_files(paths, args.limit) for name, paths in splits.items()}
        renderer = render_json if args.format == "json" else render
        report, warnings = renderer(card, profiles, args.redact_columns)
        print(report, end="")
        return 1 if args.strict and warnings else 0
    except AuditError as error:
        print(f"Audit error: {error}", file=sys.stderr)
    except (OSError, UnicodeError, csv.Error):
        print("Audit error: input could not be read as supported UTF-8 data.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

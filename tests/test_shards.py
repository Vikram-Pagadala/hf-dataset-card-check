"""Exercise shard profiling using only local, synthetic CLI inputs."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ShardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.card = self.write("card.md", "---\nlicense: mit\nconfigs:\n- config_name: c\n"
                               "  data_files:\n  - split: train\n    path: never-read-*.csv\n---\n")

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def run_check(self, paths, *flags):
        cmd = [sys.executable, str(ROOT / "cardcheck.py"), "--card", str(self.card), *flags]
        for path in paths:
            cmd.extend(("--split", f"train={path}"))
        return subprocess.run(cmd, text=True, capture_output=True, check=False)

    def test_mixed_shards_combine_rows_and_count_absent_keys(self):
        paths = [self.write("a.csv", "id,left\n1,\n2,x\n"),
                 self.write("empty.csv", "right\n"), self.write("empty.ndjson", "\n"),
                 self.write("b.jsonl", '{"id":3,"right":false}\n{"left":0}\n')]
        run = self.run_check(paths, "--shards", "--strict")
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertIn("| train | 4 | 3 | 6 |", run.stdout)
        for column, count in (("id", 1), ("left", 2), ("right", 3)):
            self.assertIn(f"| {column} | {count} / 4 |", run.stdout)
        self.assertNotIn("No data rows", run.stdout)

    def test_sharded_json_groups_before_rendering_and_keeps_warning_status(self):
        self.card.write_text(self.card.read_text(encoding="utf-8").replace(
            "\n---\n", "\n  - split: test\n    path: unused-test.csv\n---\n"), encoding="utf-8")
        first = self.write("first.csv", "zz_synthetic,aa_synthetic\nSIMULATED_ROW,101\n")
        second = self.write("second.jsonl", '{"mm_synthetic":false,"aa_synthetic":null}\n'
                            '{"zz_synthetic":0}\n{"only_after_limit":true}\n')
        other = self.write("other.csv", "aa_synthetic,zz_synthetic,mm_synthetic\n1,2,3\n")

        def run(split_args, *flags, cap=3):
            cmd = [sys.executable, str(ROOT / "cardcheck.py"), "--card", str(self.card),
                   "--shards", "--format", "json", "--limit", str(cap), *flags]
            for name, file in split_args:
                cmd.extend(("--split", f"{name}={file}"))
            return subprocess.run(cmd, text=True, capture_output=True, check=False)

        groups = [("train", first), ("test", other), ("train", second)]
        normal = run(groups)
        self.assertEqual((normal.returncode, normal.stderr), (0, ""))
        data = json.loads(normal.stdout)
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual([r["split"] for r in data["profiles"]], ["test", "train"])
        self.assertEqual(data["profiles"][1], {
            "split": "train", "rows": 3, "columns": 3, "missing_cells": 5,
            "column_profiles": [
                {"column": "aa_synthetic", "missing": 2},
                {"column": "mm_synthetic", "missing": 2},
                {"column": "zz_synthetic", "missing": 1},
            ],
        })
        self.assertEqual(data["warnings"], ["train: Row cap reached; counts cover a prefix only."])

        redacted = run(groups, "--redact-columns")
        strict = run([groups[1], groups[0], groups[2]], "--strict", "--redact-columns")
        self.assertEqual((redacted.returncode, strict.returncode, strict.stderr), (0, 1, ""))
        self.assertEqual(redacted.stdout, strict.stdout)
        columns = json.loads(strict.stdout)["profiles"][1]["column_profiles"]
        self.assertEqual(columns, [{"column": f"Column {i}", "missing": n}
                                   for i, n in enumerate((2, 2, 1), 1)])
        for hidden in ("aa_synthetic", "mm_synthetic", "zz_synthetic", "SIMULATED_ROW",
                       "only_after_limit", str(self.root), first.name, second.name):
            self.assertNotIn(hidden, strict.stdout + strict.stderr)

    def test_limit_is_a_prefix_across_shards_not_per_file(self):
        one = self.write("one.csv", "a\n1\n")
        two = self.write("two.jsonl", '{"b":0}\n{"unscanned":true}\n')
        run = self.run_check([one, two], "--shards", "--limit", "2", "--strict")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("| train | 2 | 2 | 2 |", run.stdout)
        self.assertEqual(run.stdout.count("Row cap reached"), 1)
        self.assertNotIn("unscanned", run.stdout)

    def test_exact_limit_with_empty_tail_does_not_warn(self):
        one = self.write("one.csv", "a\n1\n")
        empty = self.write("empty.jsonl", "\n")
        run = self.run_check([one, empty], "--shards", "--limit", "1", "--strict")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        later = self.write("later.jsonl", '{"other":"value"}\n')
        run = self.run_check([one, empty, later], "--shards", "--limit", "1", "--strict")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("| train | 1 | 1 | 0 |", run.stdout)
        self.assertNotIn("other", run.stdout)

    def test_interleaved_splits_have_independent_caps(self):
        a = self.write("a.csv", "id\n1\n")
        b = self.write("b.csv", "id\n2\n")
        run = self.run_check([a, b], "--shards", "--limit", "1", "--split", f"test={b}")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("| train | 1 | 1 | 0 |", run.stdout)
        self.assertIn("| test | 1 | 1 | 0 |", run.stdout)
        self.assertIn("train: Row cap reached", run.stdout)
        self.assertNotIn("test: Row cap reached", run.stdout)

    def test_all_empty_shards_warn_once_with_header_schema(self):
        run = self.run_check([self.write("empty.csv", "a,b\n"), self.write("empty.ndjson", "\n")],
                             "--shards", "--strict")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("| train | 0 | 2 | 0 |", run.stdout)
        self.assertEqual(run.stdout.count("No data rows were found"), 1)

    def test_repeated_names_require_opt_in_and_duplicate_files_are_rejected(self):
        one = self.write("private-file.csv", "a\n1\n2\n")
        two = self.write("second.csv", "a\n3\n")
        default = self.run_check([one, two])
        self.assertEqual(default.returncode, 2)
        self.assertIn("unique", default.stderr)
        (self.root / "sub").mkdir()
        alias = self.root / "sub" / ".." / one.name
        result = self.run_check([one, alias], "--shards", "--limit", "1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("same file", result.stderr)
        self.assertNotIn(one.name, result.stderr)

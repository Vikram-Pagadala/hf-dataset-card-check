import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import cardcheck

ROOT = Path(__file__).resolve().parents[1]


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)

    def write(self, name, content):
        path = self.directory / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_csv_missing_zero_false_and_multiline(self):
        path = self.write("data.csv", 'id,value,flag\n1,0,false\n2,"hello\nworld", \n3,,true\n\n')
        result = cardcheck.profile_file(path)
        self.assertEqual(result.rows, 3)
        self.assertEqual({col: result.missing(col) for col in result.columns}, {"id": 0, "value": 1, "flag": 1})

    def test_jsonl_sparse_columns_and_false(self):
        path = self.write("data.jsonl", '{"a":false}\n{"b":null}\n{"a":0,"b":" "}\n{"a":[],"b":{}}\n')
        result = cardcheck.profile_file(path)
        self.assertEqual(result.rows, 4)
        self.assertEqual(result.missing("a"), 1)
        self.assertEqual(result.missing("b"), 3)

    def test_csv_duplicate_header(self):
        with self.assertRaises(cardcheck.AuditError):
            cardcheck.profile_file(self.write("data.csv", "a,a\n1,2\n"))

    def test_csv_wrong_field_count(self):
        with self.assertRaisesRegex(cardcheck.AuditError, "field count"):
            cardcheck.profile_file(self.write("data.csv", "a,b\nprivate-value\n"))

    def test_csv_unclosed_quote(self):
        with self.assertRaises(csv.Error):
            cardcheck.profile_file(self.write("data.csv", 'a,b\n"open,1\n'))

    def test_jsonl_duplicate_nested_keys(self):
        with self.assertRaisesRegex(cardcheck.AuditError, "physical line 1"):
            cardcheck.profile_file(self.write("data.jsonl", '{"nested":{"x":1,"x":2}}\n'))

    def test_jsonl_nonobject(self):
        with self.assertRaisesRegex(cardcheck.AuditError, "must be an object"):
            cardcheck.profile_file(self.write("data.jsonl", '[]\n'))

    def test_jsonl_nan_rejected(self):
        with self.assertRaises(cardcheck.AuditError):
            cardcheck.profile_file(self.write("data.jsonl", '{"value":NaN}\n'))

    def test_limit_and_exact_limit(self):
        path = self.write("data.csv", "a\n1\n2\n")
        result = cardcheck.profile_file(path, 1)
        self.assertEqual(result.rows, 1)
        self.assertTrue(result.warnings)
        self.assertFalse(cardcheck.profile_file(path, 2).warnings)

    def test_empty_split(self):
        result = cardcheck.profile_file(self.write("data.csv", "a,b\n"))
        self.assertEqual(result.rows, 0)
        self.assertTrue(result.warnings)

    def test_config_card(self):
        card = cardcheck.inspect_card(ROOT / "examples/DATASET_CARD.md")
        self.assertTrue(card.license_present)
        self.assertEqual(card.declared_splits, {"train", "test"})
        self.assertFalse(card.warnings)

    def test_license_list(self):
        for text in ('license: [mit, apache-2.0]', 'license:\n- mit'):
            with self.subTest(text=text):
                self.assertTrue(cardcheck.inspect_card(self.write("README.md", f"---\n{text}\n---\n")).license_present)

    def test_placeholder_license_false(self):
        for text in ("license: false", "license: null", "license: []", "license:\n- null"):
            with self.subTest(text=text):
                self.assertFalse(cardcheck.inspect_card(self.write("README.md", f"---\n{text}\n---\n")).license_present)

    def test_split_only_inside_data_files(self):
        card = cardcheck.inspect_card(self.write("README.md", """---
license: mit
configs:
- config_name: default
  unrelated:
  - split: false-positive
  data_files:
  - split: 'train'
    path: nope.csv
  other:
  - split: false-positive2
---
"""))
        self.assertEqual(card.declared_splits, {"train"})

    def test_unclosed_card(self):
        with self.assertRaisesRegex(cardcheck.AuditError, "no closing"):
            cardcheck.inspect_card(self.write("README.md", "---\nlicense: mit\n"))

    def test_duplicate_fields(self):
        with self.assertRaisesRegex(cardcheck.AuditError, "Duplicate"):
            cardcheck.inspect_card(self.write("README.md", "---\nlicense: mit\nlicense: other\n---\n"))

    def test_no_frontmatter(self):
        card = cardcheck.inspect_card(self.write("README.md", "# Plain markdown"))
        self.assertFalse(card.license_present)
        self.assertTrue(card.warnings)

    def test_no_raw_values_and_redacted_columns(self):
        path = self.write("data.jsonl", '{"private-name":"PRIVATE_VALUE","<img src=x>":null}\n')
        data = {"train":cardcheck.profile_file(path)}
        report, _ = cardcheck.render(cardcheck.Card(True, {"train"}), data)
        self.assertNotIn("PRIVATE_VALUE", report)
        self.assertNotIn("<img", report)
        redacted, _ = cardcheck.render(cardcheck.Card(True, {"train"}), data, True)
        self.assertNotIn("private-name", redacted)
        self.assertIn("Column 1", redacted)

    def test_unprovided_split_and_different_columns(self):
        a = cardcheck.profile_file(self.write("a.jsonl", '{"a":1}\n'))
        b = cardcheck.profile_file(self.write("b.jsonl", '{"b":2}\n'))
        report, warn = cardcheck.render(cardcheck.Card(True, {"train","test"}), {"train":a, "extra":b})
        self.assertTrue(warn)
        self.assertIn("not found in recognized declarations", report)
        self.assertIn("not supplied for audit", report)
        self.assertIn("column sets differ", report)

    def test_cli_clean_and_strict(self):
        run = subprocess.run([sys.executable, str(ROOT/"cardcheck.py"), "--card", str(ROOT/"examples/DATASET_CARD.md"),
                              "--split", f"train={ROOT/'examples/train.csv'}",
                              "--split", f"test={ROOT/'examples/test.jsonl'}", "--strict"],
                             capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("| train | 3 | 3 | 1 |", run.stdout)

    def test_cli_strict_warning_exit_1(self):
        run = subprocess.run([sys.executable, str(ROOT/"cardcheck.py"), "--card", str(self.write("README.md", "no header")),
                              "--split", f"train={ROOT/'examples/train.csv'}", "--strict"],
                             capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 1)
        self.assertIn("No leading YAML", run.stdout)

    def test_json_report_aggregates_and_determinism(self):
        card = cardcheck.inspect_card(ROOT / "examples/DATASET_CARD.md")
        profiles = {
            "train": cardcheck.profile_file(ROOT / "examples/train.csv"),
            "test": cardcheck.profile_file(ROOT / "examples/test.jsonl"),
        }
        report, warn = cardcheck.render_json(card, profiles)
        self.assertFalse(warn)
        data = json.loads(report)
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["metadata"], {
            "license_present": True, "declared_split_count": 2,
        })
        self.assertEqual(data["warnings"], [])
        self.assertEqual([p["split"] for p in data["profiles"]], ["test", "train"])
        train = data["profiles"][1]
        self.assertEqual((train["rows"], train["columns"], train["missing_cells"]), (3, 3, 1))
        self.assertEqual(next(c["missing"] for c in train["column_profiles"]
                              if c["column"] == "reading"), 1)
        self.assertEqual(report, cardcheck.render_json(card, dict(reversed(list(profiles.items()))))[0])

    def test_json_cli_redaction_warning_and_privacy(self):
        card = self.write("card.md", "no metadata")
        data = self.write("data.jsonl", '{"secret-column":"PRIVATE_VALUE"}\n{}\n')
        args = [sys.executable, str(ROOT / "cardcheck.py"), "--card", str(card),
                "--split", f"train={data}", "--format", "json", "--redact-columns"]
        loose = subprocess.run(args, capture_output=True, text=True, check=False)
        strict = subprocess.run(args + ["--strict"], capture_output=True, text=True, check=False)
        self.assertEqual(loose.returncode, 0, loose.stderr)
        self.assertEqual(strict.returncode, 1, strict.stderr)
        self.assertEqual(loose.stdout, strict.stdout)
        result = json.loads(strict.stdout)
        self.assertIn("No leading YAML front matter found.", result["warnings"])
        self.assertEqual(result["profiles"][0]["column_profiles"],
                         [{"column": "Column 1", "missing": 1}])
        for private in ("secret-column", "PRIVATE_VALUE", str(data), str(card)):
            self.assertNotIn(private, strict.stdout + strict.stderr)

    def test_json_warning_parity_and_sparse_columns(self):
        a = cardcheck.profile_file(self.write("a.jsonl", '{"a":null,"b":false}\n{"b":0}\n'))
        b = cardcheck.profile_file(self.write("b.csv", "c\n"))
        card = cardcheck.Card(True, {"train", "missing"})
        profiles = {"extra": b, "train": a}
        markdown, md_warn = cardcheck.render(card, profiles)
        report, json_warn = cardcheck.render_json(card, profiles)
        data = json.loads(report)
        self.assertTrue(md_warn)
        self.assertEqual(md_warn, json_warn)
        self.assertEqual(data["warnings"], cardcheck.report_warnings(card, profiles))
        for warning in data["warnings"]:
            self.assertIn("- " + warning, markdown)
        self.assertEqual(data["profiles"][1]["column_profiles"],
                         [{"column": "a", "missing": 2},
                          {"column": "b", "missing": 0}])
        self.assertEqual(data["profiles"][0]["rows"], 0)

    def test_json_cli_clean_success(self):
        run = subprocess.run([sys.executable, str(ROOT / "cardcheck.py"),
                              "--card", str(ROOT / "examples/DATASET_CARD.md"),
                              "--split", f"train={ROOT / 'examples/train.csv'}",
                              "--split", f"test={ROOT / 'examples/test.jsonl'}",
                              "--format", "json", "--strict"],
                             capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)["warnings"], [])

    def test_cli_invalid_input_no_raw_error(self):
        bad = self.write("bad.jsonl", '{"private":"do not leak",oops}\n')
        run = subprocess.run([sys.executable, str(ROOT/"cardcheck.py"), "--card", str(ROOT/"examples/DATASET_CARD.md"),
                              "--split", f"train={bad}"],
                             capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 2)
        self.assertNotIn("do not leak", run.stdout + run.stderr)
        self.assertNotIn(str(bad), run.stderr)
        self.assertIn("physical line 1", run.stderr)


if __name__ == "__main__":
    unittest.main()

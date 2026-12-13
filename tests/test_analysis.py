"""Business-rule regression tests using synthetic events only."""
import csv
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADER = ['user_id', 'item_id', 'behavior_type', 'item_category', 'time']
EVENTS = [
    [1, 101, 1, 10, '2014-11-18 08'],
    [1, 101, 1, 10, '2014-11-18 08'],  # Retained duplicate.
    [1, 101, 3, 10, '2014-11-18 09'],
    [1, 101, 4, 10, '2014-11-18 10'],
    [1, 102, 1, 20, '2014-12-12 08'],
    [1, 102, 4, 20, '2014-12-12 08'],  # Same hour: not a proven ordered path.
    [2, 103, 1, 20, '2014-12-12 07'],
    [2, 103, 4, 20, '2014-12-12 08'],
    [3, 104, 2, 10, '2014-11-18 12'],
    [1, 101, 4, 10, '2014-12-12 11'],
]


class AnalysisTests(unittest.TestCase):
    def execute(self, rows, header=HEADER):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        source = folder / 'synthetic.csv'
        with source.open('w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        output = folder / 'result'
        result = subprocess.run([sys.executable, str(ROOT/'src/analyze.py'), '--input', str(source),
                                 '--output-dir', str(output)], capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=60)
        self.assertEqual(before, hashlib.sha256(source.read_bytes()).hexdigest())
        return result, output

    def test_event_user_path_and_purchase_day_definitions(self):
        result, output = self.execute(EVENTS)
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads((output/'outputs/summary.json').read_text(encoding='utf-8'))
        self.assertEqual(summary['overview']['records'], 10)
        self.assertEqual(summary['overview']['users'], 3)
        self.assertEqual(summary['buyers'], 2)
        self.assertEqual(summary['repeat_buyers'], 1)
        self.assertEqual(summary['duplicates'], 1)
        self.assertEqual(summary['paths'], {'viewed_pairs': 3, 'later_bought_pairs': 2,
                                            'ordered_three_stage_pairs': 1})
        with (output/'outputs/repurchase_intervals.csv').open(encoding='utf-8-sig') as f:
            self.assertEqual(list(csv.DictReader(f)), [{'gap_days': '24', 'intervals': '1'}])
        with (output/'outputs/deduplicated_daily.csv').open(encoding='utf-8-sig') as f:
            self.assertEqual(sum(int(x['events']) for x in csv.DictReader(f)), 9)

    def test_invalid_records_are_counted_without_exporting_bad_values(self):
        bad = [[1, 1, 9, 1, '2014-12-12 08'], [1, 1, 1, 1, 'not-a-date'],
               ['', 1, 1, 1, '2014-12-12 08'], [2**64, 1, 1, 1, '2014-12-12 08']]
        result, output = self.execute(EVENTS + bad)
        self.assertEqual(result.returncode, 0, result.stderr)
        validation = json.loads((output/'outputs/validation.json').read_text(encoding='utf-8'))
        self.assertEqual(validation['invalid_rows'], 4)
        self.assertEqual(validation['rows_read'], 14)
        self.assertTrue(all(validation['checks'].values()))
        self.assertNotIn('not-a-date', json.dumps(validation))

    def test_missing_promotion_date_has_clear_error(self):
        result, _ = self.execute(EVENTS[:4])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('requires 2014-12-12', result.stderr)

    def test_empty_input_has_clear_error(self):
        result, _ = self.execute([])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('No valid records', result.stderr)

    def test_wrong_schema_has_clear_error(self):
        result, _ = self.execute([], ['wrong_field'])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Unexpected schema', result.stderr)


if __name__ == '__main__':
    unittest.main()

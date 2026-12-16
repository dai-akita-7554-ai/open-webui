"""Every manual entry needs an independently specified routing example."""

import json
import unittest
from pathlib import Path

from open_webui.utils.guide_manual import MANUAL

CASES = json.loads((Path(__file__).parent / 'fixtures' / 'guide_cases.json').read_text(encoding='utf-8'))


def uncovered(articles, cases):
    tested = {c['topic'] for c in cases if c['mode'] == 'direct' and c['question'].strip()}
    return set(articles) - tested


class CoverageTests(unittest.TestCase):
    def test_all_articles_have_a_direct_example(self):
        missing = uncovered(MANUAL, CASES)
        self.assertFalse(missing, f'Add direct questions to guide_cases.json for {sorted(missing)}')

    def test_new_article_without_a_test_is_detected(self):
        self.assertEqual(uncovered({**MANUAL, 'untested_example': None}, CASES), {'untested_example'})

    def test_case_integrity(self):
        self.assertEqual(len(CASES), len({c['id'] for c in CASES}))
        self.assertEqual(len(CASES), len({c['question'] for c in CASES}))
        self.assertTrue(set(range(1, 145)).issubset({c['id'] for c in CASES}))
        for case in CASES:
            with self.subTest(case=case['id']):
                self.assertTrue(case['question'].strip())
                self.assertIn(case['mode'], {'normal', 'direct', 'reference'})
                if case['mode'] == 'normal':
                    self.assertIsNone(case['topic'])
                else:
                    self.assertIn(case['topic'], {*MANUAL, 'unknown'})

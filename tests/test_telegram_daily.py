import datetime, json, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import build_site, telegram_daily as t


class TelegramDailyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = t.pool()

    def test_titles_match_the_site(self):
        self.assertEqual(t.TITLES, build_site.TITLES)

    def test_pool_holds_only_safe_questions(self):
        self.assertGreater(len(self.pool), 300)
        for q in self.pool:
            self.assertIsNotNone(q['official_answer'])
            self.assertFalse(q['discrepancy_ids'])
            self.assertGreaterEqual(q['year'], t.FIRST_YEAR)
            self.assertIn(q['kind'], ('MCQ', 'MSQ', 'NAT'))
            for f in q['images']:
                self.assertTrue((ROOT / 'site-assets/q' / f).is_file())

    def test_one_question_a_day_without_repeats_for_a_year(self):
        days = [t.START + datetime.timedelta(days=i) for i in range(365)]
        ids = [t.pick(d)['question_id'] for d in days[:30]]
        self.assertEqual(len(set(ids)), 30)
        self.assertEqual(t.pick(days[3])['question_id'], t.pick(days[3])['question_id'])

    def test_caption_links_to_the_question_and_escapes(self):
        q = dict(self.pool[0], question_title='A < B & C', topic_title='Sets & Logic')
        text = t.caption(q, 'https://gate.example.org/q/X/', poll=True)
        self.assertIn('https://gate.example.org/q/X/', text)
        self.assertIn('A &lt; B &amp; C', text)
        self.assertIn('poll', text)
        self.assertLessEqual(len(text), 1024)

    def test_poll_only_for_single_letter_mcq(self):
        self.assertEqual(t.single_answer({'kind': 'MCQ', 'official_answer': 'C'}), 'C')
        self.assertIsNone(t.single_answer({'kind': 'MSQ', 'official_answer': 'A;C'}))
        self.assertIsNone(t.single_answer({'kind': 'NAT', 'official_answer': '4 to 4'}))


if __name__ == '__main__': unittest.main()


class SecretsTest(unittest.TestCase):
    def test_stray_whitespace_is_ignored_and_bad_values_explained(self):
        import os, subprocess
        env = dict(os.environ, TELEGRAM_BOT_TOKEN='not a token\n', TELEGRAM_CHAT_ID='@gatecsdaily\n')
        r = subprocess.run([sys.executable, str(ROOT / 'scripts/telegram_daily.py'), '--date', '2026-12-07'], env=env, capture_output=True, text=True)
        self.assertIn('does not look like a bot token', r.stderr)

"""Comments follow the edits made to their words (apps.docs.anchors, from blue): reworded, the comment moves onto
the new words and keeps the ones it was made on; deleted outright, it stays on the deleted words."""
import json
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from apps.docs.anchors import find_in_text, moved, plain_text


class PlainTextTest(SimpleTestCase):
    """The text as the editor shows it: a '\\n' between blocks, Markdown's formatting taken out."""

    def test_blocks_and_formatting(self):
        md = ('# Board reporting\n\nThe **Board** meets *four* times a\nyear.\n\n'
              '- Minutes are [kept](https://x.example).\n- The Board reviews `risk`.\n')
        self.assertEqual(plain_text(md), 'Board reporting\nThe Board meets four times a year.\n'
                                         'Minutes are kept.\nThe Board reviews risk.')

    def test_table_cells_are_blocks_and_their_colours_are_not_words(self):
        md = '| Risk | Rating |\n|---|---|\n| Lapse | {bg:red} High |\n'
        self.assertEqual(plain_text(md), 'Risk\nRating\nLapse\nHigh')

    def test_escapes_html_and_rules(self):
        md = 'A \\*star\\* and snake_case and &amp; and <br> kept.\n\n---\n\nNext.'
        self.assertEqual(plain_text(md), 'A *star* and snake_case and & and <br> kept.\nNext.')

    def test_the_samples_the_editor_is_checked_against(self):
        # frontend/docscore/src/lib/plainText.test.jsx reads the same samples in the editor: the two agree.
        path = Path(settings.BASE_DIR) / 'frontend/docscore/src/lib/fixtures/plain-text.json'
        for sample in json.loads(path.read_text(encoding='utf-8')):
            self.assertEqual(plain_text(sample['markdown']), sample['text'])

    def test_the_best_matching_place_is_found(self):
        text = 'Review annually. The Board will review annually.'
        self.assertEqual(find_in_text(text, 'review annually', 'Board will ', '.'), (32, 47))


class MovedTest(SimpleTestCase):

    def anchor(self, text, quote):
        s = text.index(quote)
        return {'quote': quote, 'prefix': text[max(0, s - 40):s], 'suffix': text[s + len(quote):s + len(quote) + 40]}

    def test_reworded_words_are_followed(self):
        old = 'The Board meets four times a year. Minutes are kept.'
        new = 'The Board meets at least six times a year. Minutes are kept.'
        self.assertEqual(moved(old, new, self.anchor(old, 'four times a year'))['quote'], 'at least six times a year')

    def test_a_change_elsewhere_leaves_the_words_alone(self):
        old = 'The Board meets four times a year. Minutes are kept.'
        new = 'The full Board meets four times a year. Minutes are always kept.'
        got = moved(old, new, self.anchor(old, 'four times a year'))
        self.assertEqual((got['quote'], got['prefix']), ('four times a year', 'The full Board meets '))

    def test_one_word_changed_inside_the_words(self):
        old = 'Assess the risk annually and report it.'
        new = 'Assess the risk each quarter and report it.'
        self.assertEqual(moved(old, new, self.anchor(old, 'Assess the risk annually'))['quote'],
                         'Assess the risk each quarter')

    def test_words_deleted_outright_are_not_moved(self):
        old = 'The Board meets four times a year. Minutes are kept.'
        new = 'The Board meets. Minutes are kept.'
        self.assertIsNone(moved(old, new, self.anchor(old, 'four times a year')))

    def test_a_whole_rewrite_is_not_guessed_at(self):
        old = 'Keep it short.'
        new = ' '.join(['Entirely new text about something else.'] * 30)
        self.assertIsNone(moved(old, new, self.anchor(old, 'short')))

import unittest

from rag_pages import page_chunks


class RagPageTests(unittest.TestCase):
    def test_overlap_stays_within_page_and_keeps_physical_number(self):
        self.assertEqual(list(page_chunks(['abcdefg', '', 'XY'], 4, 1)),
                         [(1, 'abcd'), (1, 'defg'), (3, 'XY')])

    def test_rejects_non_advancing_window(self):
        with self.assertRaises(ValueError):
            list(page_chunks(['test'], 3, 3))

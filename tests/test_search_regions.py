import unittest

from search_regions import suggest_regions, with_region_name


class SearchRegions(unittest.TestCase):
    def test_lookup_is_engine_specific_and_preserves_id(self):
        for engine, region, name in [
            ('yandex', '213', 'Москва'),
            ('yandex', '00213', 'Москва'),
            ('yandex', '216', 'Зеленоград'),
            ('yandex', '10393', 'Лондон'),
            ('yandex', '187', 'Украина'),
            ('google', '1011969', 'Moscow, Moscow, Russia'),
            ('yandex', '1011969', None),
            ('google', '213', None),
            ('google', '9999999999', None),
            ('yandex', '', None),
        ]:
            with self.subTest(engine=engine, region=region):
                project = {'engine': engine, 'region': region}
                self.assertEqual(with_region_name(project), {**project, 'region_name': name})

    def test_suggestions_are_bounded_and_rank_exact_matches_first(self):
        moscow = {'id': '213', 'name': 'Москва'}
        for query in (' Москва ', 'МОСКВА', '213'):
            with self.subTest(query=query):
                self.assertEqual(suggest_regions(query)[0], moscow)
        self.assertIn(moscow, suggest_regions('моск'))
        self.assertEqual(suggest_regions(' '), [])
        self.assertEqual(suggest_regions('9999999999'), [])
        self.assertEqual(len(suggest_regions('о')), 12)

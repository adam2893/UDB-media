import unittest
import sys
import types
from unittest.mock import Mock

if 'quickjs' not in sys.modules:
    sys.modules['quickjs'] = types.SimpleNamespace(Context=object)

from Clients.KissKhClient import KissKhClient


class KissKhDiagnosticsTests(unittest.TestCase):
    def test_error_summary_is_short_and_token_free(self):
        response = Mock(json=Mock(return_value={'message': 'episode unavailable'}), text='bad')
        summary = KissKhClient._api_error_summary(response)
        self.assertEqual(summary, 'message=episode unavailable')
        self.assertNotIn('kkey', summary)

    def test_empty_error_response_is_described(self):
        response = Mock(text='', json=Mock(side_effect=ValueError()))
        self.assertEqual(KissKhClient._api_error_summary(response), 'empty response body')

    def test_kisskh_search_filters_by_media_type_and_fetches_details(self):
        client = KissKhClient.__new__(KissKhClient)
        client.base_url = 'https://kisskh.ovh/'
        client.search_url = 'https://kisskh.ovh/api/DramaList/Search?q='
        client.series_url = 'https://kisskh.ovh/api/DramaList/Drama/'
        client.search_limit = 5
        client.logger = Mock()
        client._colprint = Mock()
        client._show_search_results = Mock()

        called_urls = []
        def fake_send(url, return_type='json', **kwargs):
            called_urls.append(url)
            if 'Search?q=' in url:
                return [{'id': 101}] if '&type=1' in url else []
            return {
                'title': 'Show A', 'country': 'Thailand', 'episodesCount': 10,
                'type': 'TVSeries', 'status': 'Ongoing', 'episodes': [],
                'releaseDate': '2026-01-01',
            }

        client._send_request = fake_send
        res = client.search('Show A', media_type='tv')
        self.assertEqual(res[1]['title'], 'Show A')
        search_urls = [u for u in called_urls if 'Search?q=' in u]
        self.assertEqual(len(search_urls), 2)
        self.assertTrue(any('&type=1' in u for u in search_urls))
        self.assertTrue(any('&type=3' in u for u in search_urls))
        self.assertFalse(any('&type=2' in u or '&type=4' in u for u in search_urls))


if __name__ == '__main__':
    unittest.main()

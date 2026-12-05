import json
import sys
import types
import unittest
from unittest.mock import Mock

# Keep runnable in minimal test environments without optional runtime deps.
if 'Cryptodome' not in sys.modules:
    cipher = types.ModuleType('Cryptodome.Cipher')
    cipher.AES = types.SimpleNamespace(block_size=16)
    crypto = types.ModuleType('Cryptodome')
    crypto.Cipher = cipher
    sys.modules['Cryptodome'] = crypto
    sys.modules['Cryptodome.Cipher'] = cipher
if 'tqdm' not in sys.modules:
    tqdm = types.ModuleType('tqdm.auto')
    tqdm.tqdm = lambda iterable=None, **kwargs: iterable
    sys.modules['tqdm'] = types.ModuleType('tqdm')
    sys.modules['tqdm.auto'] = tqdm

from Clients.DramaHQClient import DramaHQClient


class DramaHQClientTests(unittest.TestCase):
    def setUp(self):
        self.client = DramaHQClient({'base_url': 'https://dramahq.tv/'})
        self.client.req_session = Mock()
        self.client.req_session.get.return_value = Mock(status_code=200, text='')

    def test_search_parses_catalog_results(self):
        resp = Mock()
        resp.status_code = 200
        resp.json.return_value = {
            'results': [{
                'id': 315323,
                'title': 'The Hidden Shadows',
                'detailUrl': '/drama/the-hidden-shadows',
                'originCountry': 'TH',
                'releaseDate': '2026-10-23',
                'episodesCount': 16,
                'mediaType': 'tv',
                'overview': 'Twin sisters story.',
            }]
        }
        self.client._send_request = Mock(return_value=resp)

        results = self.client.search('The Hidden Shadows')
        self.assertEqual(len(results), 1)
        self.assertEqual(results[1]['title'], 'The Hidden Shadows')
        self.assertEqual(results[1]['year'], '2026')
        self.assertEqual(results[1]['country'], 'TH')
        self.assertEqual(results[1]['detailUrl'], '/drama/the-hidden-shadows')

    def test_fetch_episodes_list_and_links_with_locked_episode(self):
        detail_payload = {
            'cleanSlug': 'the-hidden-shadows',
            'episodes': [
                {'seasonNumber': 1, 'episodeNumber': 1, 'isLocked': False,
                 'watchUrl': '/watch/drama/the-hidden-shadows/season-1/episode-1'},
                {'seasonNumber': 1, 'episodeNumber': 2, 'isLocked': True,
                 'watchUrl': '/watch/drama/the-hidden-shadows/season-1/episode-2'},
            ],
        }
        watch_payload = {
            'cleanSlug': 'the-hidden-shadows',
            'warmPayload': {
                'audioLanguageGroups': [{
                    'languageCode': 'th',
                    'servers': [{
                        'directCdnUrl': 'https://cdn.example/master.m3u8',
                        'providerId': 'kisskh',
                    }],
                }],
                'subtitleTracks': [
                    {'label': 'English', 'url': '/subs/en.vtt'},
                ],
            },
        }
        detail_html = f'<script type="application/json">{json.dumps(detail_payload)}</script>'
        watch_html = f'<script type="application/json">{json.dumps(watch_payload)}</script>'

        self.client._send_request = Mock(side_effect=[detail_html, watch_html])
        self.client._get_download_links = Mock(return_value={
            '720': {'downloadLink': 'https://cdn.example/720.m3u8', 'downloadType': 'hls', 'resolution_size': '100 MB'}
        })

        eps = self.client.fetch_episodes_list({
            'title': 'The Hidden Shadows',
            'detailUrl': '/drama/the-hidden-shadows',
        })
        self.assertEqual(len(eps), 2)
        self.assertFalse(eps[0]['isLocked'])
        self.assertTrue(eps[1]['isLocked'])

        links = self.client.fetch_episode_links(eps, {'start': 1, 'end': 2})
        self.assertIn(1, links)
        self.assertNotIn(2, links)
        self.assertEqual(
            self.client.udb_episode_dict[1]['subtitles'],
            {'English': 'https://dramahq.tv/subs/en.vtt'},
        )

    def test_orbit_502_audio_falls_back_to_second_orbit_source(self):
        extract_resp = Mock(status_code=200)
        extract_resp.json.return_value = {'success': True}
        orbit_resp = Mock(status_code=200)
        orbit_resp.json.return_value = {
            'success': True,
            'streamUrl': '/api/v1/orbit/hls/tv:304367:s1:e2/0/master.m3u8',
            'sources': [
                {'url': '/api/v1/orbit/hls/tv:304367:s1:e2/0/master.m3u8'},
                {'url': '/api/v1/orbit/hls/tv:304367:s1:e2/1/master.m3u8'},
            ],
        }
        self.client._send_request = Mock(side_effect=[extract_resp, '', orbit_resp])
        self.client._get_download_links = Mock(side_effect=[
            {'720': {'downloadLink': 'https://dramahq.tv/api/v1/orbit/hls/0/master.m3u8',
                     'audioLink': 'https://dramahq.tv/api/v1/orbit/hls/0/audio.m3u8',
                     'downloadType': 'hls', 'resolution_size': '1280x720'}},
            {'720': {'downloadLink': 'https://dramahq.tv/api/v1/orbit/hls/1/master.m3u8',
                     'audioLink': 'https://dramahq.tv/api/v1/orbit/hls/1/audio.m3u8',
                     'downloadType': 'hls', 'resolution_size': '1280x720'}},
        ])
        self.client._is_hls_playable = Mock(side_effect=[False, True])

        eps = [{'episode': 2, 'season': 1, 'tmdbId': 304367, 'mediaType': 'tv',
                'watchUrl': '/watch/drama/the-secret-of-girls/season-1/episode-2', 'isLocked': False}]
        links = self.client.fetch_episode_links(eps, {'start': 2, 'end': 2})
        self.assertIn('/1/master.m3u8', links[2]['720']['downloadLink'])

    def test_null_warm_payload_falls_back_to_extract_api(self):
        watch_html = f'<script type="application/json">{json.dumps({"tmdbId": 304367, "mediaType": "tv", "season": 1, "episode": 1, "warmPayload": None})}</script>'
        extract_resp = Mock()
        extract_resp.status_code = 200
        extract_resp.json.return_value = {
            'success': True,
            'audioLanguageGroups': [{
                'servers': [{'directCdnUrl': 'https://cdn.example/ep1/index.m3u8'}],
            }],
            'subtitleTracks': [{'label': 'English (KissKH)', 'url': '/api/v1/subtitles/kisskh?url=en.srt'}],
        }
        self.client._send_request = Mock(side_effect=[watch_html, extract_resp])
        self.client._get_download_links = Mock(return_value={
            '1080': {'downloadLink': 'https://cdn.example/ep1/index.m3u8', 'downloadType': 'hls', 'resolution_size': '1920x1080'}
        })

        eps = [{'episode': 1, 'season': 1, 'mediaType': 'tv',
                'watchUrl': '/watch/drama/the-secret-of-girls/season-1/episode-1', 'isLocked': False}]
        links = self.client.fetch_episode_links(eps, {'start': 1, 'end': 1})
        self.assertIn(1, links)
        self.assertIn('English (KissKH)', self.client.udb_episode_dict[1]['subtitles'])

    def test_extract_api_called_directly_when_tmdbid_present(self):
        extract_resp = Mock()
        extract_resp.status_code = 200
        extract_resp.json.return_value = {
            'success': True,
            'audioLanguageGroups': [{
                'servers': [{'directCdnUrl': 'https://cdn.example/ep1/index.m3u8'}],
            }],
        }
        self.client._send_request = Mock(return_value=extract_resp)
        self.client._get_download_links = Mock(return_value={
            '1080': {'downloadLink': 'https://cdn.example/ep1/index.m3u8', 'downloadType': 'hls', 'resolution_size': '1920x1080'}
        })

        eps = [{'episode': 1, 'season': 1, 'tmdbId': 304367, 'mediaType': 'tv',
                'watchUrl': '/watch/drama/the-secret-of-girls/season-1/episode-1', 'isLocked': False}]
        links = self.client.fetch_episode_links(eps, {'start': 1, 'end': 1})
        self.assertIn(1, links)
        self.assertIn('/api/v1/extract/tv/304367/1/1', self.client._send_request.call_args_list[0].args[0])
        self.assertFalse(any('/watch/drama/' in c.args[0] for c in self.client._send_request.call_args_list))

    def test_403_primary_stream_falls_back_to_orbit(self):
        extract_resp = Mock()
        extract_resp.status_code = 200
        extract_resp.json.return_value = {
            'success': True,
            'audioLanguageGroups': [{'servers': [{'directCdnUrl': 'https://cdn.example/403/index.m3u8'}]}],
        }
        orbit_resp = Mock()
        orbit_resp.status_code = 200
        orbit_resp.json.return_value = {
            'success': True,
            'streamUrl': '/api/v1/orbit/hls/tv%3A304367%3As1%3Ae1/0/master.m3u8',
            'subtitles': [{'label': 'English', 'url': '/api/v1/orbit/vtt?u=en.vtt'}],
        }
        self.client._send_request = Mock(side_effect=[extract_resp, orbit_resp])
        self.client._is_hls_playable = Mock(side_effect=[False, True])
        self.client._get_download_links = Mock(side_effect=[
            {'1080': {'downloadLink': 'https://cdn.example/403/index.m3u8', 'downloadType': 'hls', 'resolution_size': '1920x1080'}},
            {'1080': {'downloadLink': 'https://dramahq.tv/api/v1/orbit/hls/tv%3A304367%3As1%3Ae1/0/master.m3u8', 'downloadType': 'hls', 'resolution_size': None}},
        ])

        eps = [{'episode': 1, 'season': 1, 'tmdbId': 304367, 'mediaType': 'tv',
                'watchUrl': '/watch/drama/the-secret-of-girls/season-1/episode-1', 'isLocked': False}]
        links = self.client.fetch_episode_links(eps, {'start': 1, 'end': 1})
        self.assertIn('orbit/hls', links[1]['1080']['downloadLink'])
        self.assertEqual(
            self.client.udb_episode_dict[1]['subtitles'],
            {'English': 'https://dramahq.tv/api/v1/orbit/vtt?u=en.vtt'},
        )


if __name__ == '__main__':
    unittest.main()

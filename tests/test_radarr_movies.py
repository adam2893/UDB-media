import ast
import json
import logging
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock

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
from Clients.RadarrClient import RadarrClient
from Clients.SeriesMatcher import SeriesMatcher
from Clients.SevenMoviesClient import SevenMoviesClient
from Clients.TmdbClient import TmdbClient


def movie_daemon_type():
    tree = ast.parse((Path(__file__).resolve().parents[1] / 'udb_sonarr.py').read_text())
    methods = [node for cls in tree.body if isinstance(cls, ast.ClassDef)
               for node in cls.body if isinstance(node, ast.FunctionDef)
               and node.name in ('_enrich_movie_origin', 'find_movie_on_clients')]
    namespace = {'SeriesMatcher': SeriesMatcher, 'Dict': dict,
                 'colprint': lambda *args, **kwargs: None}
    exec(compile(ast.Module(body=methods, type_ignores=[]), '<movie matching>', 'exec'), namespace)
    return type('MovieDaemon', (), {m.name: namespace[m.name] for m in methods})


class RadarrMovieTests(unittest.TestCase):
    def test_radarr_client_missing_tags_paths_and_filename(self):
        client = RadarrClient({'url': 'http://radarr.local:7878', 'api_key': 'abc', 'root_folder': '/movies'})
        client._request = Mock(side_effect=[
            [
                {'id': 1, 'title': 'Movie A', 'monitored': True, 'hasFile': False, 'tags': [10]},
                {'id': 2, 'title': 'Movie B', 'monitored': True, 'hasFile': True, 'tags': [10]},
                {'id': 3, 'title': 'Movie C', 'monitored': False, 'hasFile': False, 'tags': [10]},
            ],
            [{'id': 10, 'label': 'asianmovie'}],
        ])

        missing = client.get_monitored_missing_movies()
        self.assertEqual([m['id'] for m in missing], [1])
        filtered = client.filter_movies_by_tags(missing, ['asianmovie'])
        self.assertEqual(len(filtered), 1)

        movie = {'id': 1, 'title': 'How to Make Millions: Before Grandma Dies', 'year': 2024, 'path': '/old/How to Make Millions (2024)'}
        self.assertEqual(client.get_movie_path(movie), '/movies/How to Make Millions (2024)')
        self.assertEqual(client.get_movie_filename(movie), 'How to Make Millions Before Grandma Dies (2024).mkv')

    def test_dramahq_movie_episodes_list(self):
        client = DramaHQClient({'base_url': 'https://dramahq.tv/'})
        html = f'<script type="application/json">{json.dumps({"cleanSlug": "bad-genius-2017", "episodes": []})}</script>'
        client._send_request = Mock(return_value=html)
        eps = client.fetch_episodes_list({'title': 'Bad Genius', 'detailUrl': '/movie/bad-genius-2017', 'series_type': 'movie'})
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0]['watchUrl'], '/watch/movie/bad-genius-2017')
        self.assertEqual(eps[0]['episode'], 1)

    def test_sevenmovies_lookup_movie(self):
        client = SevenMoviesClient({'base_url': 'https://7movies.ac'})
        resp = Mock()
        resp.status_code = 200
        resp.text = '<html><body><h1>Bad Genius</h1><span>2017</span></body></html>'
        client._request = Mock(return_value=resp)
        matched = client.lookup_movie({'tmdbId': 458737})
        self.assertIsNotNone(matched)
        self.assertEqual(matched['media_type'], 'movie')
        self.assertEqual(matched['episodes'][0]['episode'], 1)

    def test_tmdb_movie_aliases_and_origin(self):
        client = TmdbClient('secret')
        client._get = Mock(side_effect=[
            {'titles': [{'title': 'Chalard Games Goeng'}]},
            {'title': 'Bad Genius', 'original_title': 'ฉลาดเกมส์โกง', 'overview': 'Exam cheating.', 'production_countries': [{'iso_3166_1': 'TH'}]},
        ])
        aliases = client.get_movie_aliases(458737)
        self.assertEqual(aliases, ['Chalard Games Goeng', 'Bad Genius', 'ฉลาดเกมส์โกง'])
        self.assertEqual(client.get_movie_overview(458737), 'Exam cheating.')
        self.assertEqual(client.get_movie_origin_countries(458737), ['TH'])

    def test_find_movie_on_clients_prefers_movie_entry_and_uses_aliases(self):
        daemon = movie_daemon_type()()
        daemon.logger = logging.getLogger(__name__)
        daemon.matcher = SeriesMatcher()
        daemon.title_aliases = {'Bad Genius': ['Chalard Games Goeng']}
        daemon.tmdb_client = Mock()
        daemon.tmdb_client.get_movie_origin_countries.return_value = ['TH']
        daemon.tmdb_client.get_movie_aliases.return_value = []
        daemon.tmdb_client.get_movie_overview.return_value = ''
        site = Mock()
        site.search.side_effect = (
            lambda q: {
                1: {'title': 'Bad Genius', 'year': '2017', 'country': 'Thailand', 'series_type': 'tv'},
                2: {'title': 'Bad Genius', 'year': '2017', 'country': 'Thailand', 'series_type': 'movie'},
            } if q == 'Bad Genius' else {}
        )
        daemon.site_client_names = ['dramahq']
        daemon.site_clients = {'dramahq': site}

        found = daemon.find_movie_on_clients('Bad Genius', {'id': 9, 'title': 'Bad Genius', 'year': 2017, 'tmdbId': 458737})
        self.assertIsNotNone(found)
        self.assertEqual(found[2]['series_type'], 'movie')


if __name__ == '__main__':
    unittest.main()

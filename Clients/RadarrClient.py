__author__ = 'UDB-Sonarr Fork'

import logging
import time
import requests
from typing import List, Dict, Optional, Any


class RadarrClient:
    '''
    Radarr v3/v4 API client for polling monitored movies without files
    and triggering movie rescans after downloads complete.
    '''

    def __init__(self, config: Dict[str, Any]):
        self.base_url = config['url'].rstrip('/')
        self.api_key = config['api_key']
        api_version = config.get('api_version', 'v3').lower().lstrip('/')
        self.logger = logging.getLogger()
        if api_version != 'v3':
            self.logger.warning(
                f'Radarr API version is always v3. Ignoring configured api_version "{api_version}"'
            )
            api_version = 'v3'
        self.api_version = api_version
        self.root_folder = config.get('root_folder')
        self.request_timeout = config.get('request_timeout', 60)

        self.api_base = f'{self.base_url}/api/{self.api_version}'
        self.headers = {
            'X-Api-Key': self.api_key,
            'Accept': 'application/json',
            'Content-Type': 'application/json',
        }
        self.session = requests.Session()
        self.session.headers.update(self.headers)
        self.logger.debug(f'RadarrClient initialized: {self.base_url} (API {self.api_version})')

    def _request(self, method: str, endpoint: str, params: Optional[Dict] = None,
                 json_body: Optional[Dict] = None) -> Any:
        '''Make an authenticated request to Radarr API.'''
        url = f'{self.api_base}/{endpoint.lstrip("/")}'
        self.logger.debug(f'Radarr API {method} {url} params={params} body={json_body}')
        response = None
        try:
            response = self.session.request(
                method, url, params=params, json=json_body,
                timeout=self.request_timeout,
            )
            response.raise_for_status()
            if response.content:
                return response.json()
            return None
        except requests.exceptions.HTTPError as e:
            self.logger.error(f'Radarr API error: {e} - {response.text if response else "no response"}')
            raise
        except requests.exceptions.RequestException as e:
            self.logger.error(f'Radarr API connection error: {e}')
            raise

    def test_connection(self) -> bool:
        '''Test API connectivity. Returns True if Radarr responds.'''
        try:
            self._request('GET', 'system/status')
            self.logger.info('Radarr connection test: OK')
            return True
        except Exception as e:
            self.logger.error(f'Radarr connection test failed: {e}')
            return False

    def get_monitored_missing_movies(self) -> List[Dict[str, Any]]:
        '''
        Get all monitored movies from Radarr that do not have a file yet.
        '''
        try:
            all_movies = self._request('GET', 'movie') or []
            missing = [
                m for m in all_movies
                if m.get('monitored', False) and not m.get('hasFile', False)
            ]
            self.logger.info(
                f'Radarr: {len(missing)} monitored missing movie(s) (of {len(all_movies)} total)'
            )
            return missing
        except Exception as e:
            self.logger.error(f'Failed to fetch movies from Radarr: {e}')
            return []

    def get_tags(self) -> Dict[str, int]:
        '''Get Radarr tags as {label_lower: id} mapping.'''
        try:
            tags = self._request('GET', 'tag') or []
            return {str(t['label']).lower(): t['id'] for t in tags}
        except Exception as e:
            self.logger.error(f'Failed to fetch tags from Radarr: {e}')
            return {}

    def filter_movies_by_tags(self, movies: List[Dict[str, Any]],
                              tag_labels: List[str]) -> List[Dict[str, Any]]:
        '''Keep only movies carrying at least one of the given tag labels.'''
        if not tag_labels:
            return movies
        wanted = {t.strip().lower() for t in tag_labels if t.strip()}
        if not wanted:
            return movies

        tag_map = self.get_tags()
        wanted_ids = {tag_map[label] for label in wanted if label in tag_map}
        if not wanted_ids:
            self.logger.warning(f'None of configured Radarr tags {sorted(wanted)} exist in Radarr')
            return []

        filtered = [m for m in movies if wanted_ids & set(m.get('tags', []))]
        self.logger.info(
            f'Radarr tag filter {sorted(wanted)}: {len(filtered)}/{len(movies)} movie(s) matched'
        )
        return filtered

    def trigger_rescan(self, movie_id: int) -> Optional[Dict]:
        '''Trigger a RescanMovie command in Radarr so it imports the downloaded file.'''
        try:
            result = self._request('POST', 'command', json_body={
                'name': 'RescanMovie',
                'movieId': movie_id,
            })
            self.logger.info(f'Radarr: RescanMovie triggered for movie {movie_id}')
            return result
        except Exception as e:
            self.logger.error(f'Failed to trigger rescan for movie {movie_id}: {e}')
            return None

    def wait_for_command(self, command_id: int, timeout: int = 120,
                         poll_interval: float = 2.0) -> Optional[str]:
        '''Poll a Radarr command until it finishes or times out.'''
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                cmd = self._request('GET', f'command/{command_id}')
                status = (cmd or {}).get('status', '').lower()
                if status in ('completed', 'failed', 'aborted', 'cancelled'):
                    self.logger.debug(f'Radarr command {command_id} finished: {status}')
                    return status
            except Exception as e:
                self.logger.debug(f'Radarr command {command_id} poll error: {e}')
                return None
            time.sleep(poll_interval)
        self.logger.warning(f'Radarr command {command_id} timed out after {timeout}s')
        return 'timeout'

    def get_imported_movie_path(self, movie_id: int) -> Optional[str]:
        '''
        Return the final Radarr path if the movie now has a file, '' if still
        missing, or None if Radarr could not be reached.
        '''
        try:
            movie = self._request('GET', f'movie/{movie_id}')
            if movie and movie.get('hasFile'):
                mf = movie.get('movieFile') or {}
                return mf.get('path') or mf.get('relativePath') or movie.get('path') or ''
            return ''
        except Exception as e:
            self.logger.error(f'Failed to fetch movie status for {movie_id}: {e}')
            return None

    def get_movie_path(self, movie: Dict[str, Any]) -> str:
        '''Get the target folder path for a Radarr movie.'''
        if self.root_folder:
            radarr_path = (movie.get('path') or '').rstrip('/')
            if radarr_path:
                if radarr_path.startswith(self.root_folder.rstrip('/') + '/'):
                    return radarr_path
                folder_name = radarr_path.split('/')[-1]
            else:
                title = movie.get('title', 'Unknown')
                year = movie.get('year', '')
                folder_name = f'{title} ({year})' if year and f'({year})' not in title else title
            for char in ['/', '\\', '"', ':', '?', '|', '<', '>', '*']:
                folder_name = folder_name.replace(char, '')
            return f'{self.root_folder.rstrip("/")}/{folder_name}'
        return movie.get('path', '')

    @staticmethod
    def get_movie_filename(movie: Dict[str, Any], extension: str = 'mkv') -> str:
        '''Generate a Radarr-compatible filename: "Movie Title (2025).mkv".'''
        title = movie.get('title', 'Unknown')
        year = movie.get('year', '')
        for char in ['/', '\\', '"', ':', '?', '|', '<', '>', '*']:
            title = title.replace(char, '')
        if year and f'({year})' not in title:
            return f'{title} ({year}).{extension}'
        return f'{title}.{extension}'

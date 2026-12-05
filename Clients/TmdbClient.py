__author__ = 'UDB-Sonarr Fork'

import logging
import requests
from typing import Dict, List, Optional


class TmdbClient:
    '''
    Thin TMDB API client used to resolve alternate/original titles for a
    series, so the matcher can recognize shows whose site title differs
    from Sonarr's title (common for Thai BL / localized dramas).

    Optional — only active when an api_key is configured.
    '''

    BASE_URL = 'https://api.themoviedb.org/3'

    def __init__(self, api_key: str, timeout: int = 10):
        self.api_key = api_key
        self.timeout = timeout
        self.logger = logging.getLogger()
        self.session = requests.Session()
        # resolved_tmdb_id -> list of alias titles
        self._alias_cache: Dict[int, List[str]] = {}
        # resolved_tmdb_id -> English overview string
        self._overview_cache: Dict[int, str] = {}
        # Share successful TV details across aliases, overview and origin lookups.
        self._detail_cache: Dict[int, Dict] = {}
        self._origin_cache: Dict[int, List[str]] = {}
        self._movie_detail_cache: Dict[int, Dict] = {}
        self._movie_alias_cache: Dict[int, List[str]] = {}

    def _get_series_detail(self, tmdb_id: int) -> Dict:
        if tmdb_id not in self._detail_cache:
            detail = self._get(f'/tv/{tmdb_id}')
            if not isinstance(detail, dict):
                raise ValueError('Invalid TMDB series detail response')
            self._detail_cache[tmdb_id] = detail
        return self._detail_cache[tmdb_id]

    def _get(self, path: str, params: Optional[Dict] = None):
        params = dict(params or {})
        params['api_key'] = self.api_key
        resp = self.session.get(f'{self.BASE_URL}{path}', params=params, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def _find_tmdb_id(self, tvdb_id: int) -> Optional[int]:
        '''Resolve a TVDB id to a TMDB id via TMDB's /find endpoint.'''
        try:
            data = self._get(f'/find/{tvdb_id}', params={'external_source': 'tvdb_id'})
            results = data.get('tv_results', [])
            if results:
                return results[0].get('id')
        except Exception:
            self.logger.warning(f'TMDB /find failed for tvdb {tvdb_id}')
        return None

    def get_series_aliases(self, tmdb_id: Optional[int] = None,
                           tvdb_id: Optional[int] = None) -> List[str]:
        '''
        Return alternate + original titles for a series.

        Args:
            tmdb_id: TMDB id from Sonarr (v4 series objects carry this)
            tvdb_id: TVDB id (v3 fallback; resolved via TMDB /find)

        Returns list of title strings (may be empty if TMDB unreachable
        or the series is unknown there).
        '''
        resolved = tmdb_id
        if not resolved and tvdb_id:
            resolved = self._find_tmdb_id(tvdb_id)
        if not resolved:
            return []

        if resolved in self._alias_cache:
            return self._alias_cache[resolved]

        aliases: List[str] = []
        try:
            data = self._get(f'/tv/{resolved}/alternative_titles')
            for entry in data.get('titles', []) or []:
                title = entry.get('title')
                if title and title not in aliases:
                    aliases.append(title)
        except Exception as e:
            self.logger.warning(f'TMDB alternative_titles failed for id {resolved}: {e}')

        try:
            detail = self._get_series_detail(resolved)
            for key in ('name', 'original_name'):
                val = detail.get(key)
                if val and val not in aliases:
                    aliases.append(val)
        except Exception as e:
            self.logger.warning(f'TMDB series detail failed for id {resolved}: {e}')

        self._alias_cache[resolved] = aliases
        if aliases:
            self.logger.info(f'TMDB: {len(aliases)} alternate title(s) for tmdb id {resolved}')
            self.logger.debug(f'TMDB aliases: {aliases}')
        return aliases

    def get_series_overview(self, tmdb_id: Optional[int] = None,
                            tvdb_id: Optional[int] = None) -> str:
        '''Return the English overview/synopsis for a series from TMDB.'''
        resolved = tmdb_id
        if not resolved and tvdb_id:
            resolved = self._find_tmdb_id(tvdb_id)
        if not resolved:
            return ''
        if resolved in self._overview_cache:
            return self._overview_cache[resolved]
        try:
            detail = self._get_series_detail(resolved)
            overview = detail.get('overview', '')
        except Exception:
            self.logger.warning(f'TMDB overview fetch failed for id {resolved}')
            return ''
        self._overview_cache[resolved] = overview
        return overview

    def get_series_origin_countries(self, tmdb_id: Optional[int] = None,
                                    tvdb_id: Optional[int] = None) -> List[str]:
        '''Return production origin country codes, not language or title regions.'''
        resolved = tmdb_id
        if not resolved and tvdb_id:
            resolved = self._find_tmdb_id(tvdb_id)
        if not resolved:
            return []
        if resolved in self._origin_cache:
            return list(self._origin_cache[resolved])
        try:
            detail = self._get_series_detail(resolved)
        except Exception:
            # Request exceptions can include a URL containing the API key.
            self.logger.warning(f'TMDB origin fetch failed for id {resolved}')
            return []
        metadata = detail.get('origin_country')
        countries = []
        if isinstance(metadata, list):
            for country in metadata:
                if (isinstance(country, str) and len(country) == 2
                        and country.isascii() and country.isalpha()):
                    code = country.upper()
                    if code not in countries:
                        countries.append(code)
        self._origin_cache[resolved] = countries
        return list(countries)

    def _get_movie_detail(self, tmdb_id: int) -> Dict:
        if tmdb_id not in self._movie_detail_cache:
            detail = self._get(f'/movie/{tmdb_id}')
            if not isinstance(detail, dict):
                raise ValueError('Invalid TMDB movie detail response')
            self._movie_detail_cache[tmdb_id] = detail
        return self._movie_detail_cache[tmdb_id]

    def get_movie_aliases(self, tmdb_id: Optional[int] = None) -> List[str]:
        '''Return alternate + original titles for a movie from TMDB.'''
        if not tmdb_id:
            return []
        if tmdb_id in self._movie_alias_cache:
            return self._movie_alias_cache[tmdb_id]

        aliases: List[str] = []
        try:
            data = self._get(f'/movie/{tmdb_id}/alternative_titles')
            for entry in data.get('titles', []) or []:
                title = entry.get('title')
                if title and title not in aliases:
                    aliases.append(title)
        except Exception as e:
            self.logger.warning(f'TMDB movie alternative_titles failed for id {tmdb_id}: {e}')

        try:
            detail = self._get_movie_detail(tmdb_id)
            for key in ('title', 'original_title'):
                val = detail.get(key)
                if val and val not in aliases:
                    aliases.append(val)
        except Exception as e:
            self.logger.warning(f'TMDB movie detail failed for id {tmdb_id}: {e}')

        self._movie_alias_cache[tmdb_id] = aliases
        return aliases

    def get_movie_overview(self, tmdb_id: Optional[int] = None) -> str:
        if not tmdb_id:
            return ''
        try:
            return self._get_movie_detail(tmdb_id).get('overview', '')
        except Exception:
            return ''

    def get_movie_origin_countries(self, tmdb_id: Optional[int] = None) -> List[str]:
        if not tmdb_id:
            return []
        try:
            detail = self._get_movie_detail(tmdb_id)
        except Exception:
            return []
        countries: List[str] = []
        for country in detail.get('origin_country') or []:
            if isinstance(country, str) and len(country) == 2 and country.isascii() and country.isalpha():
                code = country.upper()
                if code not in countries:
                    countries.append(code)
        if not countries:
            for pc in detail.get('production_countries') or []:
                code = (pc.get('iso_3166_1') or '').upper() if isinstance(pc, dict) else ''
                if len(code) == 2 and code.isascii() and code.isalpha() and code not in countries:
                    countries.append(code)
        return countries

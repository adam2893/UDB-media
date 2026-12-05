__author__ = 'UDB-Sonarr Fork'

import json
import re
from urllib.parse import quote_plus, urljoin

from Clients.BaseClient import BaseClient


class DramaHQClient(BaseClient):
    '''
    All-in-one client for dramahq.tv
    '''

    def __init__(self, config, session=None):
        configured = config.get('base_url', 'https://dramahq.tv/')
        self.base_url = configured.rstrip('/') + '/'
        self.search_url = self.base_url + config.get('search_url', 'api/v1/catalog/search?q=')
        self.search_limit = config.get('search_limit', 20)
        self.selector_strategy = config.get('alternate_resolution_selector', 'highest')
        self.preferred_urls = config.get('preferred_urls') or []
        self.blacklist_urls = config.get('blacklist_urls') or []
        self.hls_size_accuracy = config.get('hls_size_accuracy', 0)
        super().__init__(config.get('request_timeout', 30), session,
                         daemon_mode=config.get('daemon_mode', False))
        self.logger.debug(f'DramaHQ client initialized with {config = }')

    def _headers(self, referer=None):
        return {
            'Accept': 'application/json, text/plain, */*',
            'Referer': referer or self.base_url,
            'Origin': self.base_url.rstrip('/'),
        }

    @staticmethod
    def _extract_page_json(html):
        '''Extract DramaHQ embedded state JSON from an HTML page.'''
        if not html:
            return None
        for match in re.finditer(
            r'<script[^>]*type=["\']application/json["\'][^>]*>(.*?)</script>',
            html,
            re.S,
        ):
            try:
                data = json.loads(match.group(1))
            except Exception:
                continue
            if isinstance(data, dict) and any(
                k in data for k in ('cleanSlug', 'episodes', 'warmPayload', 'detail')
            ):
                return data
        return None

    # step-1
    def search(self, keyword):
        '''
        Search DramaHQ catalog for a drama/series by keyword.
        '''
        search_results = {}
        sep = '&' if '?' in self.search_url else '?'
        url = f'{self.search_url}{quote_plus(keyword)}{sep}page=1'
        self.logger.debug(f'Searching DramaHQ for {keyword!r}: {url}')

        resp = self._send_request(url, referer=self.base_url, extra_headers=self._headers(), return_type='raw', silent=True)
        if resp is None or getattr(resp, 'status_code', 0) != 200:
            self.logger.warning(f'DramaHQ search failed for {keyword!r}')
            return search_results

        try:
            payload = resp.json()
        except Exception:
            self.logger.warning('DramaHQ search returned invalid JSON')
            return search_results

        results = payload.get('results') or []
        idx = 1
        for entry in results[:self.search_limit]:
            if not isinstance(entry, dict):
                continue
            detail_url = entry.get('detailUrl') or ''
            if not detail_url:
                continue
            title = entry.get('title') or entry.get('name') or entry.get('originalName') or ''
            if not title:
                continue

            release_date = entry.get('releaseDate') or entry.get('firstAirDate') or ''
            year = str(release_date).split('-')[0] if release_date else 'XXXX'
            if not year.isdigit():
                year = 'XXXX'

            search_results[idx] = {
                'title': title,
                'series_id': entry.get('id') or detail_url,
                'detailUrl': detail_url,
                'country': entry.get('originCountry') or '',
                'year': year,
                'episodesCount': entry.get('episodesCount') or 0,
                'series_type': entry.get('mediaType') or 'tv',
                'description': entry.get('overview') or '',
            }
            idx += 1

        return search_results

    # step-2
    def fetch_episodes_list(self, target_series):
        '''
        Fetch episode list from DramaHQ drama detail page.
        '''
        detail_url = target_series.get('detailUrl')
        if not detail_url:
            return []

        full_url = urljoin(self.base_url, detail_url)
        html = self._send_request(full_url, referer=self.base_url, extra_headers=self._headers(), return_type='text', silent=True)
        data = self._extract_page_json(html)
        if not data:
            self.logger.warning(f'DramaHQ detail page had no embedded state: {full_url}')
            return []

        tmdb_id = data.get('tmdbId') or target_series.get('series_id')
        media_type = data.get('mediaType') or target_series.get('series_type') or 'tv'
        episodes = data.get('episodes') or []
        title = target_series.get('title', 'Drama')
        if not episodes and (media_type == 'movie' or '/movie/' in detail_url):
            slug = data.get('cleanSlug') or detail_url.rstrip('/').split('/')[-1]
            watch_url = f'/watch/movie/{slug}'
            return [{
                'episode': 1,
                'season': 1,
                'tmdbId': tmdb_id,
                'mediaType': 'movie',
                'episodeName': f'{title} Movie',
                'episodeId': watch_url,
                'watchUrl': watch_url,
                'isLocked': False,
            }]

        all_episodes = []
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            ep_num = ep.get('episodeNumber')
            watch_url = ep.get('watchUrl')
            if ep_num is None or not watch_url:
                continue
            season_num = ep.get('seasonNumber') or 1
            all_episodes.append({
                'episode': int(ep_num) if float(ep_num).is_integer() else float(ep_num),
                'season': int(season_num),
                'tmdbId': tmdb_id,
                'mediaType': media_type,
                'episodeName': f'{title} S{int(season_num):02d}E{int(ep_num):02d}',
                'episodeId': watch_url,
                'watchUrl': watch_url,
                'isLocked': bool(ep.get('isLocked', False)),
            })

        return sorted(all_episodes, key=lambda x: (x['season'], x['episode']))

    def _extract_stream_and_subs(self, payload):
        '''Extract best stream URL and subtitle dict from warmPayload or extract JSON.'''
        if not isinstance(payload, dict):
            return None, {}
        wp = payload.get('warmPayload') if 'warmPayload' in payload else payload
        if not isinstance(wp, dict) or not wp:
            return None, {}

        link = None
        for group in wp.get('audioLanguageGroups') or []:
            for server in group.get('servers') or []:
                candidate = server.get('directCdnUrl') or server.get('streamUrl')
                if candidate:
                    link = urljoin(self.base_url, candidate)
                    break
                for q in server.get('qualities') or []:
                    if q.get('url'):
                        link = urljoin(self.base_url, q['url'])
                        break
                if link:
                    break
            if link:
                break

        if not link:
            for key in ('directStreamUrl', 'streamUrl'):
                if wp.get(key):
                    link = urljoin(self.base_url, wp[key])
                    break

        subtitles = {}
        for sub in (wp.get('subtitleTracks') or wp.get('subtitles') or []):
            if not isinstance(sub, dict):
                continue
            sub_url = sub.get('url') or sub.get('src')
            label = sub.get('label') or sub.get('language') or sub.get('lang')
            if sub_url and label:
                subtitles[label] = urljoin(self.base_url, sub_url)

        return link, subtitles

    def _fetch_orbit_payload(self, episode, watch_data, watch_url):
        '''Fetch stream + subtitles from DramaHQ Orbit (Direct HD) endpoint.'''
        tmdb_id = (watch_data or {}).get('tmdbId') or episode.get('tmdbId')
        if not tmdb_id:
            return None
        media_type = (watch_data or {}).get('mediaType') or episode.get('mediaType') or 'tv'
        if media_type == 'movie':
            orbit_url = f'{self.base_url}api/v1/orbit/extract/movie/{tmdb_id}'
        else:
            season = (watch_data or {}).get('season') or episode.get('season') or 1
            ep_num = (watch_data or {}).get('episode') or episode.get('episode') or 1
            if isinstance(ep_num, float) and ep_num.is_integer():
                ep_num = int(ep_num)
            orbit_url = f'{self.base_url}api/v1/orbit/extract/tv/{tmdb_id}/{season}/{ep_num}'

        resp = self._send_request(
            orbit_url, referer=watch_url, extra_headers=self._headers(watch_url),
            return_type='raw', silent=True,
        )
        if resp is None or getattr(resp, 'status_code', 0) != 200:
            return None
        try:
            data = resp.json()
            return data if isinstance(data, dict) and data.get('success') else None
        except Exception:
            return None

    def _is_hls_playable(self, resolved_links, referer):
        '''Verify the first HLS video (and audio) segment is reachable (status < 400).'''
        if not isinstance(resolved_links, dict) or not resolved_links:
            return False
        first_entry = next(iter(resolved_links.values()), None)
        if not isinstance(first_entry, dict):
            return True

        probe_headers = dict(getattr(self, 'header', {}))
        probe_headers.update(self._headers(referer))
        for key in ('downloadLink', 'audioLink'):
            m3u8_url = first_entry.get(key) or ''
            if not m3u8_url or '.m3u8' not in m3u8_url.split('?')[0].lower():
                continue
            try:
                m3u8_resp = self.req_session.get(m3u8_url, headers=probe_headers, timeout=10)
                if m3u8_resp.status_code >= 400:
                    return False
                seg_line = next((l.strip() for l in m3u8_resp.text.splitlines() if l.strip() and not l.startswith('#')), None)
                if not seg_line:
                    continue
                seg_url = urljoin(m3u8_url, seg_line)
                seg_resp = self.req_session.get(seg_url, headers=probe_headers, timeout=10)
                if seg_resp.status_code >= 400:
                    return False
            except Exception:
                return False
        return True

    def _orbit_candidate_urls(self, orbit_data):
        '''Return deduplicated stream URLs from Orbit payload (streamUrl + sources[]).'''
        if not isinstance(orbit_data, dict):
            return []
        candidates = []
        seen = set()

        def _add(raw):
            if not raw:
                return
            full = urljoin(self.base_url, raw)
            if full not in seen:
                seen.add(full)
                candidates.append(full)

        _add(orbit_data.get('directStreamUrl'))
        _add(orbit_data.get('streamUrl'))
        for src in orbit_data.get('sources') or []:
            if isinstance(src, dict):
                _add(src.get('directUrl'))
                _add(src.get('url'))
        return candidates

    def _fetch_extract_payload(self, episode, watch_data, watch_url):
        '''Fallback to DramaHQ extract API when SSR warmPayload is null.'''
        tmdb_id = (watch_data or {}).get('tmdbId') or episode.get('tmdbId')
        if not tmdb_id:
            return None
        media_type = (watch_data or {}).get('mediaType') or episode.get('mediaType') or 'tv'
        if media_type == 'movie':
            extract_url = f'{self.base_url}api/v1/extract/movie/{tmdb_id}'
        else:
            season = (watch_data or {}).get('season') or episode.get('season') or 1
            ep_num = (watch_data or {}).get('episode') or episode.get('episode') or 1
            if isinstance(ep_num, float) and ep_num.is_integer():
                ep_num = int(ep_num)
            extract_url = f'{self.base_url}api/v1/extract/tv/{tmdb_id}/{season}/{ep_num}'

        resp = self._send_request(
            extract_url, referer=watch_url, extra_headers=self._headers(watch_url),
            return_type='raw', silent=True,
        )
        if resp is None or getattr(resp, 'status_code', 0) != 200:
            return None
        try:
            data = resp.json()
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    # step-4
    def fetch_episode_links(self, episodes, ep_ranges):
        '''
        Fetch stream links for requested episodes from DramaHQ watch pages.
        '''
        download_links = {}
        if not episodes:
            return download_links

        ep_start, ep_end = ep_ranges['start'], ep_ranges['end']
        specific_eps = ep_ranges.get('specific_no', [])

        for episode in episodes:
            ep = episode.get('episode')
            if not ((float(ep) >= ep_start and float(ep) <= ep_end) or (float(ep) in specific_eps)):
                continue

            if episode.get('isLocked'):
                self.logger.debug(f'DramaHQ episode {ep} is locked / not released yet')
                continue

            watch_url = urljoin(self.base_url, episode.get('watchUrl', ''))
            watch_data = None
            link, subtitles = None, {}
            if episode.get('tmdbId'):
                extract_data = self._fetch_extract_payload(episode, None, watch_url)
                link, subtitles = self._extract_stream_and_subs(extract_data)
            if not link:
                html = self._send_request(watch_url, referer=self.base_url, extra_headers=self._headers(), return_type='text', silent=True)
                watch_data = self._extract_page_json(html)
                link, subtitles = self._extract_stream_and_subs(watch_data)
                if not link and not episode.get('tmdbId'):
                    extract_data = self._fetch_extract_payload(episode, watch_data, watch_url)
                    link, subtitles = self._extract_stream_and_subs(extract_data)

            resolved = None
            if link:
                link_type = 'hls' if '.m3u8' in link.split('?')[0].lower() else 'mp4'
                try:
                    resolved = self._get_download_links(
                        [{'file': link, 'type': link_type}], watch_url, self.preferred_urls, self.blacklist_urls
                    )
                except Exception:
                    resolved = None
                if resolved and not self._is_hls_playable(resolved, watch_url):
                    self.logger.info(f'DramaHQ primary stream returned 403 for ep {ep}; falling back to Orbit')
                    resolved = None
                    link = None

            if not resolved:
                orbit_data = self._fetch_orbit_payload(episode, watch_data, watch_url)
                _, orbit_subs = self._extract_stream_and_subs(orbit_data)
                for candidate_url in self._orbit_candidate_urls(orbit_data):
                    link_type = 'hls' if '.m3u8' in candidate_url.split('?')[0].lower() else 'mp4'
                    try:
                        cand_resolved = self._get_download_links(
                            [{'file': candidate_url, 'type': link_type}], watch_url, self.preferred_urls, self.blacklist_urls
                        )
                    except Exception as e:
                        self.logger.debug(f'DramaHQ Orbit candidate failed for ep {ep}: {e}')
                        continue
                    if cand_resolved and self._is_hls_playable(cand_resolved, watch_url):
                        resolved = cand_resolved
                        link = candidate_url
                        if orbit_subs:
                            subtitles = orbit_subs
                        break
                    self.logger.info(f'DramaHQ Orbit source unavailable for ep {ep}; trying next source')

            if not link or not resolved:
                self.logger.warning(f'DramaHQ: no playable stream found for episode {ep}')
                continue

            self._update_udb_dict(ep, episode)
            self._update_udb_dict(ep, {'streamLink': link, 'refererLink': watch_url})
            if subtitles:
                self._update_udb_dict(ep, {'subtitles': subtitles})

            download_links[ep] = resolved
            self._show_episode_links(ep, resolved, 'Episode')

        return download_links

    # step-5
    def set_out_names(self, target_series):
        drama_title = self._windows_safe_string(target_series['title'])
        target_dir = drama_title if drama_title.endswith(')') else f"{drama_title} ({target_series['year']})"
        return target_dir, None

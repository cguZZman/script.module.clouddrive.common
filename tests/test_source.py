import unittest
from unittest import mock

import kodistubs  # noqa: F401
from clouddrive.common.service.source import Source
from clouddrive.common.ui.utils import KodiUtils

with mock.patch.object(KodiUtils, 'kodi_player_class', return_value=object):
    from clouddrive.common.service.player import KodiPlayer


class SourceRedirectTest(unittest.TestCase):
    def source(self, item):
        s = Source.__new__(Source)  # No HTTP request: only the URL logic is tested.
        s._addonid = 'plugin.googledrive'
        s.path = '/source/Google%20Drive/me/Movies/My%20Movie.mkv'
        s.get_item = lambda driveid, path: item
        return s

    def test_files_go_through_the_local_download_service(self):
        item = {'id': 'f1', 'name': 'My Movie.mkv', 'download_info': {'url': 'https://www.googleapis.com/drive/v3/files/f1?alt=media'}}
        with mock.patch.object(KodiUtils, 'get_service_port', staticmethod(lambda service, addonid=None: {('download', 'plugin.googledrive'): '8588'}[(service, addonid)])):
            url = self.source(item).get_download_url('me', '/Movies/My Movie.mkv')
        self.assertEqual(url, 'http://127.0.0.1:8588/download/me/me/f1/My%20Movie.mkv')
        self.assertNotIn('googleapis', url)

    def test_items_of_another_drive_keep_their_drive(self):
        item = {'id': 'f2', 'name': 'a.mp4', 'drive_id': 'shared', 'download_info': {'url': 'x'}}
        with mock.patch.object(KodiUtils, 'get_service_port', staticmethod(lambda service, addonid=None: '8588')):
            self.assertEqual(self.source(item).get_download_url('me', '/a.mp4'), 'http://127.0.0.1:8588/download/me/shared/f2/a.mp4')

    def test_folders_redirect_to_their_listing(self):
        self.assertEqual(self.source({'id': 'd', 'name': 'Movies', 'folder': {}}).get_download_url('me', '/Movies'), '/source/Google%20Drive/me/Movies/My%20Movie.mkv/')


class SourceSubtitleTest(unittest.TestCase):
    def test_player_quotes_the_path_once_and_replaces_the_query(self):
        player = KodiPlayer()
        player.getPlayingFile = lambda: 'http://localhost:8587/source/Google%20Drive/Ádám/映画/My %25%2F.mkv?old=1#part'
        player.setSubtitles = mock.Mock()
        with mock.patch('clouddrive.common.remote.request.Request') as request, \
                mock.patch.object(KodiUtils, 'get_service_port', return_value='8588'):
            request.return_value.request_json.return_value = {'driveid': 'me', 'subtitles': [{'id': 's1', 'name': 'My 电影.srt'}]}
            player.get_subtitles()
        request.assert_called_once_with('http://localhost:8587/source/Google%20Drive/%C3%81d%C3%A1m/%E6%98%A0%E7%94%BB/My%20%25%2F.mkv?subtitles', None)
        player.setSubtitles.assert_called_once_with('http://127.0.0.1:8588/download/me/me/s1/My%20%E7%94%B5%E5%BD%B1.srt')

    def source(self, cache):
        s = Source.__new__(Source)
        s._system_monitor = s._account_manager = None
        s._items_cache = mock.Mock(get=cache.get, set=cache.__setitem__)
        s.get_item = mock.Mock(return_value={'name': 'Movie.mkv', 'parent': 'folder', 'drive_id': 'shared'})
        s.is_path_possible = mock.Mock()
        s._get_provider = mock.Mock()
        return s

    def test_subtitle_lists_are_reused_even_when_empty(self):
        for subtitles in ([{'id': 's1', 'name': 'Movie.srt'}], []):
            with self.subTest(subtitles=subtitles):
                s = self.source({})
                provider = s._get_provider.return_value
                provider.get_subtitles.return_value = subtitles
                self.assertEqual(s.get_subtitles('me', '/Movie.mkv'), subtitles)
                self.assertEqual(s.get_subtitles('me', '/Movie.mkv'), subtitles)
                provider.get_subtitles.assert_called_once_with('folder', 'Movie.mkv', 'shared')
                s.get_item.assert_called_once_with('me', '/Movie.mkv')

    def test_cached_video_metadata_is_replaced_with_subtitles(self):
        cache = {'me/Movie.mkv-subtitles': {'name': 'Movie.mkv', 'id': 'f1'}}
        s = self.source(cache)
        s._get_provider.return_value.get_subtitles.return_value = []
        self.assertEqual(s.get_subtitles('me', '/Movie.mkv'), [])
        self.assertEqual(cache['me/Movie.mkv-subtitles'], [])

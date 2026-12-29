import unittest
from unittest import mock

import kodistubs  # noqa: F401
from clouddrive.common.service.player import KodiPlayer
from clouddrive.common.service.source import Source
from clouddrive.common.ui.utils import KodiUtils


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


class SourceSubtitlesTest(unittest.TestCase):
    class Provider(object):
        def __init__(self, subtitles):
            self.subtitles = subtitles
            self.calls = []

        def configure(self, account_manager, driveid):
            pass

        def get_subtitles(self, parent, name, item_driveid=None):
            self.calls.append((parent, name, item_driveid))
            return self.subtitles

    class MemoryCache(dict):
        set = dict.__setitem__

    def source(self, provider):
        s = Source.__new__(Source)
        s._account_manager = None
        s._items_cache = self.MemoryCache()
        s._get_provider = lambda: provider
        s.get_item = lambda driveid, path: {'id': 'v', 'name': 'Movie.mkv', 'parent': 'folder'}
        s.is_path_possible = lambda driveid, path: True
        return s

    def test_the_subtitles_are_cached_not_the_video(self):
        for subtitles in ([{'id': 's1', 'name': 'Movie.en.srt'}], []):
            provider = self.Provider(subtitles)
            s = self.source(provider)
            self.assertEqual(s.get_subtitles('me', '/Movie.mkv'), subtitles)
            self.assertEqual(s.get_subtitles('me', '/Movie.mkv'), subtitles)
            self.assertEqual(provider.calls, [('folder', 'Movie.mkv', 'me')])


class PlayerSubtitlesTest(unittest.TestCase):
    def requested_url(self, playing_file):
        requested = []

        class FakeRequest(object):
            def __init__(self, url, data):
                requested.append(url)

            def request_json(self):
                return {'driveid': 'me', 'subtitles': []}

        player = KodiPlayer.__new__(KodiPlayer)
        player.getPlayingFile = lambda: playing_file
        with mock.patch('clouddrive.common.remote.request.Request', FakeRequest):
            player.get_subtitles()
        return requested[0]

    def test_only_the_files_of_the_source_are_logged(self):
        # The files of other add-ons can carry their own tokens.
        import re
        player = KodiPlayer.__new__(KodiPlayer)
        player.set_source_url_matcher(re.compile('http.*:8587/source/Google%20Drive/.*'))
        player.isPlaying = lambda: True
        for playing_file, logged in (('https://other/video?api_key=s3cret', False), ('http://localhost:8587/source/Google%20Drive/me/a.mkv', True)):
            player.getPlayingFile = lambda: playing_file
            with mock.patch('clouddrive.common.service.player.Logger') as logger, \
                    mock.patch.object(KodiUtils, 'get_addon_setting', staticmethod(lambda *args: 'false')):
                player.onPlayBackStarted()
            self.assertEqual(logger.debug.called, logged)

    def test_unencoded_names_are_encoded(self):
        # Kodi gives the URL as it was saved in the source: "\u00c1d\u00e1m" failed as not ASCII.
        self.assertEqual(self.requested_url('http://localhost:8587/source/Google%20Drive/\u00c1d\u00e1m/A%20Movie%20%E2%80%A2.mkv'),
                         'http://localhost:8587/source/Google%20Drive/%C3%81d%C3%A1m/A%20Movie%20%E2%80%A2.mkv?subtitles')

    def test_encoded_names_stay_the_same(self):
        url = 'http://localhost:8587/source/Google%20Drive/me/100%25%20%5Bx%5D%20%28a%2Fb%29%20%23%3F.mkv'
        self.assertEqual(self.requested_url(url), url + '?subtitles')

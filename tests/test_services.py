import threading
import unittest
from unittest import mock

import kodistubs  # noqa: F401
import xbmc
from clouddrive.common.service.base import BaseHandler, BaseServerService
from clouddrive.common.service.utils import ServiceUtil
from clouddrive.common.ui.utils import KodiUtils


class Addon(object):
    """The running add-on. While Kodi updates or disables it, Kodi doesn't know its id."""
    known = True

    def info(self, info_id, addonid=None):
        if not self.known:
            raise RuntimeError("Unknown addon id 'plugin.test'.")
        return 'plugin.test'


class ServicesTest(unittest.TestCase):
    def setUp(self):
        self.addon = Addon()
        for name, value in (('get_addon_info', self.addon.info), ('set_service_port', lambda *args: None)):
            patcher = mock.patch.object(KodiUtils, name, staticmethod(value))
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(xbmc, 'log')
        self.log = patcher.start()
        self.addCleanup(patcher.stop)

    def run_until_update(self, services):
        def wait(seconds):
            for service in services:
                service.started.wait(5)
            self.addon.known = False
            return True
        monitor = mock.Mock(abortRequested=lambda: False, waitForAbort=wait)
        with mock.patch.object(KodiUtils, 'get_system_monitor', staticmethod(lambda: monitor)):
            ServiceUtil.run(services)

    def test_an_update_stops_every_server(self):
        class Service(BaseServerService):
            _handler = BaseHandler

            def __init__(self, name):
                super().__init__()
                self.name = name
                self.started = threading.Event()

            def start(self):
                self.thread = threading.current_thread()
                super().start()

        services = [Service('download'), Service('source')]
        # A server is up when it says so in the log.
        self.log.side_effect = lambda msg, level: [s.started.set() for s in services if "'%s' started" % s.name in msg]
        self.run_until_update(services)
        for service in services:
            service.thread.join(3)
            self.assertFalse(service.thread.is_alive(), service.name)
            self.assertEqual(service._server.socket.fileno(), -1, service.name)
        self.assertIn('[plugin.test]', self.log.call_args[0][0])

    def test_a_service_that_fails_to_stop_does_not_keep_the_others_running(self):
        started = threading.Event()
        started.set()
        failing = mock.Mock(started=started, stop=mock.Mock(side_effect=RuntimeError('failed')))
        other = mock.Mock(started=started)
        failing.name, other.name = 'failing', 'other'
        self.run_until_update([failing, other])
        other.stop.assert_called_once_with()
        self.assertTrue(any('failed' in call[0][0] for call in self.log.call_args_list))

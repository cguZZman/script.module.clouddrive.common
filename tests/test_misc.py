import re
import unittest
from unittest import mock
from urllib.parse import quote

import kodistubs
from clouddrive.common.redaction import hide_login, redact
from clouddrive.common.remote.request import Request
from clouddrive.common.ui.addon import CloudDriveAddon
from clouddrive.common.utils import Utils


class RedactionTest(unittest.TestCase):
    def test_tokens_are_removed(self):
        text = redact('url?access_token=abc&x=1 {"refresh_token": "def"} Authorization: Bearer ghi tempauth=jkl')
        for secret in ('abc', 'def', 'ghi', 'jkl'):
            self.assertNotIn(secret, text)
        self.assertIn('x=1', text)

    def test_revocation_requests_are_removed(self):
        text = redact('token=1%2F%2Fsecret-refresh&page_token=next')
        self.assertNotIn('secret-refresh', text)
        self.assertIn('page_token=next', text)


    def test_logins_in_network_paths_are_removed(self):
        for text, expected in (
                ('creating folder: smb://user:s3cret@nas/Videos/', 'creating folder: smb://*removed*@nas/Videos/'),
                ("{'destination_folder': 'sftp://user:p%40ss@nas:22/v/', 'name': 'a@b'}", "{'destination_folder': 'sftp://*removed*@nas:22/v/', 'name': 'a@b'}"),
                ('dav://user:s3@cret@nas/v/', 'dav://*removed*@nas/v/'),
                ('multipath://smb%3a%2f%2fuser%3as3cret%40nas%2fa%2f/smb%3A%2F%2Fuser%3As3cret%40nas%2Fb%2F/',
                 'multipath://smb%3a%2f%2f*removed*%40nas%2fa%2f/smb%3A%2F%2F*removed*%40nas%2Fb%2F/'),
                ('videodb://?path=multipath%3a%2f%2fsmb%253a%252f%252fuser%253as3cret%2540nas%252fa%252f',
                 'videodb://?path=multipath%3a%2f%2fsmb%253a%252f%252f*removed*%2540nas%252fa%252f')):
            self.assertEqual(redact(text), expected)

    def test_encoded_logins_with_special_characters_are_removed(self):
        def encode(text, times):
            for _ in range(times):
                text = quote(text, safe='')
            return text

        for password in ('SEC/RET', 'SEC@RET', 'S@EC/RET', 'S/EC@RET', 'S:E/C@R/ET', '/SECRET', 'SECRET@', 'SE%C/RET', 'SE&C RET/'):
            path = 'smb://USER:%s@nas/Videos/' % quote(password, safe='')
            for times in range(4):
                for text in (encode(path, times), re.sub('%[0-9A-F]{2}', lambda m: m.group().lower(), encode(path, times))):
                    text = 'multipath://' + text + '/' + encode('nfs://nas2/me@home/', max(times, 1)) + '/'
                    login = text.index('USER')
                    expected = text[:login] + '*removed*' + text[text.index('nas') - len(encode('@', times)):]
                    self.assertEqual(redact(text).lower(), expected.lower())
                    self.assertNotIn('USER', hide_login(text))

    def test_other_addresses_stay(self):
        for text in ('smb://nas/Videos/me@home/', 'https://www.googleapis.com/drive/v3/files?q=a%40b', 'smb%3a%2f%2fnas%2fme%40home%2f'):
            self.assertEqual(redact(text), text)

    def test_paths_on_screen_have_no_login(self):
        self.assertEqual(hide_login('smb://user:s3cret@nas/Videos/'), 'smb://nas/Videos/')
        self.assertEqual(hide_login('C:\\Videos\\me@home\\'), 'C:\\Videos\\me@home\\')


class RequestTimeoutTest(unittest.TestCase):
    def test_timeout_only_when_set(self):
        for timeout, expected in ((None, {}), (5, {'timeout': 5})):
            with mock.patch('urllib.request.urlopen', side_effect=OSError('offline')) as urlopen, self.assertRaises(Exception):
                Request('https://example.com/', None, tries=1, timeout=timeout).request()
            self.assertEqual(urlopen.call_args.kwargs, expected)


class SourceIdTest(unittest.TestCase):
    def test_ipv4_and_ipv6(self):
        self.assertEqual(Utils.get_source_id('203.0.113.10'), 326)
        self.assertEqual(Utils.get_source_id('2001:db8:1:2::1'), 0x2001 + 0xdb8 + 1 + 2)
        self.assertEqual(Utils.get_source_id('nonsense'), -1)


class Addon(CloudDriveAddon):
    # Built without the constructor, which needs Kodi: nothing to release.
    def __del__(self):
        pass


class RemoveAccountTest(unittest.TestCase):
    STRINGS = {32022: "Remove '%s'?", 32089: 'Remove from this Kodi only', 32090: 'Remove and revoke at %s', 32091: 'Not revoked at %s', 32092: "Remove account '%s'", 32093: "Revoke this Kodi's access at %s"}

    def remove(self, revoke_supported=True, select=0, yesno=True, revoke_error=None, ends_all=True):
        addon = object.__new__(Addon)
        addon._addon_name = 'Test'
        addon._account_manager = mock.MagicMock()
        addon._account_manager.get_by_driveid.return_value = {'id': 'account-1', 'name': 'User'}
        addon._get_display_name = lambda account, with_format=False: account['name']
        addon._common_addon = mock.MagicMock()
        addon._common_addon.getLocalizedString.side_effect = lambda n: self.STRINGS[n]
        addon._dialog = mock.MagicMock()
        addon._dialog.select.return_value = select
        addon._dialog.yesno.return_value = yesno
        addon._provider = mock.MagicMock(revoke_supported=revoke_supported, signin_company='Google', revoke_ends_all_sign_ins=ends_all)
        if revoke_error:
            addon._provider.revoke_access.side_effect = revoke_error
        with mock.patch('clouddrive.common.ui.addon.KodiUtils.executebuiltin'):
            addon._remove_account('drive-1')
        return addon

    def test_asks_whether_to_revoke(self):
        addon = self.remove(select=0)
        addon._dialog.select.assert_called_once_with("Remove account 'User'", ['Remove from this Kodi only', 'Remove and revoke at Google'])
        addon._provider.revoke_access.assert_not_called()
        addon._account_manager.remove_account.assert_called_once_with('account-1')

    def test_warns_about_other_devices_only_when_revoking_ends_them(self):
        addon = self.remove(select=-1, ends_all=False)
        addon._dialog.select.assert_called_once_with("Remove account 'User'", ['Remove from this Kodi only', "Revoke this Kodi's access at Google"])

    def test_revokes_when_chosen(self):
        addon = self.remove(select=1)
        addon._provider.configure.assert_called_once_with(addon._account_manager, 'drive-1')
        addon._provider.revoke_access.assert_called_once_with()
        addon._account_manager.remove_account.assert_called_once_with('account-1')

    def test_cancel_keeps_the_account(self):
        addon = self.remove(select=-1)
        addon._provider.revoke_access.assert_not_called()
        addon._account_manager.remove_account.assert_not_called()

    def test_removes_even_when_revoking_fails(self):
        addon = self.remove(select=1, revoke_error=Exception('offline'))
        addon._dialog.ok.assert_called_once_with('Test', 'Not revoked at Google')
        addon._account_manager.remove_account.assert_called_once_with('account-1')

    def test_providers_without_revoke_just_confirm(self):
        addon = self.remove(revoke_supported=False, yesno=True)
        addon._dialog.select.assert_not_called()
        addon._dialog.yesno.assert_called_once_with('Test', "Remove 'User'?")
        addon._account_manager.remove_account.assert_called_once_with('account-1')


class RoutingTest(unittest.TestCase):
    def route(self, params, cls=Addon):
        addon = object.__new__(cls)
        addon._addon_params = params
        addon._progress_dialog = mock.MagicMock()
        addon._progress_dialog_bg = mock.MagicMock()
        calls = []
        for name in ('play', 'list_accounts', '_handle_exception'):
            setattr(addon, name, (lambda n: lambda **kw: calls.append(n))(name))
        addon.route()
        return calls

    def test_known_actions_run(self):
        self.assertEqual(self.route({'action': 'play'}), ['play'])
        self.assertEqual(self.route({}), ['list_accounts'])

    def test_other_methods_cannot_be_called_from_urls(self):
        self.assertEqual(self.route({'action': 'route'}), [])
        self.assertEqual(self.route({'action': '_handle_exception'}), [])


if __name__ == '__main__':
    unittest.main()

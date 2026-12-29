import unittest
from collections import deque
from unittest import mock

import kodistubs  # noqa: F401
from clouddrive.common.remote.provider import Provider


class TreeProvider(Provider):
    """list_subtree from a fixed tree; counts calls."""

    def __init__(self, tree, supports_subtree=True):
        super(TreeProvider, self).__init__('test')
        self.tree, self.supports_subtree = tree, supports_subtree
        self.subtree_calls, self.folder_calls = [], []

    def list_subtree(self, item_driveid, item_id):
        if not self.supports_subtree:
            return None
        self.subtree_calls.append(item_id)
        result, pending = {}, [item_id]
        while pending:
            folder = pending.pop()
            result[folder] = [dict(i) for i in self.tree.get(folder, [])]
            pending.extend(i['id'] for i in self.tree.get(folder, []) if 'folder' in i)
        return result

    def get_folder_items(self, item_driveid=None, item_id=None, path=None, on_items_page_completed=None, include_download_info=False, on_before_add_item=None):
        self.folder_calls.append((item_id, include_download_info))
        items = [dict(i) for i in self.tree.get(item_id, [])]
        for i in items:
            if on_before_add_item:
                on_before_add_item(i)
        return items


TREE = {'root': [{'id': 'A', 'folder': {}}, {'id': 'r'}], 'A': [{'id': 'a'}, {'id': 'B', 'folder': {}}], 'B': [{'id': 'b'}]}


class ExportListingTest(unittest.TestCase):
    def test_one_tree_listing_serves_every_folder_once(self):
        p = TreeProvider(TREE)
        seen = []
        hook = lambda item: seen.append(item['id'])
        self.assertEqual([i['id'] for i in p.get_export_folder_items('d', 'root', hook)], ['A', 'r'])
        self.assertEqual([i['id'] for i in p.get_export_folder_items('d', 'A', hook)], ['a', 'B'])
        self.assertEqual([i['id'] for i in p.get_export_folder_items('d', 'B', hook)], ['b'])
        self.assertEqual(p.subtree_calls, ['root'])
        self.assertEqual(seen, ['A', 'r', 'a', 'B', 'b'], 'the export hook runs on cached items too')
        p.get_export_folder_items('d', 'A')
        self.assertEqual(p.subtree_calls, ['root', 'A'], 'items are handed out once')

    def test_entries_expire(self):
        p = TreeProvider(TREE)
        p.get_export_folder_items('d', 'root')
        listed, items = p._subtree_cache['A']
        p._subtree_cache['A'] = (listed - Provider._SUBTREE_TTL - 1, items)
        p.get_export_folder_items('d', 'A')
        self.assertEqual(p.subtree_calls, ['root', 'A'])

    def test_services_without_a_tree_listing_list_each_folder(self):
        p = TreeProvider(TREE, supports_subtree=False)
        seen = []
        self.assertEqual([i['id'] for i in p.get_export_folder_items('d', 'A', lambda item: seen.append(item['id']))], ['a', 'B'])
        self.assertEqual(p.folder_calls, [('A', True)])
        self.assertEqual(seen, ['a', 'B'])

    def test_instances_do_not_share_the_cache(self):
        p, q = TreeProvider(TREE), TreeProvider(TREE)
        p.get_export_folder_items('d', 'root')
        self.assertNotIn('_subtree_cache', q.__dict__)


class RemovedAccountTest(unittest.TestCase):
    """plugin.googledrive#349: an export whose account was removed raised "Unknown error: <drive id>" every minute."""

    def service(self):
        from unittest import mock
        from clouddrive.common.account import AccountManager
        from clouddrive.common.service.export import ExportService
        service = object.__new__(ExportService)
        service._skipped_exports = set()
        service._system_monitor = mock.MagicMock(abortRequested=lambda: False)
        service._common_addon = mock.MagicMock(getLocalizedString=lambda string_id: "Export '%s' skipped")
        service._account_manager = mock.MagicMock(get_by_driveid=lambda return_type, driveid: AccountManager.get_by_driveid(AccountManager.__new__(AccountManager), return_type, driveid, accounts={'a': {'drives': [{'id': 'kept'}]}}))
        service.provider = mock.MagicMock()
        service._export_progress_dialog_bg = mock.MagicMock()
        service.export_manager = mock.MagicMock()
        service.export_manager.get_exports.return_value = {
            'e1': {'id': 'e1', 'name': 'Movies', 'driveid': 'removed', 'watch': True},
            'e2': {'id': 'e2', 'name': 'Shows', 'driveid': 'kept', 'watch': True}}
        service.export_manager.get_retry_changes.return_value = []
        service.export_manager.get_items_info.return_value = None
        service.run_export = mock.MagicMock()
        return service

    def test_skipped_with_one_notification(self):
        from unittest import mock
        service = self.service()
        with mock.patch('clouddrive.common.service.export.KodiUtils.show_notification') as notify:
            service.process_watch()
            service.process_watch()
        notify.assert_called_once_with("Export 'Movies' skipped")
        service.provider.configure.assert_not_called()
        self.assertFalse(service.export_manager.save_export.called, 'the export is not marked as exporting')
        self.assertEqual([c[0][0]['id'] for c in service.run_export.call_args_list], ['e2', 'e2'], 'the other export still runs')

    def test_scheduled_runs_are_skipped_too(self):
        from unittest import mock
        from clouddrive.common.service.export import ExportService
        service = self.service()
        with mock.patch('clouddrive.common.service.export.KodiUtils.show_notification') as notify:
            ExportService.run_export(service, service.export_manager.get_exports()['e1'])
        notify.assert_called_once_with("Export 'Movies' skipped")
        service.export_manager.save_export.assert_not_called()


class InterruptedExportTest(unittest.TestCase):
    """Kodi closes, or updates the add-on, during an export: it stops soon, and what is left is exported at the next start."""

    TREE = {'e': ['A', 'B', 'm0'], 'A': ['m1', 'm2'], 'B': ['m3']}

    class Exports(object):
        """ExportManager's storage: values are copied through JSON, as in the database."""
        def __init__(self, export):
            self.db = {'export': export}

        def _get(self, key, default=None):
            import json
            return json.loads(json.dumps(self.db.get(key, default)))

        def _set(self, key, value):
            import json
            self.db[key] = json.loads(json.dumps(value))

        def get_exports(self):
            return {'e': self._get('export')}

        def save_export(self, export):
            self._set('export', export)

        def get_items_info(self, exportid):
            return self._get('items')

        def save_items_info(self, exportid, items):
            self._set('items', items)

        def get_pending_changes(self, exportid):
            return deque(self._get('pending', []))

        def save_pending_changes(self, exportid, changes):
            self._set('pending', list(changes))

        def get_retry_changes(self, exportid):
            return deque(self._get('retry', []))

        def save_retry_changes(self, exportid, changes):
            self._set('retry', list(changes))

    def item(self, item_id, parent):
        item = {'id': item_id, 'name': item_id, 'parent': parent}
        if item_id in self.TREE:
            item['folder'] = {}
        return item

    def service(self, exports):
        from clouddrive.common.service.export import ExportService
        service = object.__new__(ExportService)
        service.stop_now = False
        service._system_monitor = mock.MagicMock(abortRequested=lambda: service.stop_now)
        service._common_addon = mock.MagicMock()
        service._addon_name = 'Test'
        service._account_exists = lambda export: True
        service._account_manager = None
        service._export_progress_dialog_bg = mock.MagicMock()
        service.export_manager = exports
        service.created = []
        service.provider = mock.MagicMock()
        service.provider.get_item.side_effect = lambda driveid, item_id: self.item(item_id, 'x')
        service.provider.changes.side_effect = lambda: []

        def listing(driveid, item_id, on_before_add_item=None):
            items = [self.item(child, item_id) for child in self.TREE[item_id]]
            for item in items:
                on_before_add_item(item)
            return items
        service.provider.get_export_folder_items.side_effect = listing

        def create(change, items_info, export):
            known = change['id'] in items_info
            items_info[change['id']] = {'name': change['name'], 'full_local_path': change['id'], 'parent': change['parent'], 'type': 'x'}
            if 'folder' in change:
                return 'create_folder_ignored' if known else 'create_folder'
            service.created.append(change['id'])
            return 'create_file'
        service.process_change_create = create
        return service

    def run_with(self, action):
        with mock.patch('clouddrive.common.service.export.KodiUtils') as utils:
            utils.get_addon_setting.return_value = 'true'
            utils.file_exists.return_value = True
            action()
        return utils

    def export(self, **extra):
        return dict({'id': 'e', 'name': 'Movies', 'driveid': 'me', 'item_driveid': 'me', 'destination_folder': '/x', 'content_type': 'video',
                     'update_library': True}, **extra)

    def check(self, stop_at, watch=False):
        exports = self.Exports(self.export(watch=watch))
        first = self.service(exports)
        stop_at(first)
        utils = self.run_with(lambda: first.run_export(exports.get_exports()['e']))
        utils.update_library.assert_not_called()
        self.assertLess(len(first.created), 4)
        self.assertFalse(exports.get_exports()['e']['exporting'])
        second = self.service(exports)
        utils = self.run_with(second.process_watch)
        self.assertEqual(sorted(first.created + second.created), ['m0', 'm1', 'm2', 'm3'])
        utils.update_library.assert_called_once_with('video')
        self.assertEqual((exports.db['pending'], exports.db['retry']), ([], []))
        third = self.service(exports)
        self.run_with(third.process_watch)
        self.assertEqual(third.created, [], 'nothing left')

    def test_stopped_between_files(self):
        def stop_at(service):
            create = service.process_change_create

            def create_and_stop(change, items_info, export):
                result = create(change, items_info, export)
                service.stop_now = len(service.created) == 2
                return result
            service.process_change_create = create_and_stop
        self.check(stop_at)
        self.check(stop_at, watch=True)

    def test_stopped_while_listing_a_folder(self):
        # What the listing gives then can be incomplete, None or an error.
        def cancelled(service, item_id):
            self.assertTrue(service.provider.cancel_operation())
            return None

        def failed(service, item_id):
            raise TypeError("'NoneType' object is not iterable")

        for result in (cancelled, failed, lambda service, item_id: []):
            for folder in ('e', 'A', 'B'):
                for watch in (False, True):
                    def stop_at(service):
                        listing = service.provider.get_export_folder_items.side_effect

                        def stop(driveid, item_id, on_before_add_item=None):
                            if item_id != folder:
                                return listing(driveid, item_id, on_before_add_item)
                            service.stop_now = True
                            return result(service, item_id)
                        service.provider.get_export_folder_items.side_effect = stop
                    with self.subTest(result=result, folder=folder, watch=watch):
                        self.check(stop_at, watch)

    def test_changes_already_read_from_the_drive_are_kept_for_the_other_exports(self):
        # The drive's changes are read once: its other exports can't get them again.
        exports = self.Exports(self.export(watch=True))
        exports.save_items_info('e', {'root-folder': {}})
        service = self.service(exports)
        pending = {}
        exports.get_exports = lambda: {'e': self.export(watch=True), 'other': dict(self.export(watch=True), id='other')}
        save = exports.save_pending_changes
        exports.save_pending_changes = lambda exportid, changes: (pending.__setitem__(exportid, [c['id'] for c in changes]), save(exportid, changes))
        exports.get_pending_changes = lambda exportid: deque()

        def changes():
            service.stop_now = True
            return [{'id': 'm9', 'name': 'm9', 'parent': 'e'}]
        service.provider.changes.side_effect = changes
        self.run_with(service.process_watch)
        self.assertEqual(pending, {'e': ['m9'], 'other': ['m9']})
        self.assertEqual(service.provider.changes.call_count, 1)

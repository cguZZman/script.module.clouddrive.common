import unittest
from unittest import mock

import kodistubs  # noqa: F401
from clouddrive.common.ui.dialog import ExportMainDialog


class DestinationFolderTest(unittest.TestCase):
    FOLDER = 'smb://user:s3cret@nas/Videos/'

    def dialog(self):
        dialog = ExportMainDialog.__new__(ExportMainDialog)
        for name in ('content_type', 'driveid', 'item_driveid', 'item_id', 'name', 'schedules', 'run'):
            setattr(dialog, name, None)
        dialog.dest_folder_label = mock.Mock()
        dialog.dest_folder_button = mock.Mock(getId=lambda: 1006)
        for name in ('_dialog', '_common_addon', 'export_manager', 'cancel_button', 'save_button', 'save_export_button',
                     'watch_drive_sw', 'download_artwork_sw', 'schedule_sw', 'update_library_sw'):
            setattr(dialog, name, mock.Mock())
        return dialog

    def test_the_login_is_kept_but_not_shown(self):
        dialog = self.dialog()
        dialog._dialog.browse.return_value = self.FOLDER
        dialog.select_detination()
        dialog.dest_folder_label.setLabel.assert_called_once_with('smb://nas/Videos/')
        self.assertTrue(dialog.is_valid_export())
        dialog.save_export()
        self.assertEqual(dialog.export_manager.save_export.call_args[0][0]['destination_folder'], self.FOLDER)
        # Changing the folder starts from the current one.
        dialog.onClick(1006)
        self.assertEqual(dialog._dialog.browse.call_args[1]['defaultt'], self.FOLDER)

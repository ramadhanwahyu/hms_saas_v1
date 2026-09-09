from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase

from deploy.database_backup import backup, digest, restore_drill


class BackupSafetyTests(SimpleTestCase):
    def test_existing_backup_is_never_overwritten(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory) / 'hotel.dump'
            archive.write_bytes(b'existing')
            with self.assertRaises(ValueError):
                backup(archive)
            self.assertEqual(archive.read_bytes(), b'existing')

    def test_restore_rejects_operational_database_name(self):
        with self.assertRaises(ValueError):
            restore_drill('does-not-matter.dump', 'hms')

    def test_restore_rejects_source_even_if_it_has_drill_prefix(self):
        with patch('deploy.database_backup.pg_environment', return_value={'PGDATABASE': 'hms_restore_source'}):
            with self.assertRaises(ValueError):
                restore_drill('unused.dump', 'hms_restore_source')

    def test_failed_dump_removes_only_new_partial_archive(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory) / 'hotel.dump'
            with patch('deploy.database_backup.pg_environment', return_value={}), \
                    patch('deploy.database_backup.run_pg', side_effect=RuntimeError('failed')):
                with self.assertRaises(RuntimeError):
                    backup(archive)
            self.assertFalse(archive.exists())

    def test_tampered_backup_is_rejected_before_connecting(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory) / 'hotel.dump'
            archive.write_bytes(b'tampered')
            Path(str(archive) + '.sha256').write_text('wrong')
            with patch('deploy.database_backup.pg_environment', return_value={'PGDATABASE': 'hms'}), \
                    patch('deploy.database_backup.psycopg.connect') as connect:
                with self.assertRaises(ValueError):
                    restore_drill(archive, 'hms_restore_test')
                connect.assert_not_called()

    def test_nonempty_database_is_never_restored(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory) / 'hotel.dump'
            archive.write_bytes(b'archive')
            Path(str(archive) + '.sha256').write_text(digest(archive))
            env = {'PGDATABASE': 'hms', 'PGHOST': 'localhost', 'PGUSER': 'user',
                   'PGPASSWORD': 'test', 'PGSSLMODE': 'require'}
            with patch('deploy.database_backup.pg_environment', return_value=env), \
                    patch('deploy.database_backup.psycopg.connect') as connect, \
                    patch('deploy.database_backup.run_pg') as run:
                connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = (1,)
                with self.assertRaises(ValueError):
                    restore_drill(archive, 'hms_restore_test')
                run.assert_not_called()

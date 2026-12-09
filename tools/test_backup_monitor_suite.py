import importlib.util
from pathlib import Path
import tempfile
import unittest
import sqlite3
import zipfile

spec = importlib.util.spec_from_file_location('backup', Path(__file__).with_name('backup_monitor_suite.py'))
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


class EncryptionTests(unittest.TestCase):
    def test_round_trip_and_tampering_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            plain, encrypted, restored = root / 'plain', root / 'encrypted', root / 'restored'
            plain.write_bytes(b'fixture-not-a-real-secret' * 100)
            backup.encrypt(plain, encrypted)
            self.assertNotIn(b'fixture-not-a-real-secret', encrypted.read_bytes())
            backup.decrypt(encrypted, restored)
            self.assertEqual(plain.read_bytes(), restored.read_bytes())
            damaged = bytearray(encrypted.read_bytes())
            damaged[-17] ^= 1
            encrypted.write_bytes(damaged)
            with self.assertRaises(ValueError):
                backup.decrypt(encrypted, root / 'rejected')
            self.assertFalse((root / 'rejected').exists())

    def test_restore_refuses_nonempty_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'keep.txt').write_text('keep')
            with self.assertRaises(ValueError):
                backup.restore(root / 'not-used', root)
            self.assertEqual((root / 'keep.txt').read_text(), 'keep')

    def test_sqlite_snapshot_includes_uncheckpointed_wal_and_closes_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = sqlite3.connect(root / 'live.db')
            try:
                db.execute('PRAGMA journal_mode=WAL')
                db.execute('CREATE TABLE events (id INTEGER)')
                db.execute('INSERT INTO events VALUES (1)')
                db.commit()
                with zipfile.ZipFile(root / 'snapshot.zip', 'w') as archive:
                    backup.archive_file(archive, root / 'live.db', 'data.db', root)
                self.assertFalse((root / 'sqlite-snapshot.db').exists())
                with zipfile.ZipFile(root / 'snapshot.zip') as archive:
                    archive.extractall(root / 'restore')
                restored = sqlite3.connect(root / 'restore/data.db')
                try:
                    self.assertEqual(restored.execute('SELECT COUNT(*) FROM events').fetchone()[0], 1)
                finally:
                    restored.close()
            finally:
                db.close()

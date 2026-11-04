"""Versioned SQLite migration/backup boundary, shared schema with the desktop. No audio bytes."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import uuid

from .model_registry import InferenceError
from .model_storage import atomic_json, safe_path
from .ownership import FileLease, default_state_root, utc

VERSION = 4
SCHEMA = Path(__file__).resolve().parents[1] / 'persistence-schema.sql'


def default_database():
    return safe_path(Path(os.environ['AVS_DATABASE_PATH']) if os.environ.get('AVS_DATABASE_PATH') else default_state_root() / 'studio.db')


def validate(connection):
    if connection.execute('PRAGMA quick_check').fetchone()[0] != 'ok' or connection.execute('PRAGMA foreign_key_check').fetchone():
        raise InferenceError('DATABASE_CORRUPT', 'Database integrity failed. Preserve the original and recover a verified backup into a new location.')


def connect(path, readonly=False):
    path = safe_path(Path(path))
    connection = sqlite3.connect(path.as_uri() + ('?mode=ro' if readonly else '?mode=rw'), uri=True, timeout=5, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    connection.execute('PRAGMA trusted_schema=OFF')
    connection.execute('PRAGMA busy_timeout=5000')
    return connection


def migrate(path, fault=lambda _: None):
    path = safe_path(Path(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLease(path.with_name(path.name + '.migration.lock'), 10):
        existed = path.exists()
        if existed and path.stat().st_size < 100:
            raise InferenceError('DATABASE_CORRUPT', 'An existing database is empty/truncated. It was preserved; choose a verified backup or a new data location explicitly.')
        connection = sqlite3.connect(path, timeout=5, isolation_level=None)
        try:
            connection.execute('PRAGMA foreign_keys=ON')
            connection.execute('PRAGMA trusted_schema=OFF')
            current = connection.execute('PRAGMA user_version').fetchone()[0]
            if current > VERSION:
                raise InferenceError('DATABASE_NEWER', 'A newer database schema is present. Downgrade is refused; no data was replaced.')
            validate(connection)
            if not existed:
                # Establish an atomic v1 anchor so an interrupted v2 migration
                # can be retried without guessing whether an empty file was ours.
                connection.execute('BEGIN IMMEDIATE')
                connection.execute('CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
                connection.execute('PRAGMA user_version=1')
                connection.commit()
                current = 1
            if current < VERSION:
                connection.execute('BEGIN IMMEDIATE')
                # Separate read connection sees a consistent committed snapshot;
                # the immediate writer transaction prevents competing migrations.
                if existed:
                    backups = safe_path(path.with_name(path.name + '.backups'))
                    backups.mkdir(exist_ok=True)
                    if shutil.disk_usage(backups).free < path.stat().st_size * 2 + 16 * 1024**2:
                        raise InferenceError('DATABASE_STORAGE', 'Insufficient storage for a verified pre-migration backup. Original database retained.')
                    target = backups / (f'pre-v{current}-' + uuid.uuid4().hex + '.sqlite')
                    with closing(connect(path, True)) as source, closing(sqlite3.connect(target)) as destination:
                        source.backup(destination)
                        validate(destination)
                    with target.open('r+b') as stream:
                        os.fsync(stream.fileno())
                    atomic_json(target.with_suffix('.json'), {'schema_version': 1, 'product': 'AIVocalStudio.DatabaseBackup', 'source': str(path), 'version': current, 'sha256': hashlib.sha256(target.read_bytes()).hexdigest(), 'created_utc': utc()})
                fault('backup_complete')
                # executescript would implicitly commit: execute complete SQL
                # statements individually, including the immutable-identity trigger.
                migrations = ([SCHEMA] if current < 2 else []) + ([SCHEMA.with_name('persistence-migration-3.sql')] if current < 3 else []) + ([SCHEMA.with_name('persistence-migration-4.sql')] if current < 4 else [])
                for migration in migrations:
                    statement = ''
                    for line in migration.read_text(encoding='utf-8').splitlines(True):
                        statement += line
                        if sqlite3.complete_statement(statement):
                            connection.execute(statement);statement = ''
                fault('schema_created')
                connection.execute(f'PRAGMA user_version={VERSION}')
                validate(connection)
                fault('before_commit')
                connection.commit()
            connection.execute('PRAGMA journal_mode=WAL')
            connection.execute('PRAGMA synchronous=FULL')
        except BaseException:
            if connection.in_transaction:connection.rollback()
            raise
        finally:
            connection.close()
    return path


@contextmanager
def transaction(path):
    connection = connect(path)
    try:
        connection.execute('PRAGMA synchronous=FULL')
        connection.execute('BEGIN IMMEDIATE')
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def recover_copy(backup, destination, confirmed=False):
    """Explicit recovery to a NEW location; never swaps/deletes a corrupt original."""
    if confirmed is not True:raise InferenceError('CONFIRMATION_REQUIRED', 'Confirm recovery into a new database path.')
    backup, destination = safe_path(Path(backup)), safe_path(Path(destination))
    metadata = json.loads(backup.with_suffix('.json').read_text(encoding='utf-8'))
    if metadata.get('product') != 'AIVocalStudio.DatabaseBackup' or hashlib.sha256(backup.read_bytes()).hexdigest() != metadata.get('sha256'):
        raise InferenceError('DATABASE_BACKUP', 'Backup identity/hash failed; no database was replaced.')
    if destination.exists():raise InferenceError('DATABASE_COLLISION', 'Recovery destination exists; nothing was overwritten.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(backup, True)) as source:
        validate(source)
        if source.execute('PRAGMA user_version').fetchone()[0] > VERSION:raise InferenceError('DATABASE_NEWER', 'Backup uses a newer schema.')
        with closing(sqlite3.connect(destination)) as target:source.backup(target);validate(target)
    return {'recovered_to': str(destination), 'original_preserved': True}

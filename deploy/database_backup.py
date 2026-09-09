"""PostgreSQL custom-format backup and restore rehearsal to an EMPTY drill database.

Reads DJANGO_DB_* from the process environment, never a tracked configuration.
Restore deliberately cannot target the source database or clean existing schemas.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess

import psycopg


def pg_environment(database=None):
    env = os.environ.copy()
    for suffix, target in (('HOST', 'PGHOST'), ('PORT', 'PGPORT'), ('USER', 'PGUSER'),
                           ('PASSWORD', 'PGPASSWORD'), ('NAME', 'PGDATABASE'),
                           ('SSLMODE', 'PGSSLMODE')):
        value = os.environ.get('DJANGO_DB_' + suffix)
        if value:
            env[target] = value
    for required in ('PGHOST', 'PGUSER', 'PGPASSWORD', 'PGDATABASE'):
        if not env.get(required):
            raise ValueError(f'Konfigurasi {required} belum tersedia.')
    env.setdefault('PGSSLMODE', 'require')
    env['PGCONNECT_TIMEOUT'] = '5'
    if database:
        env['PGDATABASE'] = database
    return env


def digest(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def run_pg(arguments, env):
    result = subprocess.run(arguments, env=env, capture_output=True, timeout=3600)
    if result.returncode:
        # pg stderr can include server details or SQL containing guest data.
        raise RuntimeError(f'{arguments[0]} gagal (exit {result.returncode}); detail sensitif tidak dicetak.')


def backup(path):
    path = Path(path)
    if not path.parent.is_dir():
        raise ValueError('Direktori backup harus dibuat terlebih dahulu dengan akses terbatas.')
    if path.exists() or Path(str(path) + '.sha256').exists():
        raise ValueError('File backup sudah ada; gunakan nama baru.')
    env = pg_environment()
    # Exclusive creation prevents overwriting an existing archive; chmod limits POSIX access.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    try:
        run_pg(['pg_dump', '--format=custom', '--no-owner', '--no-acl',
                '--file', str(path)], env)
        run_pg(['pg_restore', '--list', str(path)], env)
        checksum = digest(path)
        with Path(str(path) + '.sha256').open('x', encoding='ascii') as handle:
            handle.write(checksum + '\n')
    except Exception:
        path.unlink(missing_ok=True)
        raise
    print('Backup dan checksum selesai. Uji restore tetap diperlukan.')


def restore_drill(path, database):
    if not re.fullmatch(r'hms_restore_[a-z0-9_]+', database):
        raise ValueError('Nama target harus hms_restore_<label>.')
    source_env = pg_environment()
    if database == source_env['PGDATABASE']:
        raise ValueError('Target restore tidak boleh sama dengan database sumber.')
    path = Path(path)
    if digest(path) != Path(str(path) + '.sha256').read_text(encoding='ascii').strip():
        raise ValueError('Checksum backup tidak cocok.')
    env = pg_environment(database)
    with psycopg.connect(host=env['PGHOST'], port=env.get('PGPORT', '5432'),
                        user=env['PGUSER'], password=env['PGPASSWORD'], dbname=database,
                        sslmode=env['PGSSLMODE'], connect_timeout=5) as conn:
        tables = conn.execute(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname NOT IN ('pg_catalog','information_schema') "
            "AND n.nspname NOT LIKE 'pg_toast%' AND c.relkind IN ('r','p','v','m','S','f')"
        ).fetchone()[0]
        if tables:
            raise ValueError('Target restore harus kosong dan terisolasi dari aplikasi.')
    run_pg(['pg_restore', '--exit-on-error', '--single-transaction', '--no-owner',
            '--no-acl', '--dbname', database, str(path)], env)
    print('Restore drill selesai. Jalankan migrate --check dan verifikasi data pada target drill.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('backup').add_argument('archive')
    restore = commands.add_parser('restore-drill')
    restore.add_argument('archive')
    restore.add_argument('--database', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'backup':
            backup(args.archive)
        else:
            restore_drill(args.archive, args.database)
    except (ValueError, RuntimeError, OSError, psycopg.Error, subprocess.TimeoutExpired):
        # Avoid leaking DSNs, SQL or server exception text through automated job logs.
        raise SystemExit('Operasi gagal. Periksa konfigurasi, akses, file/checksum, dan target database kosong.')


if __name__ == '__main__':
    main()

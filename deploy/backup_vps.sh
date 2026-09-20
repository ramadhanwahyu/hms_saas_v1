#!/bin/sh
set -eu

umask 077

project_dir="${HMS_PROJECT_DIR:-/opt/hms}"
backup_dir="${HMS_BACKUP_DIR:-/var/backups/hms}"

if [ "$project_dir" != '/opt/hms' ] || [ "$backup_dir" != '/var/backups/hms' ]; then
    echo 'Direktori deployment atau backup tidak sesuai kebijakan VPS.' >&2
    exit 1
fi
if [ ! -f "$project_dir/compose.yaml" ] || [ ! -f "$project_dir/compose.vps.yaml" ]; then
    echo 'Berkas Compose deployment tidak ditemukan.' >&2
    exit 1
fi

install -d -m 700 -o root -g root "$backup_dir"

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
archive="$backup_dir/hms-$timestamp-$$.dump"
checksum="$archive.sha256"
partial="$archive.partial"
checksum_partial="$checksum.partial"

cleanup() {
    rm -f -- "$partial" "$checksum_partial"
}
trap cleanup EXIT HUP INT TERM

cd "$project_dir"
docker compose -f compose.yaml -f compose.vps.yaml exec -T postgres sh -eu -c '
    export PGPASSWORD="$HMS_APP_DB_PASSWORD"
    exec pg_dump \
        --host=127.0.0.1 \
        --username="$HMS_APP_DB_USER" \
        --dbname="$HMS_APP_DB_NAME" \
        --format=custom \
        --no-owner \
        --no-acl
' > "$partial"

if [ ! -s "$partial" ]; then
    echo 'Backup kosong; arsip tidak disimpan.' >&2
    exit 1
fi

# Parsing the archive proves that pg_dump produced a readable custom-format dump.
docker compose -f compose.yaml -f compose.vps.yaml exec -T postgres \
    pg_restore --list < "$partial" > /dev/null

digest="$(sha256sum "$partial" | awk '{print $1}')"
printf '%s  %s\n' "$digest" "$(basename "$archive")" > "$checksum_partial"
mv "$partial" "$archive"
mv "$checksum_partial" "$checksum"
chmod 600 "$archive" "$checksum"

# Local retention is deliberately bounded. Off-host encrypted retention is separate.
find "$backup_dir" -maxdepth 1 -type f \
    \( -name 'hms-*.dump' -o -name 'hms-*.dump.sha256' \) \
    -mtime +14 -delete

trap - EXIT HUP INT TERM
echo "Backup selesai: $archive"

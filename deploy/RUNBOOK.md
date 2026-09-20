# Runbook rilis HMS tanpa OTA

## Batas verifikasi

Paket ini menargetkan Linux, Docker Compose, PostgreSQL, dan TLS di Nginx. Compose
utama memakai PostgreSQL eksternal; override VPS kecil di bawah menjalankannya lokal.
Tidak ada worker OTA di Compose. Flag integrasi dipaksa `false` untuk rilis pertama.
CI menjalankan test pada PostgreSQL 16, termasuk empat race test booking/pembayaran,
restore drill, build image, dan pembuatan PDF. Hasil lokal SQLite tidak menggantikan
hasil CI maupun pemeriksaan staging.

## Staging lokal fase 6A

Sebelum menyiapkan VPS, jalankan paket verifikasi lokal dari PowerShell:

```powershell
.\deploy\phase6a.ps1 -Action Verify
```

Override `compose.phase6a.yaml` menambahkan PostgreSQL 16 yang hanya dapat diakses
oleh jaringan internal Compose dan memublikasikan Gunicorn hanya ke
`127.0.0.1:18000`. Skrip memakai role runtime tanpa hak membuat database dan role test
terpisah yang mempunyai `CREATEDB`. Database test sementara dibersihkan pada setiap
run agar proses aman dijalankan ulang.

Artefak berada di `.phase6a/`: state berisi secret lokal acak serta backup dan checksum
hasil restore drill. Direktori ini diabaikan Git dan tetap mengandung data sensitif
verifikasi. Jangan menyalin state tersebut sebagai secret produksi. Hentikan service
tanpa menghapus volume atau bukti dengan:

```powershell
.\deploy\phase6a.ps1 -Action Down
```

Fase 6A memakai host SMTP palsu dan tidak mengaktifkan proxy TLS. Pemeriksaan SMTP
provider, sertifikat/domain, backup di luar host, penerima alert, dan smoke test dari
jaringan publik dilakukan di fase 6B pada staging/VPS.

## PostgreSQL lokal pada VPS kecil

Untuk rilis awal bertrafik rendah, `compose.vps.yaml` menjalankan PostgreSQL 16 pada
jaringan internal Compose tanpa memublikasikan port 5432. Override ini menetapkan
Gunicorn satu worker dan tuning PostgreSQL konservatif untuk VPS 1 vCPU/2 GB.
Jalankan semua perintah rilis dengan kedua file berikut:

```sh
docker compose -f compose.yaml -f compose.vps.yaml <command>
```

Isi `HMS_POSTGRES_ADMIN_PASSWORD` dengan secret yang berbeda dari
`DJANGO_DB_PASSWORD`. Administrator cluster hanya melakukan bootstrap; Django memakai
role aplikasi non-superuser. Script `deploy/postgres-init.sh` hanya berjalan ketika
volume database masih kosong. Perubahan credential setelah volume terbentuk harus
dilakukan sebagai rotasi database terkoordinasi, bukan hanya dengan mengedit `.env`.

Volume lokal bukan backup. Salin backup terenkripsi ke penyimpanan di luar VPS dan
uji pemulihannya. Jika trafik atau jumlah tenant bertambah, pindahkan PostgreSQL ke
layanan terpisah sebelum resource VPS menjadi jenuh.

## Persiapan operator

1. Sediakan PostgreSQL dengan user aplikasi terbatas ke database HMS (bukan superuser),
   TLS, kapasitas disk dan backup yang dipantau. User CI saja memerlukan CREATEDB.
2. Isi environment berdasarkan `.env.example`. Django tidak otomatis membaca `.env`;
   Compose memasukkannya ke proses. Untuk command di host, ekspor variabel melalui
   secret manager atau service environment. Jangan menaruh secret dalam argumen shell.
3. Tetapkan `HMS_DOMAIN`, `DJANGO_ALLOWED_HOSTS`, dan origin CSRF ke domain HTTPS nyata.
   SMTP dapat ditunda untuk rilis pertama dengan `DJANGO_EMAIL_ENABLED=false`. Saat
   diaktifkan, isi SMTP dan alamat pengirim yang diizinkan provider. Untuk SMTP SSL
   port 465, set `DJANGO_EMAIL_USE_SSL=true` dan `DJANGO_EMAIL_USE_TLS=false`.
4. Sediakan `fullchain.pem` dan `privkey.pem` di `HMS_TLS_DIRECTORY`; atur renewal sertifikat.
   Hanya port 80/443 proxy dipublikasikan. Jangan membuka port Gunicorn 8000 ke publik:
   Django mempercayai `X-Forwarded-Proto` yang ditimpa Nginx.
5. Pastikan CI lulus pada commit/image yang akan dirilis. Gunakan tag image berbeda
   untuk setiap rilis dan simpan tag sebelumnya untuk rollback.

## Rilis terkoordinasi

Lakukan terlebih dahulu di staging. Pada pembaruan produksi, hentikan trafik mutasi
selama backup dan migration; jangan menjalankan beberapa migration bersamaan.

```sh
docker compose config --quiet
docker compose build web
docker compose run --rm web python manage.py check --deploy --fail-level WARNING
# Ambil dan verifikasi backup sebelum langkah migration (lihat bagian backup).
docker compose run --rm web python manage.py migrate --noinput
docker compose run --rm web python manage.py collectstatic --noinput
docker compose run --rm web python manage.py migrate --check
docker compose run --rm web python manage.py check_smtp
docker compose up -d
docker compose exec proxy nginx -t
python deploy/smoke.py https://hms.example.com
```

Saat `DJANGO_EMAIL_ENABLED=false`, `check_smtp` melaporkan bahwa pemeriksaan dilewati.
Saat aktif, command hanya membuka koneksi TLS/autentikasi dan tidak mengirim email.
Pengiriman sungguhan ke alamat uji yang disetujui tetap perlu diuji operator.

Pada rilis awal, buat admin platform melalui `docker compose exec web python manage.py
createsuperuser`. Uji hotel A dan B di staging: login manager/frontdesk, booking,
DP/pelunasan, refund, pembatalan, checkout, invoice PDF, arsip kamar, dan akses tenant.
Gunakan data sintetis. Cek seluruh static dan form melalui browser desktop/mobile.

## Monitoring dan penanganan insiden

- `/health/live/`: proses hidup tanpa akses session/database. Gunakan untuk liveness.
- `/health/ready/`: database terhubung dan tidak ada migration tertinggal. Gunakan untuk
  readiness; 503 berarti jangan arahkan trafik baru ke instance tersebut.
- Monitor kedua endpoint melalui HTTPS setiap 30 detik; alert setelah 3 kegagalan
  berturut-turut. Readiness DB failure tidak perlu memicu restart tanpa batas.
- Kumpulkan stdout JSON aplikasi dan error Gunicorn melalui log collector platform.
  Filter `event=request_completed`; alert pada peningkatan status >=500 dan latency.
  `X-Request-ID` menghubungkan respons pengguna dengan record request. Exception
  mencatat tipe dan lokasi frame, tanpa pesan exception, source line atau local variable.
- Atur alert disk/database, sertifikat hampir kedaluwarsa, backup terakhir lebih dari
  26 jam, kegagalan job backup, dan kegagalan restore drill. Tentukan penerima alert
  serta lakukan satu latihan alert sebelum go-live.
- Compose merotasi log lokal maksimal 5 x 10 MB per service. Kirim ke collector dengan
  retensi dan akses terbatas; rotasi lokal bukan pengganti penyimpanan monitoring.

## Backup dan restore drill

Jalankan pada host/job terpisah dengan Python, psycopg dan `pg_dump`/`pg_restore` yang
kompatibel dengan versi server (gunakan major yang sama). Script membaca `DJANGO_DB_*`.
Gunakan direktori terbatas; dump berisi data tamu dan keuangan. Upload ke penyimpanan
terenkripsi di luar host, batasi akses, dan simpan checksum bersama dump. Retensi
awal yang disarankan: 7 harian dan 4 mingguan; sesuaikan dengan kebijakan hotel.

```sh
install -d -m 700 /var/backups/hms
python deploy/database_backup.py backup /var/backups/hms/release-1.dump
```

Jadwalkan backup harian dengan scheduler platform, nama timestamp unik, serta alert
exit nonzero. Backup logis harian berpotensi kehilangan perubahan sejak dump terakhir;
jika kebutuhan pemulihan lebih ketat, aktifkan backup kontinu/PITR dari layanan PostgreSQL.

Untuk PostgreSQL lokal melalui `compose.vps.yaml`, gunakan `deploy/backup_vps.sh`.
Skrip menjalankan `pg_dump` dari container PostgreSQL tanpa mengekspos password pada
argumen proses, memvalidasi daftar arsip, membuat checksum SHA-256, membatasi izin file,
dan menyimpan backup lokal selama 14 hari. Unit `deploy/systemd/hms-backup.*` menjalankan
backup setiap hari sekitar pukul 02:15 WIB dengan jeda acak sampai 30 menit.

```sh
install -d -m 700 /var/backups/hms
install -m 644 deploy/systemd/hms-backup.service /etc/systemd/system/
install -m 644 deploy/systemd/hms-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now hms-backup.timer
systemctl start hms-backup.service
```

Periksa hasil dengan `systemctl status hms-backup.service`, `journalctl -u
hms-backup.service`, dan `sha256sum --check` dari direktori backup. Backup lokal tetap
harus disalin secara terenkripsi ke penyimpanan di luar VPS.

Untuk drill, buat database **kosong** `hms_restore_<label>` pada server yang sama,
dengan owner yang bisa menjalankan restore. Jangan hubungkan worker/aplikasi publik
ke database drill. Script tidak membuat database, tidak memakai `--clean`, dan menolak
target sumber, target dengan nama operasional, atau target yang sudah berisi tabel.

```sh
python deploy/database_backup.py restore-drill /var/backups/hms/release-1.dump --database hms_restore_release1
# Arahkan environment DJANGO_DB_NAME ke hms_restore_release1 hanya untuk proses verifikasi.
python manage.py migrate --check
python manage.py check
```

Bandingkan jumlah hotel/booking/payment dan total pembayaran bersih per hotel terhadap
snapshot sumber pada waktu dump. Uji login serta invoice pada aplikasi staging terisolasi.
Catat waktu backup, waktu restore, versi PostgreSQL/image, checksum, hasil rekonsiliasi,
dan durasi pemulihan. Drill harus berhasil sebelum go-live dan diulang berkala.
Checksum dan `pg_restore --list` saja tidak membuktikan backup dapat dipulihkan.

## Rollback

Hentikan trafik mutasi. Bila skema masih kompatibel, jalankan image tag sebelumnya,
kembalikan static milik rilis itu dengan `collectstatic`, lalu smoke test.
Jangan membalik data migration secara buta. Bila skema/data tidak kompatibel, pulihkan
backup ke database baru, verifikasi, lalu alihkan konfigurasi aplikasi secara terkoordinasi.
Keputusan mengorbankan transaksi setelah backup harus disetujui penanggung jawab operasional.
Simpan database lama untuk investigasi dengan akses terbatas.

## Acuan

- [Django deployment checklist](https://docs.djangoproject.com/en/dev/howto/deployment/checklist/)
- [PostgreSQL pg_restore](https://www.postgresql.org/docs/16/app-pgrestore.html)
- [WeasyPrint system dependencies](https://doc.courtbouillon.org/weasyprint/latest/first_steps.html)

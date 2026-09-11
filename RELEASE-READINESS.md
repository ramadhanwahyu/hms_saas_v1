# Baseline kesiapan rilis

Dokumen ini mencatat batas akses dan gerbang verifikasi yang harus dipertahankan selama pekerjaan menuju produksi.

## Konteks akun

- Administrator platform adalah superuser tanpa `Employee`. Akun ini hanya mengelola lifecycle hotel, langganan, dan manager utama melalui halaman platform.
- Manager adalah pengguna dengan `Employee.role == MANAGER` pada tepat satu hotel.
- Frontdesk adalah pengguna dengan `Employee.role == FRONTDESK` pada tepat satu hotel.
- Tenant operasional selalu berasal dari `request.user.employee.hotel`, tidak pernah dari input klien.
- Django admin tidak diekspos oleh URL aplikasi. Perubahan domain harus melalui view dan service yang menerapkan tenant, otorisasi, serta audit yang sesuai.

## Matriks kewenangan

| Kemampuan | Platform admin | Manager hotel | Frontdesk |
|---|---:|---:|---:|
| Lifecycle, langganan, dan manager utama hotel | Ya | Tidak | Tidak |
| Membuka data operasional hotel | Tidak | Hotel sendiri | Hotel sendiri |
| Membuat dan mengubah booking | Tidak | Hotel sendiri | Hotel sendiri |
| Check-in, check-out, pembatalan, pembayaran, refund | Tidak | Hotel sendiri | Hotel sendiri |
| Menyetujui checkout dengan tagihan tersisa | Tidak | Hotel sendiri | Tidak |
| Melihat dan mengekspor laporan | Tidak | Hotel sendiri | Tidak |
| Mengelola staf | Tidak | Hotel sendiri | Tidak |
| Mengelola kamar dan kategori | Tidak | Hotel sendiri | Tidak |
| Mengelola integrasi distribusi | Tidak | Dinonaktifkan pada rilis pertama | Tidak |

Endpoint mutasi menggunakan POST dan CSRF. Form tambah/edit boleh menggunakan GET untuk menampilkan form, tetapi penyimpanan hanya dilakukan pada POST.

## Gerbang fase 1–4

- Semua migration tersedia dan `makemigrations --check --dry-run` tidak mendeteksi perubahan.
- Seluruh test lulus dari checkout yang memuat semua file rilis.
- Test tenant menggunakan sekurangnya dua hotel untuk membuktikan objek hotel lain tidak dapat dibaca atau dimutasi.
- Frontdesk menerima HTTP 403 pada fungsi manager.
- Administrator platform tidak dapat memasuki endpoint operasional hotel.
- `/admin/` tidak tersedia sebagai jalur untuk melewati service domain.
- `manage.py check` dan pemeriksaan dependency lulus.
- Kamar berhistori memakai lifecycle arsip/pulih; kamar arsip tidak masuk inventori operasional atau laporan.
- Pembayaran dan refund menghitung ulang saldo bersih dalam transaksi; refund menyimpan aktor dan alasan.
- Checkout memerlukan saldo nol. Pengecualian hanya dapat disetujui manager hotel yang sama dan menghasilkan snapshot audit.
- Pemendekan masa inap yang menghasilkan kelebihan bayar membuat refund tepat dalam transaksi yang sama atau membatalkan seluruh perubahan.
- UI pembayaran rilis pertama tidak menawarkan metode OTA. App integrasi tetap opsional dan belum diaktifkan untuk operasional rilis pertama.
- Constraint database menjaga tanggal inap, nilai uang, kuantitas, transisi status, lifecycle kamar, dan keunikan kategori per hotel. Data lama diperiksa atau dinormalisasi secara eksplisit oleh migration baru sebelum constraint diterapkan.
- Relasi booking, item, tamu, kamar, dan kategori memiliki validasi hotel yang sama. Indeks operasional tersedia untuk pencarian booking, pembayaran, tamu, dan inventori kamar.
- Item kamar pada booking yang sudah memiliki pembayaran tidak dapat ditulis ulang, sehingga snapshot harga transaksi tetap utuh.
- Setiap edit, arsip, dan pemulihan kamar mencatat aktor, waktu, alasan, serta nilai sebelum dan sesudah. Kamar yang sudah mempunyai histori booking atau histori perubahan wajib diarsipkan.
- Konfigurasi produksi berasal dari environment, memakai PostgreSQL dan SMTP, serta mengaktifkan pengaturan cookie, HTTPS, HSTS, CSRF origin, static root, dan host yang sesuai.
- Integrasi distribusi default nonaktif. Navigasi, route UI, webhook, pembuatan outbox, worker, dan seluruh management command distribusi tidak dapat digunakan sampai flag diaktifkan secara eksplisit.
- `manage.py check --deploy` harus lulus menggunakan konfigurasi environment yang setara dengan target produksi.

Gerbang operasional yang masih harus dilakukan pada infrastruktur target meliputi uji migration dan concurrency pada PostgreSQL, konfigurasi reverse proxy/static files, observability aplikasi, backup/restore, pengujian SMTP, dan smoke test setelah deployment.

## Implementasi fase 5

- Probe liveness tanpa database dan readiness database/migration, respons generik tanpa data tenant.
- Logging JSON dengan request ID, route, status, durasi, dan lokasi exception tanpa payload/PII.
- Docker/Gunicorn/Nginx, TLS, static volume, serta rotasi log; tidak ada worker OTA.
- Skrip backup dengan checksum dan restore drill yang menolak target sumber atau database tidak kosong.
- CI PostgreSQL: seluruh test, race booking fisik/pool, pembayaran/refund paralel, migration,
  backup/restore sentinel, build image, serta runtime PDF.
- Command koneksi SMTP, skrip smoke test HTTPS, dan runbook monitoring/rollback.

Paket fase 5 tidak berarti deployment sudah terverifikasi. Docker, PostgreSQL nyata,
SMTP, penyimpanan backup, penerima alert, dan domain/TLS harus tersedia untuk menjalankan
gerbang staging. Simpan bukti CI dan drill sebelum memberi status siap produksi.

## Bukti fase 6A lokal — 11 September 2026

- Docker Compose berhasil membangun image aplikasi dari `python:3.13-slim-bookworm`
  dan menjalankan PostgreSQL 16 serta Gunicorn sebagai container sehat.
- Seluruh 214 test lulus pada PostgreSQL; empat test concurrency booking dan pembayaran
  yang dilewati SQLite ikut dijalankan dan lulus.
- Migration aplikasi, `migrate --check`, `makemigrations --check --dry-run`,
  `check --deploy --fail-level WARNING`, dan `pip check` lulus.
- `collectstatic` menghasilkan 133 file. Runtime WeasyPrint berhasil menghasilkan PDF.
- Backup format custom berukuran 135.716 byte dibuat dengan checksum SHA-256
  `ecfa753ad98c523f1d436bc8ab546899932cdd8d76830def91c8b32cae927325`, dipulihkan
  ke database terpisah, lalu migration dan data sentinel berhasil diverifikasi.
- Smoke test internal lulus untuk liveness, readiness, halaman login, HSTS, serta
  memastikan route integrasi OTA dan Django admin tidak tersedia.
- Gunicorn hanya dipublikasikan ke `127.0.0.1:18000`; PostgreSQL tidak membuka port host.
  Integrasi OTA tetap dinonaktifkan.

Fase 6A membuktikan paket aplikasi berjalan pada stack produksi secara lokal. Status
siap deploy ke publik masih menunggu fase 6B: PostgreSQL target/VPS, domain dan TLS,
SMTP nyata, backup terenkripsi di luar host, monitoring/alert, uji dua tenant dengan
data sintetis, dan smoke test HTTPS dari jaringan eksternal.

## Bukti lokal fase 5 — 9 September 2026

- `manage.py test`: 202 ditemukan, 198 lulus, 4 PostgreSQL concurrency dilewati pada SQLite.
- `manage.py check`, `check --deploy --fail-level WARNING`, `makemigrations --check --dry-run`,
  `pip check`, dan `git diff --check`: lulus.
- Test kegagalan database/probe, privasi log, koneksi SMTP (mock), dan guard backup/restore: lulus.
- Docker/Compose, workflow CI, dump/restore PostgreSQL nyata, pengiriman SMTP, serta smoke
  test HTTPS belum dijalankan pada mesin ini. Belum ada deployment produksi dilakukan.

# HMS SaaS

Hotel Management System SaaS berbasis Django dengan isolasi data per hotel. Antarmuka operasional menggunakan Bahasa Indonesia, zona waktu `Asia/Jakarta`, dan nominal Rupiah.

## Menjalankan lingkungan pengembangan

Persyaratan lokal: Python yang didukung oleh versi Django pada `requirements.txt` serta library sistem yang dibutuhkan WeasyPrint.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver
```

Superuser tanpa profil `Employee` masuk sebagai administrator platform. Akun hotel dan manager pertama dibuat melalui halaman Manajemen Hotel. Manager dapat menambahkan akun frontdesk dari menu Staf & Akun.

Integrasi distribusi dinonaktifkan pada rilis pertama. Kode provider tetap tersedia dan hanya dapat diaktifkan secara eksplisit dengan `DISTRIBUTION_INTEGRATIONS_ENABLED=true`. Setelah diaktifkan, proses distribusi menggunakan worker terpisah:

```powershell
.\.venv\Scripts\python.exe manage.py run_distribution_worker
```

## Verifikasi sebelum perubahan diserahkan

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py test
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
```

Mode pengembangan tetap memakai SQLite dan `runserver`. Produksi wajib mengaktifkan konfigurasi environment dan PostgreSQL di bawah ini.

## Konfigurasi produksi

Salin daftar variabel dari `.env.example` ke secret/configuration store milik platform deployment. Jangan mengisi secret produksi ke file repository. Produksi akan gagal mulai bila `DJANGO_SECRET_KEY`, host aplikasi, konfigurasi PostgreSQL, atau host SMTP belum lengkap.

Urutan rilis minimum:

```powershell
python manage.py check --deploy
python manage.py migrate --noinput
python manage.py collectstatic --noinput
gunicorn hms.wsgi:application
```

Static hasil `collectstatic` berada di `staticfiles/` dan harus disajikan oleh reverse proxy atau layanan static hosting. Jalankan hanya satu migrasi terkoordinasi sebelum instance aplikasi baru menerima trafik.

## Paket operasional fase 5

Ikuti [runbook deployment](deploy/RUNBOOK.md) untuk Docker/Gunicorn/Nginx, TLS,
backup/restore, monitoring, dan rollback. Probe tersedia di `/health/live/` dan
`/health/ready/`. Command `python manage.py check_smtp` memeriksa koneksi SMTP tanpa
mengirim email. `python deploy/smoke.py https://domain-anda` menjalankan smoke test baca-saja.

Workflow `.github/workflows/release.yml` menjalankan test PostgreSQL dan restore drill,
serta build container dan pemeriksaan PDF. Empat test concurrency sengaja dilewati
pada SQLite; jangan menganggap test SQLite sebagai bukti concurrency produksi.

## Verifikasi lokal fase 6A

Fase 6A menyediakan staging lokal berbasis Docker dengan PostgreSQL 16. Langkah ini
tidak memerlukan VPS, domain, atau sertifikat publik. Jalankan dari PowerShell ketika
Docker Desktop berstatus **Engine running**:

```powershell
.\deploy\phase6a.ps1 -Action Verify
```

Skrip membuat secret lokal acak di `.phase6a/state.json`, membangun image aplikasi,
menjalankan seluruh test pada PostgreSQL, memeriksa migration dan konfigurasi produksi,
menguji PDF, melakukan backup/restore drill, lalu mengikat Gunicorn ke port lokal
`127.0.0.1:18000`. Integrasi OTA tetap dinonaktifkan. Secret, database, dan
artefak backup fase ini tidak dilacak Git.

Untuk menghentikan container tanpa menghapus volume PostgreSQL dan bukti backup:

```powershell
.\deploy\phase6a.ps1 -Action Down
```

Compose fase 6A hanya untuk verifikasi lokal. Deployment produksi tetap memakai
PostgreSQL eksternal, domain HTTPS, SMTP nyata, backup di luar host, dan monitoring
sesuai [runbook deployment](deploy/RUNBOOK.md).

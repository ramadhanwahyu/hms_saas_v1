# HMS SaaS – Panduan Kontribusi Agen

## Konteks proyek

- Aplikasi ini adalah Hotel Management System SaaS berbasis Django.
- App domain: `core` (hotel dan staf), `rooms`, `bookings`, `dashboard`, dan `integrations`.
- UI memakai Bahasa Indonesia, zona waktu `Asia/Jakarta`, serta mata uang Rupiah.
- Konteks tenant operasional saat ini adalah `request.user.employee.hotel`.
- Superuser tanpa `Employee` hanya berada dalam mode administrasi platform, bukan konteks operasional hotel.

## Invariant multi-tenant

- Semua query data operasional wajib dibatasi ke hotel aktif, misalnya `Model.objects.filter(hotel=request.user.employee.hotel)`.
- Lookup objek berdasarkan URL/ID wajib membatasi hotel juga, misalnya `get_object_or_404(Booking, pk=pk, hotel=hotel)`.
- Jangan pernah menerima `hotel_id` dari form, query string, atau payload klien untuk menentukan tenant. Hotel harus diturunkan dari identitas pengguna atau konteks platform yang secara eksplisit tervalidasi.
- Relasi lintas model harus selalu berada pada hotel yang sama: booking–guest, booking–room, booking item–room category, dan data turunan lainnya.
- Setiap model baru yang dimiliki hotel harus memiliki relasi tenant yang jelas, indeks yang sesuai, dan validasi terhadap relasi lintas-tenant.
- Jangan mengubah `Employee.user` yang sekarang `OneToOneField` menjadi solusi multi-hotel tanpa desain migrasi ke model keanggotaan/membership dan mekanisme pemilihan hotel aktif.

## Otorisasi dan endpoint

- View operasional wajib memakai `@login_required` dan `@hotel_required`.
- Aksi khusus manager (staf, laporan, pengaturan sensitif, ekspor data, atau tindakan irreversibel) wajib memakai `@manager_required` atau permission domain yang setara.
- Endpoint yang mengubah state wajib POST-only dengan `@require_POST`; form HTML wajib menyertakan `{% csrf_token %}`.
- Platform admin tidak boleh otomatis mendapat akses ke data hotel operasional. Akses dukungan lintas tenant harus eksplisit, teraudit, dan dirancang sebagai fitur platform.

## Integritas booking dan inventori kamar

- Gunakan satu sumber bersama untuk operational date; jangan menduplikasi aturan cut-off hotel di beberapa view.
- Validasi `check_out_date > check_in_date`, status kamar, kapasitas, dan konflik tanggal di server; jangan mempercayai validasi JavaScript atau nilai harga dari klien.
- Pembuatan atau perubahan booking yang dapat menyebabkan konflik kamar wajib berada dalam `transaction.atomic()`, mengunci kamar yang terlibat, lalu memeriksa ulang overlap di dalam transaksi.
- Perubahan status booking harus mengikuti transisi eksplisit. Jangan mengubah status secara bebas hanya karena sebuah tombol atau payload dikirim.
- Status operasional kamar (`READY`, `DIRTY`, `MAINTENANCE`) dan status hunian booking adalah dua konsep terpisah; jangan menyamakan keduanya.

## Uang, audit, dan histori

- Seluruh nominal wajib memakai `Decimal`, tidak pernah `float`.
- Harga pada `BookingItem` dan add-on adalah snapshot transaksi. Jangan menghitung ulang histori memakai tarif kategori kamar saat ini.
- Pembayaran, refund, dan perubahan total harus tervalidasi terhadap saldo di dalam transaksi yang mengunci booking terkait.
- Booking, pembayaran, dan histori keuangan yang sudah tercatat tidak boleh dihapus secara fisik dalam alur normal. Gunakan pembatalan, refund, atau status void dengan jejak audit.
- Tambahkan pencatatan siapa, kapan, dan alasan perubahan untuk tindakan keuangan, pembatalan, dan perubahan status penting.

## Model dan migrasi

- Validasi bisnis penting harus hidup di model/service domain dan constraint database bila memungkinkan, bukan hanya di view.
- Tambahkan constraint dan indeks untuk aturan bisnis yang stabil, misalnya keunikan nama kategori per hotel dan pencarian/penyaringan booking per hotel.
- Jangan mengedit migration yang sudah tercatat. Buat migration baru, termasuk data migration bila constraint baru memerlukan normalisasi data lama.
- Jaga kompatibilitas PostgreSQL; SQLite adalah database pengembangan saat ini, bukan dasar untuk mengandalkan perilaku concurrency produksi.

## Keamanan dan privasi

- Jangan menaruh `SECRET_KEY`, password, API key, atau konfigurasi produksi di repository. Ambil dari environment/configuration yang tidak dilacak Git.
- Jangan mencetak nomor identitas tamu, data pembayaran, atau data pribadi lengkap ke log, pesan error, atau ekspor tanpa otorisasi.
- Semua ekspor dan invoice harus tetap dibatasi tenant dan hanya memuat data yang diperlukan.

## Implementasi web

- Pertahankan bahasa Indonesia, format Rupiah, dan zona waktu aplikasi secara konsisten.
- Untuk fitur baru, gunakan Django Form/ModelForm atau fungsi service dengan validasi eksplisit; jangan langsung menyimpan nilai mentah dari `request.POST`.
- Gunakan template dasar dan aset statis yang sudah ada. Pertahankan CSRF, aksesibilitas dasar, dan encoding UTF-8 yang benar.
- Bila menyentuh PDF/WeasyPrint, pertahankan lazy import dan penanganan error agar kegagalan runtime PDF tidak merusak halaman operasional lain.

## Arsitektur integrasi distribusi

- Core HMS tidak boleh mengandung percabangan berdasarkan provider. Pemilihan provider hanya dilakukan melalui adapter registry di app `integrations`.
- Adapter hanya menerjemahkan autentikasi, payload, transport, dan error provider. Adapter tidak boleh membuat atau mengubah `Booking`, `BookingItem`, `Room`, atau `Payment` secara langsung.
- ID property, room type, rate plan, reservation, item, revision, dan status remote harus berada pada model/contract integration, bukan menjadi identitas domain internal.
- Perubahan inventory lokal harus disimpan lebih dahulu bersama durable outbox intent dalam transaksi yang sama. Jangan memanggil API eksternal dari request operasional pengguna.
- Provider dapat berupa channel manager, OTA langsung, sistem distribusi lain, atau fake provider. Jenis provider hanya metadata; perilaku ditentukan oleh capability adapter.
- Integrasi bersifat opsional per hotel. Semua alur HMS wajib tetap bekerja ketika hotel tidak mempunyai `DistributionConnection` aktif.
- Jangan menyimpan credential provider mentah di JSON field, database umum, log, fixture, atau repository.

## Pengujian dan verifikasi

- Tambahkan atau perbarui test untuk setiap perubahan perilaku bisnis.
- Setiap fitur tenant harus diuji dengan minimal dua hotel untuk memastikan tidak ada data hotel lain yang dapat dibaca atau dimutasi.
- Perubahan booking/pembayaran harus menguji validasi tanggal, overlap, status, nominal, refund, dan otorisasi peran.
- Sebelum menyerahkan perubahan, jalankan:

  ```powershell
  .\.venv\Scripts\python.exe manage.py check
  .\.venv\Scripts\python.exe manage.py test
  ```

- Jika model berubah, periksa juga migration yang belum dibuat:

  ```powershell
  .\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
  ```

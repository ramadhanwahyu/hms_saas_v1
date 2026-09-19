# UX Contract — Sohib Hotel

## Scope and sources

Kontrak ini mencatat perilaku UI. Sumber aturan tenant, lifecycle akun, pembayaran, dan otorisasi adalah `AGENTS.md`; implementasi domain berada pada service masing-masing app.

## Canonical UI Map

| Capability | Canonical owner | Source of truth | Allowed variants | Verification |
|---|---|---|---|---|
| Select/Listbox | Native browser control | `UX-CONTRACT.md` | native | keyboard dan render test |
| Date | Native browser control | `UX-CONTRACT.md` | native date-only | locale dan service test |
| Form | Django template dan domain service | `UX-CONTRACT.md` | create dan edit | validation test |
| CRUD | Django view dan domain service | `UX-CONTRACT.md` | return to owner | full-flow test |

Notifikasi dimiliki Django messages. Otorisasi dimiliki decorator dan middleware. Lifecycle hotel, kamar, pembayaran, serta checkout dimiliki service domain masing-masing.

## Flow ledger

| Operation | Trigger | Success | Failure/recovery |
|---|---|---|---|
| Ganti password sementara | Login dengan flag wajib ganti | Tetap login, flag dihapus, lalu ke dashboard | Error field tetap di halaman; nilai password tidak ditampilkan kembali. |
| Akses hotel expired/suspended | Membuka endpoint operasional | — | Halaman 403 menjelaskan status dan arah pemulihan. |
| Keluar saat password sementara | Tombol keluar | Ke login | Tidak ada data password disimpan di UI. |
| Catat pembayaran | Form pada detail booking aktif | Transaksi tersimpan dan booking Pending menjadi Confirmed | Nilai melebihi saldo, pelunasan parsial, atau status tutup ditolak. |
| Pengembalian kelebihan pembayaran | Form pada detail booking hanya saat pembayaran bersih melebihi total akhir | Seluruh kelebihan tersimpan sebagai refund bersama aktor dan alasan; form kemudian hilang | Booking tanpa kelebihan, alasan kosong, atau nominal yang tidak sama persis dengan kelebihan ditolak tanpa mutasi. |
| Unduh invoice PDF | Tombol Unduh PDF pada detail booking | Dokumen A4 berbahasa Inggris memuat identitas hotel dan tamu, masa inap, rincian snapshot transaksi, serta ringkasan pembayaran dengan Paid sebagai nominal utama | Akses lintas-tenant ditolak; kegagalan runtime PDF kembali ke detail booking dengan pesan pemulihan. |
| Ubah masa inap | Form edit booking | Total dihitung dari snapshot harga; kelebihan bayar dikembalikan dalam transaksi yang sama | Perubahan dibatalkan utuh jika data refund tidak lengkap. |
| Checkout lunas | Tombol pada detail booking | Status menjadi Checked-Out | Saldo tidak nol mengarahkan pengguna menyelesaikan pembayaran atau refund. |
| Checkout belum lunas | Form persetujuan manager | Status berubah dan snapshot kekurangan tersimpan | Frontdesk atau alasan kosong ditolak; status tetap Checked-In. |
| Hapus kamar tanpa histori | Konfirmasi manager | Kamar dihapus | Tenant dan otorisasi divalidasi server. |
| Arsipkan kamar berhistori | Konfirmasi manager dengan alasan | Kamar keluar dari inventori aktif; histori tetap utuh | Booking aktif/mendatang harus dipindah atau dibatalkan lebih dahulu. |
| Pulihkan kamar | Tombol manager pada daftar arsip | Kamar kembali aktif sebagai Maintenance | Hanya kamar arsip pada hotel yang sama dapat dipulihkan. |
| Edit konfigurasi kamar | Form manager dengan alasan | Perubahan dan snapshot audit tersimpan | Alasan kosong, booking aktif yang terdampak, atau relasi tenant tidak valid ditolak tanpa mutasi. |
| Buka integrasi distribusi pada rilis pertama | Navigasi atau URL langsung | — | Navigasi disembunyikan dan seluruh route mengembalikan 404 selama feature flag nonaktif. |

## Kebijakan penghapusan lunak

Kamar yang pernah muncul pada booking atau sudah mempunyai audit perubahan tidak dihapus. Manager mengarsipkannya dengan alasan. Frontdesk tidak melihat kamar arsip, dan kalender, dashboard, form booking, ketersediaan, serta laporan hanya menghitung kamar aktif. Booking dan transaksi keuangan dipertahankan sebagai histori melalui pembatalan, refund, atau catatan pengecualian.

## Locale and accessibility

Menu Staf & Akun menampilkan batas aktif (akhir hari WIB) dan riwayat pembayaran
langganan baca-saja untuk manager hotel yang sama. Riwayat dipaginasi sepuluh baris,
mencakup pembayaran dibatalkan, tanpa tombol pencatatan/void milik platform.
Tanggal yang belum ditetapkan ditampilkan secara eksplisit. Kebijakan blokir akun
expired/suspended tetap mengikuti service akses hotel.

Kolom aksi booking tetap memuat Detail, Edit, dan Batalkan. Jika status tidak
mengizinkan pembatalan, Batalkan menjadi native disabled button tanpa URL mutasi.
Tarif pada atribut data HTML memakai format angka tanpa lokalisasi; tampilan input
memakai Rupiah Indonesia. Memilih opsi kamar kosong mengosongkan harga.

UI menggunakan Bahasa Indonesia dan `Asia/Jakarta`. Form memiliki label, status fokus, CSRF, urutan keyboard alami, dan pesan server yang menjelaskan perbaikan yang perlu dilakukan.
Kiriman form yang tidak valid tetap berada pada halaman form dengan status HTTP 200,
menandai field bermasalah, dan mempertahankan nilai aman yang sudah diisi. Password
tidak pernah ditampilkan kembali. Pilihan relasi tenant divalidasi dari queryset milik
hotel aktif sehingga ID hotel lain menjadi error field tanpa membuka halaman 404 atau
menulis data sebagian.

---
version: alpha
name: "Sohib Hotel"
description: "Dashboard operasional hotel berbahasa Indonesia dengan kepadatan kerja yang tenang dan tegas."
colors:
  navy: "#102a4c"
  blue: "#2474c6"
  blue-soft: "#e8f1fb"
  ink: "#172033"
  muted: "#68758a"
  canvas: "#f5f7fb"
  surface: "#ffffff"
  line: "#e4e9f1"
  success: "#11815a"
  danger: "#c64747"
typography:
  sans:
    fontFamily: "Inter, Segoe UI, Roboto, Helvetica, Arial, sans-serif"
  utility:
    fontFamily: "Inter, Segoe UI, Roboto, Helvetica, Arial, sans-serif"
rounded:
  DEFAULT: "0.5rem"
  card: "0.75rem"
  control: "0.4375rem"
spacing:
  shell-sidebar: "16.5rem"
  content-x: "2.625rem"
  content-y: "2.125rem"
components:
  card:
    border: "1px solid #e4e9f1"
    radius: "0.75rem"
  button:
    primary: "#2474c6"
  input:
    radius: "0.4375rem"
---

# Sohib Hotel Design System

## Overview

### Creative North Star

Sohib Hotel memakai rasa “buku operasional resepsionis yang rapi”: informasi penting mudah dipindai, permukaan terang, garis pembatas halus, dan warna biru sebagai penunjuk tindakan utama.

### Product context and register

- **Audience and primary job:** staf hotel Indonesia mengelola operasional harian dengan cepat dan aman.
- **Target market(s) and evidence:** Indonesia; copy, Rupiah, dan zona waktu Asia/Jakarta ditetapkan oleh aturan proyek.
- **Locale(s) and language policy:** Bahasa Indonesia untuk UI; angka transaksi menggunakan Rupiah dan status memakai istilah operasional hotel.
- **Usage scene:** desktop meja resepsionis dan ponsel untuk tugas singkat; informasi padat harus tetap mudah dipindai.
- **Register:** product.
- **Memorable signature:** label kecil huruf kapital biru memisahkan konteks operasional dari tindakan utama; halaman login memakai foto lobi milik proyek sebagai latar penuh dengan panel autentikasi terpusat.
- **Restraint:** halaman autentikasi dan keamanan mengutamakan instruksi singkat serta satu tindakan jelas.
- **Anti-references:** hindari dashboard gelap, dekorasi hotel generik, dan kartu berlebihan yang mengaburkan status kerja.
- **Token ownership/runtime mapping:** CSS runtime di `static/css/style.css` adalah sumber token; dokumen ini merekam token yang dipakai, bukan generator token.

## Colors

`navy` dipakai pada shell navigasi. `blue` adalah tindakan utama dan fokus. `success` dan `danger` hanya untuk status semantik. `canvas`, `surface`, dan `line` menjaga hierarki melalui lapisan dan border, bukan bayangan berat.

## Typography

Gunakan stack `sans` untuk seluruh UI. Judul memakai bobot tinggi dan letter-spacing rapat; label utilitas kecil memakai kapital dan spacing longgar. Hindari teks dekoratif dan gunakan Bahasa Indonesia yang langsung menyebut tindakan serta pemulihan. Invoice PDF A4 adalah pengecualian dokumen cetak: Georgia digunakan dengan hemat pada nama hotel, judul tagihan, dan penutup; data transaksi serta nominal tetap memakai sans-serif agar mudah dipindai dan stabil saat dicetak.

## Layout

Desktop menggunakan sidebar 264px dan ruang konten 42px. Pada layar kecil sidebar menjadi drawer dan konten memakai padding 18px. Login memakai panel tunggal maksimal 448px di tengah foto lobi `static/images/backgorund.png`. Panel putih hangat, blur lokal, dan overlay gelap menjaga keterbacaan; pada ponsel tetap ada margin latar dan document scrolling. Gaya autentikasi dimiliki `static/css/login.css` dengan token brand dari `style.css`. Form keamanan lain tetap satu kolom dengan lebar baca maksimal sekitar 520px agar perubahan password tidak terasa seperti halaman operasional padat.

## Elevation & Depth

Kartu memakai border `line` dan bayangan sangat halus. Login memakai kedalaman dari foto, panel translusen, dan bayangan lembut, tetapi alur keamanan setelah login—seperti penggantian password sementara—tetap tanpa ilustrasi dan memakai garis atas biru sebagai aksen.

## Shapes

Kartu menggunakan radius 12px, kontrol 7px, dan badge status berbentuk pill. Fokus keyboard harus tetap terlihat dengan ring biru transparan.

## Components

### Foundational visual states

Kontrol aktif memiliki hover dan focus yang terlihat. Error form menggunakan teks merah dan pesan yang terhubung ke field. Status kritis selalu memakai teks, bukan hanya warna.

### Buttons and actions

`btn-primary` hanya untuk komit utama. Aksi keluar tetap netral dan berada terpisah dari aksi simpan. Tombol password tetap berukuran stabil.

### Navigation and data display

Sidebar menunjukkan fitur operasional hanya ketika hotel memiliki akses. Tabel memakai markup semantik dan overflow horizontal pada layar sempit.

### Forms and overlays

Form menggunakan label nyata, feedback inline, dan `novalidate`. Password disamarkan secara default dan memiliki kontrol tampil/sembunyikan yang dapat diakses keyboard.

### Iconography

Sidebar memakai inline SVG outline dengan ukuran dan ketebalan garis yang seragam. Setiap ikon memperkuat makna menu (ringkasan, kalender booking, kamar, laporan, staf, integrasi, atau hotel), sementara label teks tetap wajib untuk menjaga pemindaian cepat dan aksesibilitas.

### Motion

Transisi hover singkat saja; animasi tidak boleh menghambat tindakan resepsionis atau alur keamanan.

### Content and data visualization

Gunakan kata kerja langsung: “Simpan password baru”, “Keluar”, dan “Nonaktifkan”. Tanggal akses harus menyebut WIB bila waktu batas berpengaruh.

### Dokumen cetak

Invoice PDF memakai ruang putih yang lapang, garis pembatas biru abu, dan satu aksen emas pendek sebagai penanda dokumen. Salinan invoice memakai Bahasa Inggris, sementara nominal tetap menggunakan Rupiah dan waktu tetap mencantumkan WIB. Warna hijau, amber, dan merah hanya menunjukkan status pembayaran. Ringkasan pembayaran membedakan Paid melalui hijau dan bobot tebal, lalu memakai garis pemisah sesudahnya sebelum konteks saldo. Header, identitas tamu, tabel tagihan, ringkasan nominal, dan footer harus tetap dapat dipindai saat dokumen menjadi beberapa halaman.

## Do's and Don'ts

- **Do:** gunakan token CSS yang ada dan label konteks kecil untuk memperjelas tugas.
- **Do:** pertahankan Bahasa Indonesia yang ringkas pada status, error, dan tindakan.
- **Don't:** gunakan warna saja untuk menyampaikan status atau validasi.
- **Don't:** menaruh tindakan berisiko di samping tindakan utama tanpa pemisahan visual.

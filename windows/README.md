# Kantin's Catalogue untuk Windows

Ekstrak seluruh ZIP ke folder lokal dengan jalur pendek, misalnya `C:\Apps\Kantins`. Buka `Kantins-Catalogue.exe`. File `update.cmd` menjalankan sinkronisasi metadata dari terminal dan melaporkan kegagalan melalui kode keluar. Paket membawa Python, Qt, dan SQLite.

Versi ini merupakan kandidat untuk **Windows 7 SP1 x64** serta Windows yang lebih baru. Pengujian lewat Wine tidak membuktikan kompatibilitas pada Windows asli. Gunakan akun Windows yang memiliki akses ke folder sumber dan tujuan. Hak administrator mungkin diperlukan untuk memasang pembaruan runtime Windows.

## Pemetaan port

| Bagian | Implementasi Windows | Batas dan pengujian |
| --- | --- | --- |
| Runtime dan UI | CPython 3.8.10 embedded, PySide2/Shiboken2 5.15.2.1, Qt 5.15.2, dan launcher Win32 x64. Distribusi berbentuk ZIP portabel. | Python 3.8 dan Windows 7 telah mencapai akhir dukungan. Siapkan Windows 7 SP1 dengan Universal CRT KB2999226 dan dukungan pemuatan DLL dari KB2533623 atau pembaruan yang menggantikannya. Periksa pemuatan DLL Visual C++ x64 pada VM bersih. Windows 7 32-bit memerlukan build dan uji tersendiri. |
| Deteksi media | Win32 mendata drive dan membaca label, format, serta nomor seri volume. Identitas terhubung membandingkan volume dan lokasi yang tersimpan. | CD/DVD data, USB, disk lokal, dan folder lokal menjadi target. Audio CD tanpa sistem berkas, UNC, serta drive jaringan berada di luar cakupan paket ini. Nomor seri volume dapat sama pada media hasil kloning. |
| Lokasi dan nama | Path file fisik memakai Unicode dan aturan Windows. Kunci relatif SQLite memakai UTF-8 dan pemisah `/`. Akses sumber memeriksa komponen path dan melewati reparse point termasuk junction dan symlink. | Nama Linux yang tidak sah di Windows tetap dapat tampil di indeks lama. Dukungan path di atas MAX_PATH belum divalidasi. Windows biasanya memperlakukan perbedaan kapitalisasi sebagai nama yang sama. |
| Penyimpanan | Database aktif berada di `%LOCALAPPDATA%\cd-catalogue\catalog.sqlite3`. Preferensi Qt disimpan per pengguna di registry Windows. | Gunakan fitur backup dan restore untuk berpindah komputer. Database aktif memakai SQLite WAL dan disimpan pada disk lokal. |
| Pindah platform atau huruf drive | Restore mempertahankan katalog, pencarian offline, dan catatan. Setelah restore dari Linux atau jika huruf drive berubah, klik kanan katalog, pilih **Hubungkan ulang dan pindai…**, lalu pilih folder atau drive sumber yang sesuai. | Pindai akan memuat ulang isi indeks dari sumber baru. Catatan terkait path lama dapat muncul lagi jika kunci relatifnya sama. Backup berisi indeks dan catatan. Simpan salinan file sumber secara terpisah. |
| Sinkronisasi | Pembandingan metadata menggantikan inotify. Sinkronisasi otomatis menghormati jeda percobaan ulang 60 detik setelah sinkronisasi yang memakai fallback ini. | Pohon besar membutuhkan pembacaan metadata yang lebih banyak. Perubahan isi dengan ukuran dan waktu modifikasi yang sama bisa luput. Port berikutnya dapat memakai `ReadDirectoryChangesW` dengan fallback saat antrean meluap atau media dicabut. |
| Buka dan kelola file | Qt meminta Windows membuka file dengan asosiasi default. Salin dan pindah memakai pembuatan eksklusif di tujuan. Hapus fisik bersifat permanen dan tetap memerlukan konfirmasi di UI. | CD/DVD read-only dapat diindeks dan disalin. Operasi asal membutuhkan izin tulis. File terkunci, nama bentrok, dan ruang tujuan kurang dapat menggagalkan operasi. FAT32 membatasi ukuran file tunggal hingga 4 GiB kurang satu byte. |
| Pengindeksan | Nama, ukuran, waktu modifikasi, folder, pencarian, kategori, info audio/video, thumbnail, dan backup memakai SQLite seperti AppImage. | Thumbnail dibuat oleh Qt. ZIP menyertakan `app/ffmpeg.exe` dan `app/ffprobe.exe` untuk membaca info audio/video. |

Klik kanan file dan pilih **Info media…** untuk melihat detail atau thumbnail meskipun medianya sudah dilepas. Untuk mengisi info media dan thumbnail pada file yang sudah ada di katalog lama, gunakan **Pindai ulang** saat media terhubung.

## Membangun paket

Jalankan `python3 windows/build.py` dari direktori proyek Linux. Skrip memakai MinGW-w64 x64 jika tersedia atau Ubuntu 24.04 melalui Podman untuk membuat launcher. Koneksi internet diperlukan agar dependensi dapat diunduh. Skrip mencocokkan SHA-256 setiap arsip dan menghasilkan ZIP di `windows/dist/`. Implementasi Windows berada di `windows/src/`.

PyInstaller mendokumentasikan Windows 8 atau lebih baru. Paket ini menyusun distribusi embedded resmi Python secara langsung agar tidak bergantung pada bootloader PyInstaller. Lisensi Python tersedia di `runtime/LICENSE.txt`. Teks lisensi Qt for Python dan Shiboken tersedia pada direktori `*.dist-info` di `runtime/`. Sebelum distribusi publik, verifikasi kewajiban lisensi Qt, PySide, dan runtime Microsoft serta ketersediaan source yang sesuai.

## Validasi sebelum menyatakan dukungan

1. Jalankan paket pada instalasi bersih Windows 7 SP1 x64 yang telah menerima Universal CRT, lalu ulangi pada Windows 10 dan 11 x64. Uji dari akun nonadministrator dan jalur ekstraksi dengan spasi serta karakter non-ASCII. Dokumentasikan versi Windows dan runtime yang dipakai.
2. Uji CD/DVD data dan USB fisik, termasuk drive kosong, cabut lalu pasang lagi, ganti media pada huruf yang sama, serta hubungkan ulang setelah huruf berubah. Uji NTFS, FAT32, exFAT, ISO 9660 dan UDF sesuai media yang tersedia.
3. Uji pencarian offline, sinkronisasi manual dan otomatis, pembatalan, nama Unicode, junction, file terkunci, konflik nama, dan scan pada folder panjang. Gunakan file uji untuk operasi pindah dan hapus.
4. Uji backup dan restore dari AppImage ke Windows dan sebaliknya. Uji membuka file sumber setelah pengaitan ulang serta pemeriksaan kategori dan catatan lama.

## Referensi

- [Python 3.9 di Windows dan batas Windows 7](https://docs.python.org/3.9/using/windows.html)
- [Python 3.8.10 dan distribusi embedded](https://www.python.org/downloads/release/python-3810/)
- [Platform Qt 5.15](https://doc.qt.io/archives/qt-5.15/windows.html) dan [wheel PySide2 5.15.2.1](https://pypi.org/project/PySide2/5.15.2.1/)
- [Source Qt 5.15.2](https://download.qt.io/archive/qt/5.15/5.15.2/single/) dan [source PySide2 serta Shiboken2 5.15.2.1](https://download.qt.io/official_releases/QtForPython/pyside2/PySide2-5.15.2.1-src/)
- [Persyaratan PyInstaller](https://pyinstaller.org/en/latest/requirements.html)
- [Siklus hidup Windows 7](https://learn.microsoft.com/en-us/lifecycle/products/windows-7), [Universal CRT KB2999226](https://www.microsoft.com/en-us/download/details.aspx?id=49093), [persyaratan pemuatan DLL KB2533623](https://learn.microsoft.com/en-us/windows/win32/api/libloaderapi/nf-libloaderapi-loadlibraryexw), dan [batas panjang path Windows](https://learn.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation)
- [GetVolumeInformationW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getvolumeinformationw) dan [ReadDirectoryChangesW](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-readdirectorychangesw)

Saat indexing, aplikasi menyimpan frame pertama video sebagai thumbnail hingga 320 × 240 piksel. Pilih **Pindai ulang** untuk melengkapi video lama, lalu buka **Info media…** untuk melihat thumbnail secara offline.

Untuk audio dengan gambar tertanam, aplikasi menyimpan thumbnail sampul dan mengutamakan sampul depan jika ditandai. Gunakan **Pindai ulang** untuk melengkapi katalog lama.

Paket menyertakan PDFium untuk membuat thumbnail halaman pertama PDF. Pilih **Pindai ulang** untuk PDF yang sudah terdaftar. Saat menjalankan dari kode sumber, pasang `pypdfium2==5.16.1`.

Untuk Word (DOC/DOCX), Excel (XLS/XLSX), dan PowerPoint (PPT/PPTX), aplikasi memakai thumbnail PNG/JPEG tersimpan pada dokumen modern jika tersedia. Jika perlu, aplikasi membuat pratinjau sederhana dari teks awal, sel lembar pertama, atau teks slide pertama. Format kompleks, gambar, grafik, dan dokumen terenkripsi dapat menghasilkan pratinjau terbatas atau kosong. Paket menyertakan Pillow, olefile, dan xlrd. Pilih **Pindai ulang** untuk mengisi thumbnail katalog lama.

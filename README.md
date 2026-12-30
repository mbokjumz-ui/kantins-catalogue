# Kantin's Catalogue

Indeks lokal untuk CD/DVD data, hard disk, dan folder di Fedora. Pemindai mencatat nama, struktur folder, ukuran, waktu modifikasi, info audio/video, serta thumbnail gambar dan ikon. Pencarian dan pratinjau tetap tersedia setelah media dilepas.

## Menjalankan AppImage 1.0

Gunakan `Kantins-Catalogue-1.0-x86_64.AppImage` pada Linux desktop x86_64. Paket membawa Python, PySide6/Qt, dan SQLite. Sistem tetap menyediakan pustaka grafis desktop. Pada instalasi minimal Ubuntu atau Debian, pasang `libgl1` dan `libegl1` jika belum tersedia.

Paket ini diuji pada Fedora 45, Ubuntu 24.04 LTS, dan Debian 13.

Siapkan `findmnt` dan `lsblk` dari `util-linux-core` pada Fedora atau `util-linux` pada Ubuntu dan Debian. Pembukaan berkas asli memakai `xdg-open` dari paket `xdg-utils`.

```bash
chmod +x Kantins-Catalogue-1.0-x86_64.AppImage
./Kantins-Catalogue-1.0-x86_64.AppImage
```

Jika FUSE tidak dapat memasang paket, jalankan `./Kantins-Catalogue-1.0-x86_64.AppImage --appimage-extract-and-run`. Untuk sinkronisasi dari terminal, tambahkan `--update` sebagai argumen aplikasi.

AppImage menggunakan katalog SQLite dan pengaturan pengguna yang sama seperti saat menjalankan `app.py`. Pasang media untuk memindai atau membuka berkas asli. Saat pindah komputer, gunakan fitur backup dan restore untuk membawa indeks katalog.

### Membuat AppImage

Jalankan `bash packaging/build-appimage.sh` pada Linux x86_64 dengan Podman, `curl`, dan akses jaringan. Skrip memakai Ubuntu 24.04 sebagai lingkungan build. Hasilnya ada di `dist/`.

## Menjalankan

```bash
sudo dnf install python3-pyside6 util-linux-core
python3 app.py
```

## Mengatur katalog

1. Klik **Kategori baru** untuk membuat kategori utama. Pilih kategori dan klik **Subkategori** untuk menambah cabang di bawahnya.
2. Pasang media melalui pengelola berkas Fedora. Klik **Tambah media**, pilih folder akar media atau partisi, beri nama, lalu pilih kategori tujuan.
3. Klik kategori untuk melihat subkategori dan katalog langsung di dalamnya. Klik dua kali katalog untuk membuka isinya. Tombol **Naik** kembali ke tingkat sebelumnya. Tekan **Ctrl+F** dan ketik sebagian nama atau jalur. Pencarian pada kategori induk mencakup semua subkategori. Filter jenis membatasi hasil ke folder atau berkas.
4. Klik dua kali folder untuk melihat isinya. Klik dua kali berkas untuk membuka berkas asli dengan aplikasi bawaan Fedora saat media terhubung. **Salin lokasi** menyalin jalur yang dicatat saat pemindaian.
5. Pilih media lalu klik **Pindahkan** untuk mengganti kategorinya. Setiap media memiliki satu kategori. Klik kanan kategori untuk mengganti nama atau menghapusnya. Saat kategori dihapus, subkategori dan media naik satu tingkat. Media tanpa induk masuk ke **Tanpa kategori**.
6. Klik kanan media lalu pilih **Hapus katalog media…** untuk menghapus indeks dan catatan media tersebut. Berkas asli tetap tersimpan. Untuk menghapus kategori saja, pilih **Hapus kategori…**.
7. Pasang kembali media di lokasi semula dan klik **Pindai ulang** untuk memperbarui indeks. Pembatalan atau kegagalan mempertahankan indeks sebelumnya.

Pemindaian melewati tautan simbolik dan titik kait lain di bawah folder sumber. Untuk katalog lama, pilih **Pindai ulang** saat media terhubung agar file yang sudah tercatat memperoleh info media dan thumbnail.

Database SQLite tersimpan di `$XDG_DATA_HOME/cd-catalogue/catalog.sqlite3`, biasanya di `~/.local/share/cd-catalogue/catalog.sqlite3`. Koleksi virtual yang sebelumnya ditetapkan pada tingkat media menjadi kategori utama saat database lama pertama kali dibuka.

### Info media dan thumbnail

AppImage menyertakan `ffprobe` dan `ffmpeg`. Saat menjalankan dari kode sumber, sediakan `ffprobe` dan `ffmpeg` di `PATH`. Aplikasi mencatat format, durasi, bitrate total, codec per trek, resolusi, frame rate, sample rate, dan kanal sesuai data yang tersedia di file. Klik kanan file lalu pilih **Info media…** untuk melihat rinciannya.

Thumbnail hingga 320 × 240 piksel tampil di daftar dan di **Info media…**. Format gambar yang tersedia mengikuti decoder Qt pada instalasi Anda. Jika decoder atau `ffprobe` belum tersedia, file tetap tercatat dalam indeks. Sinkronisasi memperbarui info media dan thumbnail untuk file baru atau berubah. Backup katalog menyimpan keduanya.

## Mengelola berkas

Bilah progres di bawah jendela muncul selama penyalinan, pemindahan, atau penghapusan. Setiap pilihan memiliki bobot yang sama. Progres penyalinan satu berkas dihitung dari byte yang disalin.

Di panel kanan atau hasil pencarian, gunakan **Ctrl+klik** untuk memilih beberapa item terpisah atau **Shift+klik** untuk memilih rentang pada halaman yang sama. Klik kanan salah satu item terpilih. Operasi folder mencakup seluruh isinya, termasuk subfolder kosong. Jika folder dan anaknya sama-sama dipilih, folder diproses sekali. **Salin ke…** dan **Pindahkan ke…** membuka pemilih folder tujuan. Nama yang sudah ada di tujuan tidak ditimpa. Pemindahan menghapus entri asal setelah penyalinan berhasil. Setelah penyalinan, pemindahan, atau penghapusan melalui aplikasi, ukuran folder, total indeks dan ruang kosong diperbarui otomatis. Berkas dan folder yang disalin atau dipindahkan ke dalam media terkatalog langsung masuk ke indeks tujuan tanpa pemindaian ulang.

**Hapus…** secara bawaan hanya menghapus entri indeks. Ini juga berlaku saat media dilepas. Pemindaian ulang akan menemukan kembali berkas yang masih ada. Centang **Hapus juga dari media, termasuk seluruh isi folder** lalu pilih **Hapus permanen** untuk menghapus sumber tanpa melalui tempat sampah. Pemindahan dan penghapusan asli membutuhkan media yang dapat ditulis.

## Backup dan restore

Pilih **Katalog → Backup database…**, lalu tentukan folder dan nama berkas. Aplikasi menyimpan satu berkas SQLite berisi kategori, media, indeks, serta catatan. Berkas asli di media tidak disalin.

Pilih **Katalog → Restore database…** untuk memilih backup. Setelah Anda mengonfirmasi, aplikasi memeriksa database lalu mengganti seluruh katalog aktif dengan isi backup. Buat backup terlebih dahulu jika ingin menyimpan perubahan katalog saat ini.

## Sinkronisasi inkremental

**Sinkronkan media** menggunakan inotify Linux untuk memeriksa folder yang berubah sejak pengindeksan atau sinkronisasi terakhir dalam sesi aplikasi. Perubahan ukuran dan waktu modifikasi dideteksi melalui metadata. Hanya entri baru, berubah, atau hilang beserta total folder terkait yang diperbarui.

Setelah aplikasi dibuka ulang, pemantauan terputus, atau batas inotify tercapai, aplikasi mencocokkan metadata seluruh pohon satu kali untuk membangun kembali pemantauan. Perintah mandiri `--update` juga melakukan pencocokan metadata. **Pindai ulang** tetap tersedia untuk membangun ulang indeks, termasuk pada sistem berkas jaringan yang tidak mengirim peristiwa perubahan lokal.

Centang **Sinkronisasi otomatis** di panel kiri agar aplikasi memeriksa perubahan setiap tiga detik selama jendela terbuka. Pilihan ini disimpan untuk sesi berikutnya dan awalnya nonaktif. Media offline dilewati. Saat pemantauan tidak tersedia, pemeriksaan metadata dicoba kembali setelah satu menit. Membatalkan sinkronisasi otomatis juga menonaktifkan centangnya.

Bilah aktivitas di bawah jendela bergerak selama pengindeksan. Saat menambahkan lokasi yang sudah terdaftar, pilih **Buka katalog**, **Tetap tambahkan**, atau **Batal**.

Saat indexing, aplikasi menyimpan frame pertama video sebagai thumbnail hingga 320 × 240 piksel. Pilih **Pindai ulang** untuk melengkapi video lama, lalu buka **Info media…** untuk melihat thumbnail secara offline.

Untuk audio dengan gambar tertanam, aplikasi menyimpan thumbnail sampul dan mengutamakan sampul depan jika ditandai. Gunakan **Pindai ulang** untuk melengkapi katalog lama.

Paket menyertakan PDFium untuk membuat thumbnail halaman pertama PDF. Pilih **Pindai ulang** untuk PDF yang sudah terdaftar. Saat menjalankan dari kode sumber, pasang `pypdfium2==5.16.1`.

Untuk Word (DOC/DOCX), Excel (XLS/XLSX), dan PowerPoint (PPT/PPTX), aplikasi memakai thumbnail PNG/JPEG tersimpan pada dokumen modern jika tersedia. Jika perlu, aplikasi membuat pratinjau sederhana dari teks awal, sel lembar pertama, atau teks slide pertama. Format kompleks, gambar, grafik, dan dokumen terenkripsi dapat menghasilkan pratinjau terbatas atau kosong. Paket menyertakan Pillow, olefile, dan xlrd. Pilih **Pindai ulang** untuk mengisi thumbnail katalog lama.

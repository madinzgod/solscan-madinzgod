# MADINZGOD — Solana Meme Coin Scanner

Scanner peluang meme coin Solana buat Termux. Python standar saja,
tanpa API key, tanpa `pip install`.

Sumber data: DexScreener, GeckoTerminal, RugCheck.

## Cara jalanin (Termux)

```bash
pkg install git python -y
git clone https://github.com/madinzgod/solscan-madinggod.git
cd solscan-madinggod
python solscan.py
```

Jalanin tanpa argumen buat masuk menu MADINZGOD.

## Mode lain

```bash
python solscan.py --baru          # fokus token umur < 6 jam
python solscan.py --watch 60      # scan ulang tiap 60 detik
python solscan.py --watch 60 --alert
python solscan.py cek <mint>      # cek satu token
python solscan.py evaluasi        # ukur akurasi prediksi tercatat
```

## Yang dinilai

Likuiditas, volume 1 jam, tekanan beli/jual, momentum 5m/1j/6j yang
selaras, akselerasi volume, umur token, rasio likuiditas/market cap,
RugCheck lengkap (mint/freeze authority, LP terkunci), plus bendera
risiko: dump, wash/bot, sudah pump, churn volume.

Grade A digerbang: likuiditas minimal $20rb, RugCheck maksimal 25,
tanpa bendera berat.

Tiap scan, kandidat skor 60+ dicatat ke `prediksi.csv`. Mode
`evaluasi` membandingkan harga catat vs harga sekarang dan
menampilkan hit-rate naik >= 0/20/50/70 persen.

## Peringatan

Ini alat saring, **bukan sinyal beli**. Tidak ada scanner yang bisa
menjanjikan token meme naik sekian persen. Mayoritas meme coin baru
berakhir rug atau nol. Pakai uang yang rela hilang, tentukan target
ambil untung dan batas rugi sebelum masuk.

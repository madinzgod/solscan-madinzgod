#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
solscan.py - Scanner peluang meme coin Solana buat Termux
=========================================================
Tanpa API key, tanpa pip install. Cuma Python bawaan (stdlib).

Sumber data gratis:
  - DexScreener  : token profile terbaru, token boost, data pair
  - GeckoTerminal: pool baru + pool trending di Solana
  - RugCheck     : skor risiko (opsional, buat kandidat teratas)

Cara pakai di Termux:
  pkg install python -y        (sekali saja, kalau belum ada)
  python solscan.py            scan sekali, tampilkan 15 teratas
  python solscan.py --watch 60 scan ulang tiap 60 detik
  python solscan.py --top 25 --min-liq 10000
  python solscan.py --baru     fokus token umur < 6 jam
  python solscan.py cek <alamat_mint>   cek satu token
  python solscan.py evaluasi   ukur akurasi prediksi yang tercatat
                               (naik >=0/20/50/70 persen berapa %)

PENTING: ini alat saring, BUKAN sinyal beli. Mayoritas meme coin
baru berakhir rug / ke nol. Skor tinggi = layak DILIHAT lebih
dalam (holder, mint/freeze authority, komunitas), bukan layak
langsung dibeli. Uang yang dipakai harus uang yang rela hilang.
"""

import argparse
import pathlib
import subprocess
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import math
import os
import shutil
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

UA = {"User-Agent": "solscan-termux/1.0", "Accept": "application/json"}

# Token besar / stablecoin yang bukan target meme scan
ABAIKAN = {
    "So11111111111111111111111111111111111111112",   # SOL wrapped
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
    "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",  # BONK
    "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",   # JUP
    "mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So",   # mSOL
    "J1toso1uCk3RLmjorhTtrVwY9HJ7X8V9yYac6Y7kGCPn",  # JitoSOL
}


def ambil_json(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def aman(fn, bawaan):
    try:
        return fn()
    except Exception:
        return bawaan


def fnum(x, bawaan=0.0):
    try:
        if x is None:
            return bawaan
        return float(x)
    except (TypeError, ValueError):
        return bawaan


# ---------------------------------------------------------------- kandidat
def kumpulkan_kandidat():
    """Return dict mint -> {'sumber': set, 'reserve': float|None, 'boost': float}"""
    kandidat = {}

    def tambah(mint, sumber, reserve=None, boost=0.0, tx_unik=None):
        if not mint or mint in ABAIKAN or len(mint) < 32:
            return
        k = kandidat.setdefault(
            mint, {"sumber": set(), "reserve": None, "boost": 0.0})
        k["sumber"].add(sumber)
        if reserve:
            k["reserve"] = max(k["reserve"] or 0.0, reserve)
        k["boost"] = max(k["boost"], boost)
        if tx_unik:
            k["tx_unik"] = tx_unik

    # Semua sumber diambil BARENGAN, bukan antri satu-satu
    url_sumber = {
        "profile": "https://api.dexscreener.com/token-profiles/latest/v1",
        "boost": "https://api.dexscreener.com/token-boosts/latest/v1",
        "pool-baru": "https://api.geckoterminal.com/api/v2/networks/solana/new_pools?page=1",
        "trending": "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?page=1",
    }
    with ThreadPoolExecutor(max_workers=4) as ex:
        masa = {nama: ex.submit(aman, lambda u=url: ambil_json(u), [])
                for nama, url in url_sumber.items()}
        data_sumber = {nama: f.result() for nama, f in masa.items()}

    for item in data_sumber["profile"] or []:
        if item.get("chainId") == "solana":
            tambah(item.get("tokenAddress"), "profile")
    for item in data_sumber["boost"] or []:
        if item.get("chainId") == "solana":
            tambah(item.get("tokenAddress"), "boost",
                   boost=fnum(item.get("totalAmount")))
    for nama in ("pool-baru", "trending"):
        data = data_sumber[nama] or {}
        for pool in data.get("data", []):
            rel = pool.get("relationships", {})
            base_id = (rel.get("base_token", {}).get("data", {})
                       .get("id", ""))
            mint = base_id.split("_", 1)[1] if "_" in base_id else ""
            reserve = fnum(pool.get("attributes", {}).get("reserve_in_usd"),
                           None)
            txg = (pool.get("attributes", {}).get("transactions")
                   or {}).get("h1") or {}
            tambah(mint, nama, reserve=reserve, tx_unik={
                "buyers": fnum(txg.get("buyers")),
                "sellers": fnum(txg.get("sellers")),
            } if txg else None)

    return kandidat


def ambil_pairs(mints):
    """Ambil data pair DexScreener per batch 30 alamat, barengan."""
    batchs = [",".join(mints[i:i + 30])
              for i in range(0, len(mints), 30)]
    pairs = []
    with ThreadPoolExecutor(max_workers=5) as ex:
        for hasil in ex.map(
                lambda b: aman(lambda: ambil_json(
                    f"https://api.dexscreener.com/tokens/v1/solana/{b}"),
                    []), batchs):
            if isinstance(hasil, list):
                pairs.extend(hasil)
    return pairs


def rugcheck(mint):
    """Laporan RugCheck lengkap: skor risiko 0-100 (kecil = lebih aman),
    mint/freeze authority, persen LP terkunci, daftar risiko.
    Return dict; skor None kalau API gagal."""
    data = aman(lambda: ambil_json(
        f"https://api.rugcheck.xyz/v1/tokens/{mint}/report",
        timeout=15), None)
    if not data:
        return {"skor": None, "risiko": [], "bahaya": 0,
                "mint_auth": None, "freeze_auth": None, "lp_kunci": None}
    risiko = [r.get("name", "?") for r in data.get("risks", [])
              if r.get("level") in ("danger", "warn")]
    bahaya = sum(1 for r in data.get("risks", [])
                 if r.get("level") == "danger")
    lp_kunci = None
    for pasar in data.get("markets") or []:
        pct = (pasar.get("lp") or {}).get("lpLockedPct")
        if pct is not None:
            lp_kunci = max(lp_kunci or 0.0, fnum(pct))
    return {
        "skor": data.get("score_normalised"),
        "risiko": risiko,
        "bahaya": bahaya,
        "mint_auth": bool(data.get("mintAuthority")),
        "freeze_auth": bool(data.get("freezeAuthority")),
        "lp_kunci": lp_kunci,
        "rugged": bool(data.get("rugged")),
    }


# ---------------------------------------------------------------- penilaian
def nilai_token(pair, info, sekarang_ms):
    base = pair.get("baseToken", {})
    liq = fnum((pair.get("liquidity") or {}).get("usd"), None)
    if liq is None:
        liq = info.get("reserve")  # cadangan dari GeckoTerminal
    vol = pair.get("volume") or {}
    tx = pair.get("txns") or {}
    chg = pair.get("priceChange") or {}
    vol1 = fnum(vol.get("h1"))
    vol24 = fnum(vol.get("h24"))
    vol5 = fnum(vol.get("m5"))
    buys1 = fnum((tx.get("h1") or {}).get("buys"))
    sells1 = fnum((tx.get("h1") or {}).get("sells"))
    chg5 = fnum(chg.get("m5"))
    chg1 = fnum(chg.get("h1"))
    chg6 = fnum(chg.get("h6"))
    mcap = fnum(pair.get("marketCap") or pair.get("fdv"))
    dibuat = pair.get("pairCreatedAt")
    umur_jam = ((sekarang_ms - dibuat) / 3_600_000) if dibuat else None

    skor = 0.0
    alasan = []
    bendera = []

    # Likuiditas (20): makin dalam makin susah di-rug / slippage kecil
    if liq is None:
        bendera.append("LIKUIDITAS TIDAK TERBACA")
    elif liq >= 100_000:
        skor += 20; alasan.append("liq dalam")
    elif liq >= 50_000:
        skor += 16
    elif liq >= 20_000:
        skor += 12
    elif liq >= 10_000:
        skor += 8
    elif liq >= 5_000:
        skor += 5; bendera.append("likuiditas tipis")
    else:
        skor += 2; bendera.append("LIKUIDITAS SANGAT TIPIS")

    # Volume 1 jam (20): ada yang benar-benar trading
    if vol1 >= 500_000:
        skor += 20; alasan.append("volume 1j sangat tinggi")
    elif vol1 >= 100_000:
        skor += 16; alasan.append("volume 1j tinggi")
    elif vol1 >= 25_000:
        skor += 12
    elif vol1 >= 5_000:
        skor += 8
    elif vol1 >= 1_000:
        skor += 4
    else:
        bendera.append("volume sepi")

    # Tekanan beli 1 jam (15)
    total_tx = buys1 + sells1
    if total_tx >= 30:
        rasio = buys1 / total_tx
        if rasio >= 0.65:
            skor += 15; alasan.append(f"pembeli dominan {rasio:.0%}")
        elif rasio >= 0.55:
            skor += 11
        elif rasio >= 0.45:
            skor += 7
        elif rasio >= 0.35:
            skor += 3; bendera.append("penjual lebih banyak")
        else:
            bendera.append("JUAL DOMINAN")
    elif total_tx > 0:
        skor += 3; bendera.append("transaksi sedikit")

    # Momentum sehat (15): naik tapi belum meledak = masih ada ruang.
    # Sudah pump ratusan persen sejam = kemungkinan besar lo exit liquidity.
    if chg1 > 300:
        skor += 2; bendera.append(f"SUDAH PUMP {chg1:.0f}%/1j")
    elif chg1 > 100:
        skor += 7; bendera.append(f"sudah naik {chg1:.0f}%/1j")
    elif chg1 >= 20:
        skor += 15; alasan.append(f"momentum naik {chg1:.0f}%/1j")
    elif chg1 >= 0:
        skor += 11
    elif chg1 >= -20:
        skor += 6
    elif chg1 >= -50:
        skor += 2; bendera.append(f"turun {chg1:.0f}%/1j")
    else:
        skor -= 15; bendera.append(f"DUMP {chg1:.0f}%/1j")
    if chg5 < -25:
        skor -= 6; bendera.append(f"dump 5 menit {chg5:.0f}%")
    # Rasio beli nyaris 100% dengan jual hampir nol = pola wash/bot,
    # bukan permintaan organik
    if total_tx >= 100 and buys1 / max(total_tx, 1) >= 0.97:
        skor -= 8
        bendera.append("wash/bot?")
    # Volume berkali-kali likuiditas dalam sejam = churn, bukan akumulasi
    if liq and vol1 / liq > 20:
        skor -= 5
        bendera.append(f"volume {vol1/liq:.0f}x liq")

    # Keselarasan momentum: 5m, 1j, 6j searah naik = tren nyata,
    # bukan satu candle hijau. Berlawanan arah = rawan pembalikan.
    if chg5 > 0 and chg1 > 0 and chg6 > 0:
        skor += 5; alasan.append("momentum 5m/1j/6j selaras naik")
    elif chg5 < -10 and chg1 > 20:
        skor -= 5; bendera.append("5m berbalik turun setelah naik 1j")

    # Akselerasi volume: volume 5 menit terakhir diannualisasi vs 1 jam.
    # Naik tajam = minat baru masuk; anjlok = pesta selesai.
    if vol1 >= 5000 and (umur_jam or 0) > 0.5:
        akselerasi = (vol5 * 12) / vol1
        if akselerasi >= 2:
            skor += 5; alasan.append(f"volume mengakselerasi {akselerasi:.1f}x")
        elif akselerasi <= 0.3:
            skor -= 5; bendera.append("volume 5m anjlok")

    # Umur (10): titik manis 1 jam - 3 hari
    if umur_jam is None:
        skor += 3
    elif umur_jam < 0.17:
        skor += 2; bendera.append("umur <10m")
    elif umur_jam < 1:
        skor += 6
    elif umur_jam <= 72:
        skor += 10; alasan.append("umur 1-72j")
    elif umur_jam <= 24 * 14:
        skor += 6
    else:
        skor += 3

    # Rasio likuiditas vs mcap (10)
    if liq and mcap > 0:
        rasio_lm = liq / mcap
        if rasio_lm >= 0.15:
            skor += 10; alasan.append("liq/mcap ok")
        elif rasio_lm >= 0.08:
            skor += 7
        elif rasio_lm >= 0.04:
            skor += 4
        else:
            skor += 1; bendera.append("mcap jauh di atas likuiditas")

    # Pembeli unik (GeckoTerminal): banyak wallet beda yang beli =
    # permintaan organik. Beli banyak tapi wallet sedikit = bot/satu whale.
    tx_unik = info.get("tx_unik") or {}
    buyers_u = tx_unik.get("buyers", 0)
    sellers_u = tx_unik.get("sellers", 0)
    if buyers_u + sellers_u >= 20:
        rasio_u = buyers_u / (buyers_u + sellers_u)
        if rasio_u >= 0.6 and buyers_u >= 100:
            skor += 6; alasan.append(f"{int(buyers_u)} pembeli unik/1j")
        elif rasio_u >= 0.55:
            skor += 3
        elif rasio_u < 0.4:
            skor -= 5; bendera.append("penjual unik dominan")
    if buys1 >= 200 and buyers_u and buys1 / buyers_u > 8:
        skor -= 6; bendera.append("beli berulang wallet sama")

    # Ukuran transaksi rata-rata: receh = wash, besar = uang beneran
    if total_tx >= 50 and vol1 > 0:
        rata_tx = vol1 / total_tx
        if rata_tx < 5:
            skor -= 6; bendera.append(f"rata tx ${rata_tx:.0f}, wash?")
        elif rata_tx >= 50:
            skor += 4; alasan.append(f"rata tx ${rata_tx:.0f}")

    # Tekanan beli 5 menit vs 1 jam: memburuk = momentum mau mati
    buys5 = fnum((tx.get("m5") or {}).get("buys"))
    sells5 = fnum((tx.get("m5") or {}).get("sells"))
    if buys5 + sells5 >= 20 and total_tx >= 30:
        rasio5 = buys5 / (buys5 + sells5)
        rasio1 = buys1 / total_tx
        if rasio5 >= rasio1 + 0.15:
            skor += 4; alasan.append("tekanan beli 5m menguat")
        elif rasio5 <= rasio1 - 0.2:
            skor -= 5; bendera.append("tekanan beli 5m melemah")

    # Sudah naik jauh dalam 6 jam = ruang naik menyempit
    if chg6 > 500:
        skor -= 6; bendera.append(f"sudah +{chg6:.0f}%/6j")
    elif chg6 > 300:
        skor -= 3; bendera.append(f"sudah +{chg6:.0f}%/6j")

    # FDV jauh di atas mcap = supply terkunci siap jadi tekanan jual
    fdv = fnum(pair.get("fdv"))
    if fdv and mcap and fdv / mcap > 3:
        skor -= 4; bendera.append(f"FDV {fdv/mcap:.1f}x mcap")

    # Sosial lengkap: X + Telegram + website
    info_pair = pair.get("info") or {}
    sosial = {x.get("type") for x in info_pair.get("socials") or []}
    if "twitter" in sosial and "telegram" in sosial:
        skor += 3; alasan.append("X+Telegram")
    if info_pair.get("websites"):
        skor += 2; alasan.append("website")

    # Sinyal sosial / promosi (10)
    sumber = info.get("sumber", set())
    if "profile" in sumber:
        skor += 4; alasan.append("profile/sosial")
    if "boost" in sumber:
        skor += 3; alasan.append("boost")
    if "trending" in sumber:
        skor += 3; alasan.append("trending GeckoTerminal")

    return {
        "mint": base.get("address", ""),
        "simbol": base.get("symbol", "?"),
        "nama": base.get("name", ""),
        "dex": pair.get("dexId", "?"),
        "harga": fnum(pair.get("priceUsd")),
        "liq": liq,
        "vol1": vol1,
        "vol24": vol24,
        "buys1": int(buys1),
        "sells1": int(sells1),
        "chg5": chg5, "chg1": chg1, "chg6": chg6,
        "mcap": mcap,
        "umur_jam": umur_jam,
        "skor": max(0.0, min(100.0, skor)),
        "alasan": alasan,
        "bendera": bendera,
        "url": pair.get("url", ""),
        "rug": None,
        "rug_risiko": [],
    }


def scan(min_liq=3000, maks_umur_jam=None, pakai_rugcheck=True):
    kandidat = kumpulkan_kandidat()
    pairs = ambil_pairs(list(kandidat.keys()))
    sekarang_ms = time.time() * 1000

    # Satu token bisa punya banyak pair: ambil yang likuiditas+volume terbesar
    terbaik = {}
    for pair in pairs:
        mint = (pair.get("baseToken") or {}).get("address", "")
        if mint not in kandidat:
            continue
        bobot = (fnum((pair.get("liquidity") or {}).get("usd"))
                 + fnum((pair.get("volume") or {}).get("h24")))
        if mint not in terbaik or bobot > terbaik[mint][0]:
            terbaik[mint] = (bobot, pair)

    hasil = []
    for mint, (_, pair) in terbaik.items():
        t = nilai_token(pair, kandidat[mint], sekarang_ms)
        if t["liq"] is not None and t["liq"] < min_liq:
            continue
        if (maks_umur_jam is not None and t["umur_jam"] is not None
                and t["umur_jam"] > maks_umur_jam):
            continue
        hasil.append(t)

    hasil.sort(key=lambda t: t["skor"], reverse=True)

    # RugCheck cuma buat 20 teratas (hemat panggilan API)
    if pakai_rugcheck:
        with ThreadPoolExecutor(max_workers=10) as ex:
            list(ex.map(terapkan_rugcheck, hasil[:20]))
        hasil.sort(key=lambda t: t["skor"], reverse=True)

    # Gerbang grade A: skor tinggi saja tidak cukup. Token dengan
    # likuiditas < $20rb, RugCheck > 25, atau bendera berat tidak
    # boleh masuk A seberapa pun bagusnya momentumnya.
    for t in hasil:
        gerbang_a(t)
    hasil.sort(key=lambda t: t["skor"], reverse=True)
    return hasil


def gerbang_a(t):
    berat = any(k in " ".join(t["bendera"]) for k in
                ("DUMP", "RUGCHECK BAHAYA", "wash/bot",
                 "SUDAH PUMP", "MINT AUTHORITY", "FREEZE"))
    if t["skor"] >= 75 and (berat or (t["liq"] or 0) < 20_000
                            or t["chg1"] < -10 or t["chg5"] < -10
                            or (t["rug"] is not None and t["rug"] > 25)):
        t["skor"] = 74.0


def terapkan_rugcheck(t):
    """Sesuaikan skor token dari laporan RugCheck lengkap."""
    r = rugcheck(t["mint"])
    t["rug"] = r["skor"]
    t["rug_risiko"] = r["risiko"]
    t["lp_kunci"] = r["lp_kunci"]
    t["mint_auth"] = r["mint_auth"]
    t["freeze_auth"] = r["freeze_auth"]
    if r.get("rugged"):
        t["skor"] = 0.0
        t["bendera"].append("SUDAH RUG menurut RugCheck")
        return
    if r["skor"] is not None:
        if r["skor"] <= 25:
            t["skor"] = min(100.0, t["skor"] + 5)
            t["alasan"].append(f"RugCheck aman ({r['skor']})")
        elif r["skor"] >= 70:
            t["skor"] = max(0.0, t["skor"] - 20)
            t["bendera"].append(f"RUGCHECK BAHAYA ({r['skor']})")
        elif r["skor"] >= 50:
            t["skor"] = max(0.0, t["skor"] - 10)
            t["bendera"].append(f"RugCheck waspada ({r['skor']})")
    # Authority aktif = dev masih bisa cetak token / bekukan wallet lo
    if r["mint_auth"]:
        t["skor"] = max(0.0, t["skor"] - 15)
        t["bendera"].append("MINT AUTHORITY AKTIF, supply bisa ditambah")
    if r["freeze_auth"]:
        t["skor"] = max(0.0, t["skor"] - 15)
        t["bendera"].append("FREEZE AUTHORITY AKTIF, wallet bisa dibekukan")
    if r["mint_auth"] is False and r["freeze_auth"] is False:
        t["alasan"].append("mint+freeze authority mati")
    # LP terkunci = likuiditas tidak bisa ditarik dev seenaknya
    if r["lp_kunci"] is not None:
        if r["lp_kunci"] >= 90:
            t["skor"] = min(100.0, t["skor"] + 5)
            t["alasan"].append(f"LP terkunci {r['lp_kunci']:.0f}%")
        elif r["lp_kunci"] <= 0:
            t["bendera"].append("LP tidak terkunci")
    if r["bahaya"] >= 2:
        t["skor"] = max(0.0, t["skor"] - 10)


# ---------------------------------------------------------------- tampilan
def fmt_usd(x):
    if x is None:
        return "?"
    if x >= 1_000_000:
        return f"${x/1_000_000:.2f}jt"
    if x >= 1_000:
        return f"${x/1_000:.1f}rb"
    return f"${x:.0f}"


def fmt_umur(jam):
    if jam is None:
        return "?"
    if jam < 1:
        return f"{jam*60:.0f}m"
    if jam < 48:
        return f"{jam:.1f}j"
    return f"{jam/24:.1f}h"


def grade(skor):
    if skor >= 75:
        return "A"
    if skor >= 60:
        return "B"
    if skor >= 45:
        return "C"
    return "D"


def peluang(t):
    """Kategori peluang lanjut naik dari skor + bendera.
    Ini kategori relatif, BUKAN persen probabilitas: tidak ada yang
    bisa menjanjikan token meme naik sekian persen. Akurasi nyata
    diukur lewat mode evaluasi dari catatan prediksi lo sendiri."""
    berat = any(k in " ".join(t["bendera"]) for k in
                ("DUMP", "RUGCHECK BAHAYA", "wash/bot", "SUDAH PUMP",
                 "AUTHORITY AKTIF", "SUDAH RUG"))
    if berat:
        return "RENDAH (ada bendera berat)"
    if t["skor"] >= 75:
        return "TINGGI relatif"
    if t["skor"] >= 60:
        return "SEDANG"
    if t["skor"] >= 45:
        return "RENDAH-SEDANG"
    return "RENDAH"


PAKAI_WARNA = True


def w(teks, kode):
    """Bungkus teks dengan warna ANSI kalau warna aktif."""
    if not PAKAI_WARNA:
        return str(teks)
    return f"\033[{kode}m{teks}\033[0m"


# Palet lembut 256-warna: tidak neon, enak di mata di layar gelap
C_HIJAU = "38;5;71"
C_MERAH = "38;5;167"
C_KUNING = "38;5;179"
C_CYAN = "38;5;73"
C_BIRU = "38;5;68"
C_ABU = "38;5;255"  # putih, bukan abu
C_PUTIH = "1;38;5;255"


def lebar_layar():
    return max(42, min(shutil.get_terminal_size().columns, 58))


def w_persen(x):
    teks = f"{x:+.1f}%"
    return w(teks, C_HIJAU if x > 0 else C_MERAH if x < 0 else C_ABU)


def w_grade(skor):
    g = grade(skor)
    kode = {"A": "48;5;65;38;5;255", "B": "48;5;66;38;5;255",
            "C": "48;5;136;38;5;255", "D": "48;5;131;38;5;255"}[g]
    return w(f" {g} {skor:.0f} ", kode)


def w_peluang(t):
    p = peluang(t)
    if p.startswith("TINGGI"):
        return w(p, C_HIJAU)
    if p == "SEDANG":
        return w(p, C_CYAN)
    if "berat" in p:
        return w(p, C_MERAH)
    return w(p, C_KUNING)


def baris_bungkus(awalan, isi, kode):
    lebar = lebar_layar()
    for baris in textwrap.wrap(isi, width=lebar - len(awalan)):
        print(w(awalan + baris, kode))
        awalan = " " * len(awalan)


def kepala_tampilan(jumlah):
    jam = datetime.now().strftime("%H:%M:%S")
    lebar = lebar_layar()
    print()
    print(w("─" * lebar, C_CYAN))
    print(w(f"SOLANA MEME SCAN  {jam}", C_PUTIH)
          + w(f"   {jumlah} lolos saring", C_ABU))
    print(w("─" * lebar, C_CYAN))
    sys.stdout.flush()


# Palet Premium Crypto Intelligence Terminal (truecolor)
BG = "48;2;16;27;36"          # #101B24 card
BG2 = "48;2;23;37;48"         # #172530 secondary
TEKS = "38;2;241;245;249"     # #F1F5F9
SEKUNDER = "38;2;148;163;184"  # #94A3B8
POSITIF = "38;2;32;232;121"   # #20E879
NEGATIF = "38;2;255;83;100"   # #FF5364
WASPADA = "38;2;255;194;71"   # #FFC247
AKSEN = "38;2;54;185;255"     # #36B9FF
BORDER = "38;2;38;55;70"      # #263746


def tampilkan_token(i, t):
    lebar = lebar_layar()
    dalam = lebar - 4

    def baris(isi=""):
        teks = w("│ ", BORDER + ";" + BG) + isi
        sisa = max(0, lebar - len_terlihat(teks))
        print(teks + w(" " * sisa, BG))

    def lab(teks):
        return w(teks + " ", SEKUNDER + ";" + BG)

    def val(teks):
        return w(str(teks), "1;" + TEKS + ";" + BG)

    def persen(x):
        if x > 0:
            return w(f"▲ +{x:.1f}%", POSITIF + ";" + BG)
        if x < 0:
            return w(f"▼ {x:.1f}%", NEGATIF + ";" + BG)
        return w("■ 0.0%", SEKUNDER + ";" + BG)

    def dua(kiri, kanan):
        baris(kiri + " " * max(1, 26 - len_terlihat(kiri)) + kanan)

    g = grade(t["skor"])
    judul = (w(f"#{i} ", AKSEN + ";" + BG)
             + w(t["simbol"][:16].upper(), "1;" + TEKS + ";" + BG))
    badge = w(f" {g}{t['skor']:.0f} · {peluang(t).replace(' relatif', '')} ",
              "1;" + TEKS + ";" + BG2)
    print()
    print(w("╭─ ", BORDER) + judul
          + " " * max(1, lebar - len_terlihat(judul)
                      - len_terlihat(badge) - 3) + badge)
    if t["harga"] > 0:
        target = "$" + format(t["harga"] * 1.7, ".8g")
        baris(val(f"${t['harga']:.8g}") + "  " + persen(t["chg1"])
              + w(" 1j", SEKUNDER + ";" + BG))
        baris(lab("Target +70%") + w(target, POSITIF + ";" + BG)
              + w(f"   {t['dex']}", SEKUNDER + ";" + BG))
    baris()
    dua(lab("Liquidity") + val(fmt_usd(t["liq"])),
        lab("Volume") + val(fmt_usd(t["vol1"])))
    dua(lab("Market Cap") + val(fmt_usd(t["mcap"])),
        lab("Age") + val(fmt_umur(t["umur_jam"])))
    total = t["buys1"] + t["sells1"]
    rasio = f"{t['buys1'] / total:.0%}" if total else "?"
    dua(lab("Buy/Sell") + val(f"{t['buys1']}/{t['sells1']}"),
        lab("Buy Ratio") + val(rasio))
    baris(lab("5m") + persen(t["chg5"]) + "   "
          + lab("1j") + persen(t["chg1"]) + "   "
          + lab("6j") + persen(t["chg6"]))
    baris()
    # Keamanan dipisah dari performa harga
    rug = t["rug"]
    if rug is not None and rug <= 25:
        status = w("✓ VERIFIED", "1;" + POSITIF + ";" + BG)
    elif rug is not None and rug >= 70:
        status = w("⚠ RISK", "1;" + NEGATIF + ";" + BG)
    else:
        status = w("⚠ CHECK", "1;" + WASPADA + ";" + BG)
    aman = [status, w(f"Rug {rug if rug is not None else '?'}",
                      SEKUNDER + ";" + BG)]
    if t.get("mint_auth") is False:
        aman.append(w("Mint ✓", SEKUNDER + ";" + BG))
    elif t.get("mint_auth"):
        aman.append(w("Mint ⚠", NEGATIF + ";" + BG))
    if t.get("freeze_auth") is False:
        aman.append(w("Freeze ✓", SEKUNDER + ";" + BG))
    elif t.get("freeze_auth"):
        aman.append(w("Freeze ⚠", NEGATIF + ";" + BG))
    if t.get("lp_kunci") is not None:
        aman.append(w(f"LP {t['lp_kunci']:.0f}%",
                      SEKUNDER + ";" + BG))
    baris(w(" · ", BORDER + ";" + BG).join(aman))
    if t["alasan"]:
        for n, potong in enumerate(textwrap.wrap(
                " · ".join(t["alasan"]), width=dalam - 2)):
            baris(w(("✓ " if n == 0 else "  ") + potong,
                    POSITIF + ";" + BG))
    if t["bendera"]:
        for n, potong in enumerate(textwrap.wrap(
                " · ".join(t["bendera"]), width=dalam - 2)):
            baris(w(("⚠ " if n == 0 else "  ") + potong,
                    WASPADA + ";" + BG))
    for risiko in t["rug_risiko"][:3]:
        baris(w("⚠ " + risiko, WASPADA + ";" + BG))
    baris(w(t["mint"], SEKUNDER + ";" + BG))
    print(w("╰" + "─" * (lebar - 1), BORDER))
    sys.stdout.flush()


def len_terlihat(teks):
    """Panjang teks tanpa kode warna ANSI."""
    import re
    return len(re.sub(r"\033\[[0-9;]*m", "", str(teks)))


def kaki_tampilan():
    pass


def tampilkan(hasil, top):
    kepala_tampilan(len(hasil))
    if not hasil:
        print(w("Kosong.",
                C_KUNING))
        return
    for i, t in enumerate(hasil[:top], 1):
        tampilkan_token(i, t)
    kaki_tampilan()


def tampilkan_satu_satu(hasil, top, pakai_rugcheck=True):
    """Munculin token satu-satu begitu RugCheck-nya selesai,
    tidak nunggu semuanya beres dulu."""
    kepala_tampilan(len(hasil))
    if not hasil:
        print(w("Kosong.",
                C_KUNING))
        return
    tampil = hasil[:top]
    if pakai_rugcheck:
        with ThreadPoolExecutor(max_workers=10) as ex:
            masa = [ex.submit(terapkan_rugcheck, t) for t in tampil]
            for i, (t, f) in enumerate(zip(tampil, masa), 1):
                f.result()
                gerbang_a(t)
                tampilkan_token(i, t)
    else:
        for i, t in enumerate(tampil, 1):
            tampilkan_token(i, t)
    kaki_tampilan()


def simpan_csv(hasil, berkas):
    baru = not os.path.exists(berkas)
    with open(berkas, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if baru:
            w.writerow(["waktu", "skor", "simbol", "mint", "liq", "vol1",
                        "mcap", "chg1", "umur_jam", "rug"])
        waktu = datetime.now(timezone.utc).isoformat()
        for t in hasil:
            w.writerow([waktu, f"{t['skor']:.0f}", t["simbol"], t["mint"],
                        t["liq"], t["vol1"], t["mcap"], t["chg1"],
                        t["umur_jam"], t["rug"]])


def notif_termux(judul, isi):
    if shutil.which("termux-notification"):
        subprocess.run(["termux-notification", "--title", judul,
                        "--content", isi], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def cek_satu(mint):
    pairs = ambil_pairs([mint])
    if not pairs:
        print("Token tidak ditemukan di DexScreener.")
        return
    info = {"sumber": set(), "reserve": None, "boost": 0.0}
    hasil = [nilai_token(p, info, time.time() * 1000) for p in pairs]
    hasil.sort(key=lambda t: t["skor"], reverse=True)
    terapkan_rugcheck(hasil[0])
    tampilkan(hasil[:1], 1)


BERKAS_PREDIKSI = "prediksi.csv"


def catat_prediksi(hasil, skor_min=60):
    """Catat kandidat skor >= skor_min + harga sekarang, supaya nanti
    bisa dievaluasi: beneran naik berapa persen? Ini satu-satunya
    cara jujur mengukur akurasi scanner, bukan klaim."""
    lama = []
    if os.path.exists(BERKAS_PREDIKSI):
        with open(BERKAS_PREDIKSI, encoding="utf-8") as f:
            lama = list(csv.DictReader(f))
    sekarang = time.time()
    baru = 0
    with open(BERKAS_PREDIKSI, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if not lama:
            w.writerow(["epoch", "waktu", "skor", "simbol", "mint",
                        "harga", "liq", "mcap"])
        for t in hasil:
            if t["skor"] < skor_min or t["harga"] <= 0:
                continue
            # jangan catat mint yang sama dua kali dalam 1 jam
            if any(r["mint"] == t["mint"]
                   and sekarang - fnum(r["epoch"]) < 3600 for r in lama):
                continue
            w.writerow([int(sekarang),
                        datetime.now().strftime("%Y-%m-%d %H:%M"),
                        f"{t['skor']:.0f}", t["simbol"], t["mint"],
                        t["harga"], t["liq"], t["mcap"]])
            baru += 1
    # prediksi tetap dicatat diam-diam buat mode evaluasi


def evaluasi():
    """Ukur akurasi nyata: bandingkan harga saat dicatat vs sekarang."""
    if not os.path.exists(BERKAS_PREDIKSI):
        print("prediksi.csv belum ada.")
        return
    with open(BERKAS_PREDIKSI, encoding="utf-8") as f:
        baris = list(csv.DictReader(f))
    if not baris:
        print("prediksi.csv kosong.")
        return
    mints = list({r["mint"] for r in baris})
    harga_kini = {}
    for pair in ambil_pairs(mints):
        mint = (pair.get("baseToken") or {}).get("address", "")
        harga = fnum(pair.get("priceUsd"))
        if harga > 0:
            harga_kini[mint] = max(harga_kini.get(mint, 0), harga)
    sekarang = time.time()
    perubahan = []
    print(f"\n=== EVALUASI {len(baris)} PREDIKSI ===")
    for r in baris:
        kini = harga_kini.get(r["mint"])
        awal = fnum(r["harga"])
        umur_jam = (sekarang - fnum(r["epoch"])) / 3600
        if not kini or awal <= 0:
            print(f"{r['simbol']:12s} skor {r['skor']:>3s} "
                  f"umur {umur_jam:5.1f}j  harga kini tidak terbaca "
                  f"(mungkin sudah mati)")
            perubahan.append(-100.0)
            continue
        pct = (kini / awal - 1) * 100
        perubahan.append(pct)
        print(f"{r['simbol']:12s} skor {r['skor']:>3s} "
              f"umur {umur_jam:5.1f}j  {pct:+8.1f}%")
    n = len(perubahan)
    urut = sorted(perubahan)
    median = urut[n // 2] if n % 2 else (urut[n // 2 - 1] + urut[n // 2]) / 2
    for ambang in (0, 20, 50, 70):
        kena = sum(1 for p in perubahan if p >= ambang)
        print(f"naik >= {ambang:3d}% : {kena}/{n} = {kena/n:.0%}")
    print(f"median perubahan: {median:+.1f}% | "
          f"terbaik {max(perubahan):+.1f}% | terburuk {min(perubahan):+.1f}%")


HURUF_BESAR = {
    "M": ["█   █", "██ ██", "█ █ █", "█   █", "█   █"],
    "A": [" ███ ", "█   █", "█████", "█   █", "█   █"],
    "D": ["████ ", "█   █", "█   █", "█   █", "████ "],
    "I": ["█████", "  █  ", "  █  ", "  █  ", "█████"],
    "N": ["█   █", "██  █", "█ █ █", "█  ██", "█   █"],
    "Z": ["█████", "   █ ", "  █  ", " █   ", "█████"],
    "G": [" ████", "█    ", "█  ██", "█   █", " ███ "],
    "O": [" ███ ", "█   █", "█   █", "█   █", " ███ "],
}


def banner():
    """Layar pembuka: MADINZGOD segede gaban di tengah atas."""
    if sys.stdout.isatty():
        print("\033[2J\033[H", end="")  # pindah ke layar/menu baru
    lebar = shutil.get_terminal_size().columns
    kata = "MADINZGOD"
    warna_baris = [C_CYAN, C_HIJAU, C_KUNING, C_HIJAU, C_CYAN]
    for baris in range(5):
        teks = " ".join(HURUF_BESAR[h][baris] for h in kata)
        print(w(teks.center(lebar), warna_baris[baris]))
    print()
    print(w("SOLANA MEME COIN SCANNER".center(lebar), C_PUTIH))
    print(w("═" * min(lebar, 60), C_CYAN))


def jalankan_scan(top=15, min_liq=3000, baru=False, watch=0,
                  pakai_rugcheck=True, alert=False, save=None):
    maks_umur = 6 if baru else None
    sudah_alert = set()
    while True:
        try:
            hasil = scan(min_liq=min_liq, maks_umur_jam=maks_umur,
                         pakai_rugcheck=False)
        except Exception as e:
            print(w(f"Gagal scan: {e}. Cek koneksi internet.", C_MERAH))
            if not watch:
                return 1
            time.sleep(watch)
            continue
        tampilkan_satu_satu(hasil, top, pakai_rugcheck=pakai_rugcheck)
        catat_prediksi(hasil)
        if save:
            simpan_csv(hasil, save)
        if alert:
            for t in hasil:
                if t["skor"] >= 75 and t["mint"] not in sudah_alert:
                    sudah_alert.add(t["mint"])
                    notif_termux(
                        f"Solscan: {t['simbol']} skor {t['skor']:.0f}",
                        f"liq {fmt_usd(t['liq'])} vol1j {fmt_usd(t['vol1'])} "
                        f"1j {t['chg1']:+.0f}% - cek dulu, bukan sinyal beli")
        if not watch:
            return 0
        print(w(f"\n--- scan ulang {watch} detik lagi "
                f"(Ctrl+C berhenti) ---", "2"))
        try:
            time.sleep(watch)
        except KeyboardInterrupt:
            pass
            return 0


def layar_baru(teks):
    """Tampilkan hasil di layar penuh terpisah dari menu.
    Enter = halaman berikut, q = balik menu."""
    baris = teks.splitlines()
    tinggi = max(10, shutil.get_terminal_size().lines - 2)
    halaman = [baris[i:i + tinggi]
               for i in range(0, len(baris), tinggi)] or [[]]
    for n, isi in enumerate(halaman):
        print("\033[2J\033[H", end="")
        print("\n".join(isi))
        if n < len(halaman) - 1:
            try:
                jawab = input(w(f"\n[{n + 1}/{len(halaman)}] "
                                f"Enter: lanjut  q: menu ", C_KUNING))
            except (EOFError, KeyboardInterrupt):
                return
            if jawab.strip().lower() == "q":
                return
        else:
            try:
                input(w("\nEnter: menu ", C_KUNING))
            except (EOFError, KeyboardInterrupt):
                return


def tangkap(fungsi, *args, **kwargs):
    """Jalankan fungsi, tangkap outputnya, tampilkan layar baru."""
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fungsi(*args, **kwargs)
    layar_baru(buf.getvalue())



def buat_dashboard(hasil, top=15):
    """Dashboard web: font sans, rounded card beneran, dibuka di Chrome."""
    import html as html_mod
    kartu = []
    for i, t in enumerate(hasil[:top], 1):
        def pc(x):
            cls = "pos" if x > 0 else "neg" if x < 0 else "neu"
            panah = "▲" if x > 0 else "▼" if x < 0 else "■"
            return f'<span class="{cls}">{panah} {x:+.1f}%</span>'
        rug = t["rug"]
        if rug is not None and rug <= 25:
            status = '<span class="badge aman">✓ VERIFIED</span>'
        elif rug is not None and rug >= 70:
            status = '<span class="badge bahaya">⚠ RISK</span>'
        else:
            status = '<span class="badge waspada">⚠ CHECK</span>'
        total = t["buys1"] + t["sells1"]
        rasio = f"{t['buys1'] / total:.0%}" if total else "?"
        alasan = " · ".join(html_mod.escape(a) for a in t["alasan"])
        bendera = " · ".join(html_mod.escape(b) for b in t["bendera"])
        target = "$" + format(t["harga"] * 1.7, ".8g") if t["harga"] else "?"
        kartu.append(f"""
<article class="card">
  <header>
    <div><span class="rank">#{i}</span>
      <span class="simbol">{html_mod.escape(t['simbol'].upper())}</span></div>
    <span class="badge skor">{grade(t['skor'])}{t['skor']:.0f} ·
      {peluang(t).replace(' relatif', '')}</span>
  </header>
  <div class="harga">${t['harga']:.8g} {pc(t['chg1'])}
    <span class="kecil">1j</span></div>
  <div class="target">Target +70% <b>{target}</b>
    <span class="kecil">{html_mod.escape(t['dex'])}</span></div>
  <div class="grid">
    <div><label>Liquidity</label><b>{fmt_usd(t['liq'])}</b></div>
    <div><label>Volume</label><b>{fmt_usd(t['vol1'])}</b></div>
    <div><label>Market Cap</label><b>{fmt_usd(t['mcap'])}</b></div>
    <div><label>Age</label><b>{fmt_umur(t['umur_jam'])}</b></div>
    <div><label>Buy/Sell</label><b>{t['buys1']}/{t['sells1']}</b></div>
    <div><label>Buy Ratio</label><b>{rasio}</b></div>
  </div>
  <div class="perf">5m {pc(t['chg5'])}&nbsp;&nbsp;1j {pc(t['chg1'])}
    &nbsp;&nbsp;6j {pc(t['chg6'])}</div>
  <div class="aman">{status}
    <span>Rug {rug if rug is not None else '?'}</span>
    <span>Mint {'✓' if t.get('mint_auth') is False else '⚠'}</span>
    <span>Freeze {'✓' if t.get('freeze_auth') is False else '⚠'}</span>
    <span>LP {t['lp_kunci']:.0f}%</span></div>
  {f'<p class="alasan">✓ {alasan}</p>' if alasan else ''}
  {f'<p class="bendera">⚠ {bendera}</p>' if bendera else ''}
  <code>{html_mod.escape(t['mint'])}</code>
</article>""" if t.get("lp_kunci") is not None else f"""
<article class="card">
  <header><div><span class="rank">#{i}</span>
    <span class="simbol">{html_mod.escape(t['simbol'].upper())}</span></div>
    <span class="badge skor">{grade(t['skor'])}{t['skor']:.0f}</span></header>
  <div class="harga">${t['harga']:.8g} {pc(t['chg1'])}</div>
  <code>{html_mod.escape(t['mint'])}</code>
</article>""")
    jam = time.strftime("%H:%M:%S")
    isi = f"""<!DOCTYPE html>
<html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MADINZGOD</title>
<style>
*{{box-sizing:border-box;margin:0}}
body{{background:#080F16;color:#F1F5F9;
  font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
  padding:16px;max-width:720px;margin:auto}}
h1{{font-size:22px;letter-spacing:2px}}
.sub{{color:#94A3B8;font-size:13px;margin:4px 0 16px}}
.card{{background:#101B24;border:1px solid #263746;border-radius:16px;
  padding:16px;margin-bottom:14px}}
header{{display:flex;justify-content:space-between;align-items:center}}
.rank{{color:#36B9FF;font-weight:700;margin-right:8px}}
.simbol{{font-size:20px;font-weight:800;letter-spacing:.5px}}
.badge{{background:#172530;border-radius:999px;padding:4px 10px;
  font-size:12px;font-weight:700}}
.aman{{color:#20E879}} .bahaya{{color:#FF5364}} .waspada{{color:#FFC247}}
.harga{{font-size:26px;font-weight:800;margin-top:10px;
  font-variant-numeric:tabular-nums}}
.harga span{{font-size:15px}}
.target{{color:#94A3B8;margin-top:2px}}
.target b{{color:#20E879}}
.kecil{{color:#94A3B8;font-size:12px}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:10px 16px;
  margin:14px 0}}
.grid label{{display:block;color:#94A3B8;font-size:11px;
  text-transform:uppercase;letter-spacing:1px}}
.grid b{{font-size:16px;font-variant-numeric:tabular-nums}}
.perf{{background:#172530;border-radius:10px;padding:9px 12px;
  font-variant-numeric:tabular-nums}}
.pos{{color:#20E879}} .neg{{color:#FF5364}} .neu{{color:#94A3B8}}
.aman{{display:flex;gap:12px;flex-wrap:wrap;margin-top:12px;
  color:#94A3B8;font-size:13px;align-items:center}}
.alasan{{color:#20E879;font-size:13px;margin-top:10px;line-height:1.5}}
.bendera{{color:#FFC247;font-size:13px;margin-top:8px;line-height:1.5}}
code{{display:block;color:#94A3B8;font-size:11px;margin-top:12px;
  word-break:break-all}}
</style></head><body>
<h1>MADINZGOD</h1>
<p class="sub">Solana Meme Scan · {jam} · {len(hasil)} lolos saring</p>
{''.join(kartu)}
</body></html>"""
    berkas = pathlib.Path(__file__).resolve().parent / "dashboard.html"
    berkas.write_text(isi, encoding="utf-8")
    return berkas


def buka_dashboard(top=15, min_liq=3000):
    hasil = scan(min_liq=min_liq, pakai_rugcheck=False)
    # rugcheck buat yang ditampilkan
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(terapkan_rugcheck, hasil[:top]))
    for t in hasil[:top]:
        gerbang_a(t)
    hasil.sort(key=lambda t: t["skor"], reverse=True)
    berkas = buat_dashboard(hasil, top)
    print(berkas)
    for perintah in (["termux-open", str(berkas)],
                     ["xdg-open", str(berkas)]):
        try:
            subprocess.Popen(perintah,
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            break
        except FileNotFoundError:
            continue
    return 0



def menu():
    while True:
        banner()
        print()
        pilihan = [
            ("1", "Scan sekarang", "15 kandidat teratas"),
            ("2", "Scan token baru", "umur di bawah 6 jam"),
            ("3", "Pantau terus", "scan ulang tiap 60 detik + alert"),
            ("4", "Evaluasi prediksi", "ukur akurasi naik 0/20/50/70%"),
            ("5", "Cek satu token", "tempel alamat mint"),
            ("6", "Dashboard web", "buka di Chrome"),
            ("0", "Keluar", ""),
        ]
        for nomor, judul, ket in pilihan:
            print(f"  {w('[' + nomor + ']', C_CYAN)} "
                  f"{w(judul, C_PUTIH)}"
                  + " " * max(1, 22 - len(judul)) + w(ket, "2"))
        print()
        try:
            jawab = input(w("  Pilih menu: ", C_KUNING)).strip()
        except (EOFError, KeyboardInterrupt):
            pass
            return 0
        if jawab == "0":
            pass
            return 0
        elif jawab == "1":
            tangkap(jalankan_scan)
            continue
        elif jawab == "2":
            tangkap(jalankan_scan, baru=True)
            continue
        elif jawab == "3":
            print("\033[2J\033[H", end="")
            jalankan_scan(watch=60, alert=True)
        elif jawab == "4":
            tangkap(evaluasi)
            continue
        elif jawab == "6":
            print("\033[2J\033[H", end="")
            buka_dashboard()
            continue
        elif jawab == "5":
            mint = input(w("  Alamat mint: ", C_KUNING)).strip()
            if mint:
                tangkap(cek_satu, mint)
            continue
        else:
            print(w("0-5", C_MERAH))
            time.sleep(1)
            continue
        try:
            input(w("\nEnter: menu ", C_ABU))
        except (EOFError, KeyboardInterrupt):
            return 0


def main():
    ap = argparse.ArgumentParser(
        description="Scanner peluang meme coin Solana (Termux, tanpa API key)")
    ap.add_argument("--top", type=int, default=15,
                    help="jumlah ditampilkan (default 15)")
    ap.add_argument("--min-liq", type=float, default=3000,
                    help="likuiditas minimum USD (default 3000)")
    ap.add_argument("--baru", action="store_true",
                    help="fokus token umur < 6 jam")
    ap.add_argument("--watch", type=int, default=0, metavar="DETIK",
                    help="scan ulang tiap N detik (Ctrl+C berhenti)")
    ap.add_argument("--save", metavar="BERKAS",
                    help="simpan hasil ke CSV")
    ap.add_argument("--no-rugcheck", action="store_true",
                    help="lewati cek RugCheck (lebih cepat)")
    ap.add_argument("--alert", action="store_true",
                    help="notifikasi Termux kalau ada skor >= 75 baru")
    ap.add_argument("--web", action="store_true",
                    help="dashboard web, buka di Chrome")
    ap.add_argument("--no-color", action="store_true",
                    help="matikan warna (buat simpan output ke file)")
    ap.add_argument("perintah", nargs="?", help="isi 'cek' buat cek 1 token")
    ap.add_argument("mint", nargs="?", help="alamat mint token")
    args = ap.parse_args()

    global PAKAI_WARNA
    PAKAI_WARNA = not args.no_color and sys.stdout.isatty()

    if args.web:
        return buka_dashboard(top=args.top, min_liq=args.min_liq)
    if args.perintah == "cek":
        if not args.mint:
            print("Pakai: python solscan.py cek <alamat_mint>")
            return 2
        cek_satu(args.mint.strip())
        return 0
    if args.perintah == "evaluasi":
        evaluasi()
        return 0
    if len(sys.argv) == 1:
        return menu()

    return jalankan_scan(top=args.top, min_liq=args.min_liq,
                         baru=args.baru, watch=args.watch,
                         pakai_rugcheck=not args.no_rugcheck,
                         alert=args.alert, save=args.save)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass

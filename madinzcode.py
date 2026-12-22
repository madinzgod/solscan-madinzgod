#!/usr/bin/env python3
"""MADINZCODE - coding agent sendiri di Termux. Otak: SubQ.

export SUBQ_API_KEY="key-lo"
python madinzcode.py
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

API = "https://api.subq.ai/v1/chat/completions"
MODEL = os.environ.get("SUBQ_MODEL", "subq-savant-latest")
AUTO = "--auto" in sys.argv

SISTEM = """Kamu MADINZCODE, coding agent di Termux HP user.
Jawab Bahasa Indonesia, singkat, langsung kerja.

Kamu punya alat. Buat pakai alat, tulis blok persis begini:
```tool
{"alat": "baca", "path": "solscan.py"}
```
Alat yang ada:
- baca: {"alat":"baca","path":"file"} baca isi file
- daftar: {"alat":"daftar","path":"."} daftar isi folder
- cari: {"alat":"cari","pola":"teks","path":"."} cari teks di file
- tulis: {"alat":"tulis","path":"file","isi":"isi lengkap"} buat/timpa file
- edit: {"alat":"edit","path":"file","lama":"teks lama","baru":"teks baru"}
- jalanin: {"alat":"jalanin","perintah":"python solscan.py --top 3"}

Aturan:
- Satu blok tool per balasan, lalu berhenti dan tunggu hasilnya.
- Baca file dulu sebelum edit. Jangan nebak isi file.
- Setelah alat selesai dan tugas beres, jawab teks biasa tanpa blok tool.
- Jangan hapus file, jangan perintah berbahaya.
"""


def warna(teks, kode):
    if sys.stdout.isatty():
        return f"\033[{kode}m{teks}\033[0m"
    return teks


BERKAS_KEY = os.path.expanduser("~/.madinzcode-key")


def baca_key():
    key = os.environ.get("SUBQ_API_KEY", "").strip()
    if key:
        return key
    try:
        with open(BERKAS_KEY) as f:
            key = f.read().strip()
        if key:
            return key
    except OSError:
        pass
    import getpass
    key = getpass.getpass("Tempel API key SubQ (sekali aja): ").strip()
    if key:
        with open(BERKAS_KEY, "w") as f:
            f.write(key)
        os.chmod(BERKAS_KEY, 0o600)
    return key


def tanya_ai(pesan):
    key = baca_key()
    if not key:
        print("API key kosong.")
        return None
    body = json.dumps({"model": MODEL, "messages": pesan}).encode()
    req = urllib.request.Request(
        API, data=body, method="POST",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        print(f"Error {e.code}: {e.read().decode(errors='replace')[:500]}")
        return None
    except Exception as e:
        print(f"Gagal: {e}")
        return None
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        print(json.dumps(data)[:1000])
        return None


def izin(pertanyaan):
    if AUTO:
        return True
    try:
        return input(warna(f"{pertanyaan} [y/n] ", "33")).strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        return False


def jalankan_alat(p):
    alat = p.get("alat", "")
    path = p.get("path", ".")
    try:
        if alat == "baca":
            with open(path, encoding="utf-8", errors="replace") as f:
                isi = f.read()
            return isi[:20000] + ("\n...[dipotong]" if len(isi) > 20000 else "")
        if alat == "daftar":
            return "\n".join(sorted(os.listdir(path))) or "(kosong)"
        if alat == "cari":
            hasil = []
            for akar, dirs, files in os.walk(path):
                dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
                for nama in files:
                    fp = os.path.join(akar, nama)
                    try:
                        with open(fp, encoding="utf-8", errors="ignore") as f:
                            for n, baris in enumerate(f, 1):
                                if p.get("pola", "") in baris:
                                    hasil.append(f"{fp}:{n}: {baris.strip()[:160]}")
                    except OSError:
                        pass
                    if len(hasil) >= 50:
                        return "\n".join(hasil)
            return "\n".join(hasil) or "(tidak ketemu)"
        if alat == "tulis":
            if not izin(f"Tulis {path}?"):
                return "Ditolak user."
            folder = os.path.dirname(path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(p.get("isi", ""))
            return f"{path} ditulis ({len(p.get('isi', ''))} huruf)."
        if alat == "edit":
            with open(path, encoding="utf-8") as f:
                isi = f.read()
            if p.get("lama", "") not in isi:
                return "Teks lama tidak ketemu di file."
            if not izin(f"Edit {path}?"):
                return "Ditolak user."
            with open(path, "w", encoding="utf-8") as f:
                f.write(isi.replace(p["lama"], p.get("baru", ""), 1))
            return f"{path} diedit."
        if alat == "jalanin":
            perintah = p.get("perintah", "")
            if not izin(f"Jalanin: {perintah} ?"):
                return "Ditolak user."
            r = subprocess.run(perintah, shell=True, capture_output=True,
                               text=True, timeout=120)
            keluar = (r.stdout + r.stderr)[:8000]
            return f"exit {r.returncode}\n{keluar}"
        return f"Alat tidak dikenal: {alat}"
    except Exception as e:
        return f"Error alat: {e}"


def ambil_tool(teks):
    m = re.search(r"```tool\s*(\{.*?\})\s*```", teks, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return None


def banner():
    print(warna("MADINZCODE", "1;36"))
    print(warna(f"model {MODEL} · folder {os.getcwd()}", "37"))
    print(warna("/keluar  /baru  /auto", "37"))


def main():
    global AUTO
    banner()
    pesan = [{"role": "system", "content": SISTEM}]
    while True:
        try:
            teks = input(warna("\nLo: ", "1;37")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not teks:
            continue
        if teks in ("/keluar", "/exit"):
            return
        if teks == "/baru":
            pesan = [{"role": "system", "content": SISTEM}]
            print("Percakapan baru.")
            continue
        if teks == "/auto":
            AUTO = not AUTO
            print(f"Auto-izin: {'ON' if AUTO else 'OFF'}")
            continue
        pesan.append({"role": "user", "content": teks})
        for _ in range(15):
            jawab = tanya_ai(pesan)
            if not jawab:
                break
            pesan.append({"role": "assistant", "content": jawab})
            tool = ambil_tool(jawab)
            if not tool:
                print(warna("\nMadinz: ", "1;32") + jawab)
                break
            bersih = re.sub(r"```tool\s*\{.*?\}\s*```", "", jawab,
                            flags=re.S).strip()
            if bersih:
                print(warna("\nMadinz: ", "1;32") + bersih)
            print(warna(f"[{tool.get('alat')}] "
                        f"{tool.get('path') or tool.get('perintah') or ''}",
                        "36"))
            hasil = jalankan_alat(tool)
            print(warna(hasil[:600], "37"))
            pesan.append({"role": "user",
                          "content": f"Hasil alat:\n{hasil}"})
        else:
            print("Batas 15 langkah alat tercapai.")


if __name__ == "__main__":
    main()

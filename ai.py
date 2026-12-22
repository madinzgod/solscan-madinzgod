#!/usr/bin/env python3
"""Chat AI SubQ di Termux.

1. export SUBQ_API_KEY="key-lo"
2. python ai.py
Keluar: ketik /keluar
"""
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://api.subq.ai/v1/chat/completions"
MODEL = os.environ.get("SUBQ_MODEL", "subq-savant-latest")


def tanya(pesan):
    key = os.environ.get("SUBQ_API_KEY", "").strip()
    if not key:
        print('SUBQ_API_KEY belum diset.')
        print('export SUBQ_API_KEY="key-lo"')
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


def main():
    pesan = [{"role": "system",
              "content": "Jawab dalam Bahasa Indonesia, singkat dan jelas."}]
    if len(sys.argv) > 1:
        pesan.append({"role": "user", "content": " ".join(sys.argv[1:])})
        jawab = tanya(pesan)
        if jawab:
            print(jawab)
        return
    print("MADINZGOD AI")
    while True:
        try:
            teks = input("\nLo: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not teks:
            continue
        if teks in ("/keluar", "/exit", "keluar"):
            return
        pesan.append({"role": "user", "content": teks})
        jawab = tanya(pesan)
        if jawab:
            pesan.append({"role": "assistant", "content": jawab})
            print(f"\nAI: {jawab}")


if __name__ == "__main__":
    main()

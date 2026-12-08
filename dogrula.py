"""Yayından önce bülteni denetler. Kullanım: python dogrula.py docs/aksam.json"""
import json
import re
import sys
from urllib.parse import urlparse

BOLGELER = ["turkiye", "dunya"]
KATEGORILER = ["son-dakika", "gundem", "politika", "spor", "ekonomi"]
SLOTLAR = ["sabah", "ogle", "aksam"]
EN_UZUN = 100


def denetle(b):
    hata, uyari = [], []
    if b.get("schemaVersion") != 1:
        hata.append("schemaVersion 1 olmalı")
    e = b.get("edition", {})
    for alan in ["id", "date", "slot", "generatedAt", "publishedAt"]:
        if not e.get(alan):
            hata.append(f"edition.{alan} eksik")
    if e.get("slot") not in SLOTLAR:
        hata.append("slot geçersiz")
    if [r.get("id") for r in b.get("regions", [])] != BOLGELER:
        hata.append("bölgeler turkiye, dunya olmalı")
    idler = set()
    for r in b.get("regions", []):
        if not r.get("title"):
            hata.append("bölge başlığı eksik")
        for s in r.get("sections", []):
            if s.get("id") not in KATEGORILER or not s.get("title"):
                hata.append(f"kategori geçersiz: {s.get('id')}")
            for m in s.get("items", []):
                ad = m.get("id")
                if not ad or ad in idler:
                    hata.append(f"id eksik veya yinelenen: {ad}")
                idler.add(ad)
                metin = m.get("text", "")
                if not metin or len(metin) > EN_UZUN:
                    hata.append(f"{ad}: metin boş veya {EN_UZUN} karakterden uzun")
                if m.get("unverified"):
                    hata.append(f"{ad}: doğrulanmamış haber yayınlanmaz")
                saat = m.get("time")
                if saat is not None and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(saat)):
                    hata.append(f"{ad}: time SS:DD biçiminde olmalı")
                if not m.get("sources"):
                    hata.append(f"{ad}: kaynak yok")
                for k in m.get("sources", []):
                    url = urlparse(k.get("url", ""))
                    if url.scheme != "https" or not k.get("title"):
                        hata.append(f"{ad}: kaynak adı veya https adresi eksik")
                    elif not any(c.isdigit() for c in url.path):
                        uyari.append(f"{ad}: link haber sayfası değil gibi: {k['url']}")
    if not idler:
        hata.append("bülten boş")
    return hata, uyari


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as dosya:
        hatalar, uyarilar = denetle(json.load(dosya))
    for u in uyarilar:
        print("UYARI", u)
    for h in hatalar:
        print("HATA", h)
    print("Geçti" if not hatalar else "Yayınlanamaz")
    sys.exit(1 if hatalar else 0)

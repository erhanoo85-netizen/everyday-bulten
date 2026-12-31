"""Yayından önce bülteni denetler.

Kullanım:
  python dogrula.py docs/aksam.json            denetler
  python dogrula.py --temizle docs/aksam.json  kurala uymayan maddeleri siler, sonra denetler
"""
import json
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

BOLGELER = ["turkiye", "dunya"]
KATEGORILER = ["son-dakika", "gundem", "politika", "spor", "ekonomi", "bilim-teknoloji", "kultur-sanat", "yabanci-basin", "tarihte-bugun", "gunun-kosesi"]
SLOTLAR = ["sabah", "ogle", "aksam"]
EN_UZUN = 100
OZET_EN_UZUN = 600  # kural 550; biraz pay
OZETSIZ = {"tarihte-bugun", "gunun-kosesi"}
EN_ESKI = timedelta(hours=72)
SON_DAKIKA_SAAT = 6      # "son-dakika" yalnızca bu kadar saat içindeki haberi taşır
KATEGORI_TAVANI = 12     # bölge başına kategori başına en fazla madde (görevin önem sırasıyla ilk sıradakiler kalır)
# Yalnızca yeni haber: bu kadar saatten eski (saati belli) madde yayından düşer.
# Sabah (10:00'dan önce) ve gece (22:00'den sonra) yayınları haber az olduğu için pencereyi iki katına çıkarır (en çok 24 saat).
PENCERE_SAAT = {"son-dakika": 4, "gundem": 4, "politika": 4, "ekonomi": 4, "spor": 12,
                "bilim-teknoloji": 24, "kultur-sanat": 24, "yabanci-basin": 12}

KAYNAKLAR = ["aa.com.tr", "dha.com.tr", "hurriyet.com.tr", "ntv.com.tr", "haberturk.com", "sozcu.com.tr",
             "cumhuriyet.com.tr", "aljazeera.com", "euronews.com",  # France 24 sayfaları 403 verdiği için çıkarıldı
             # Yabancı basın (Dünya bölümü; haber kendi cümlemizle Türkçe özetlenir)
             "bbc.com", "bbc.co.uk", "dw.com", "theguardian.com", "npr.org",
             # Tarihte bugün kaynakları (eski olay; sayfa tarihi aranmaz)
             "wikipedia.org", "history.com", "nasa.gov", "tbmm.gov.tr", "un.org",
             # Açık erişimli araştırma kaynakları (bilim-teknoloji; yayın tarihi kontrolü normal)
             "plos.org", "elifesciences.org", "nih.gov", "nature.com",
             # Günün köşesi: söz, rakam, kelime
             "wikiquote.org", "tuik.gov.tr", "esa.int", "sozluk.gov.tr"]
TARIH_KAYNAKLARI = {"wikipedia.org", "history.com", "nasa.gov", "tbmm.gov.tr", "un.org",
                    "wikiquote.org", "tuik.gov.tr", "esa.int", "sozluk.gov.tr"}
# Günün köşesinde resmî kurum tek başına yeter (TDK sözlüğü, TÜİK, NASA, ESA, BM).
TEK_YETER_KOSE = {"sozluk.gov.tr", "tuik.gov.tr", "nasa.gov", "esa.int", "un.org"}
TAVAN = {"tarihte-bugun": 3, "gunun-kosesi": 3, "yabanci-basin": 8}
# "Yabancı basından" köşesi (yalnızca Türkiye bölgesi): kaynakların hepsi yabancı basın.
YABANCI_BASIN = {"bbc.com", "bbc.co.uk", "dw.com", "theguardian.com", "npr.org", "aljazeera.com", "euronews.com"}
TARIH_TAVANI = 3          # tarihte-bugun bölge başına en fazla bu kadar madde
AJANSLAR = {"aa.com.tr", "dha.com.tr"}
AA_PAYI_EN_COK = 0.40   # yalnızca AA'ya dayanan haberin bültendeki en yüksek payı (uyarı)
# Sabit listedeki büyük yayınlar: hassas olmayan, kesinleşmiş olayda tek başına yeter.
BUYUK_YAYIN = AJANSLAR | {"hurriyet.com.tr", "ntv.com.tr", "haberturk.com", "sozcu.com.tr", "cumhuriyet.com.tr",
                          "aljazeera.com", "euronews.com", "bbc.com", "bbc.co.uk", "dw.com",
                          "theguardian.com", "npr.org"}
SOYLENTI_KATEGORI = {"spor", "kultur-sanat"}  # spor transferi; kültür-sanatta magazin (yalnızca mesleki)
OZEL_HAYAT = re.compile(r"(ilişki|aşk|sevgili|boşan|hamile|evlen|nişan|aldat|bebek bekle)", re.I)
# Hassas haberin özeti bu ibarelerden biriyle biter (dayanılan açıklama ya da kesin karar olmadığı).
HASSAS_IBARE = re.compile(r"(açıklamasına dayan|kesinleşmiş (bir )?(yargı )?karar (yok|bulunmu))", re.I)
# Ölüm, suç isnadı ve sağlık: iki ayrı kaynak ya da cümlede açıklamayı yapan belli olmalı.
HASSAS = re.compile(r"(\böldü\b|öldürül|öldürd|öldüren|cinayet|katled|\bkatil\b|bıçakla|bıçaklı|silahla vur|"
                    r"vurularak|kurşunla|cesed|ceset|hayatını kaybet|yaşamını yitir|can verdi|vefat|intihar|"
                    r"gözaltı|tutuklan|tutuklu|soruşturma|iddianame|suçlan|şüpheli|yakalandı|operasyonda yakalan|"
                    r"taciz|tecavüz|istismar|darp|yaraladı|hastaneye|ameliyat|yoğun bakım|hastalığı)", re.I)
ACIKLAYAN = re.compile(r"(bakan|başsavcı|savcılı|mahkeme|valili|kaymakam|emniyet|jandarma|afad|başkanlığı|"
                       r"sözcüsü|ailesi|hastane(si)?:|kulüb|federasyon|tff|açıkladı|duyurdu|bildirdi)", re.I)
BELIRSIZ = re.compile(r"(iddia edil|öne sürül|söylenti|kulis|olduğu konuşuluyor)", re.I)


def alan(url):
    ad = (urlparse(url).hostname or "").lower()
    return next((k for k in KAYNAKLAR if ad == k or ad.endswith("." + k)), None)


INGILIZCE = re.compile(r"\b(the|and|of|to|in|is|are|was|were|has|have|for|with|that|on|at|by|from|says|after|over|as|its|his|her|their|will|says)\b", re.I)


def ingilizce_mi(metin):
    """Madde Türkçe olmalı; İngilizce görünen metin yayınlanmaz."""
    kelimeler = re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü']+", metin)
    if len(kelimeler) < 4:
        return False
    ing = len(INGILIZCE.findall(metin))
    turkce_harf = bool(re.search(r"[çğıöşüÇĞİÖŞÜ]", metin))
    return ing >= 3 or (ing >= 2 and not turkce_harf)


def kural_hatalari(m, kategori):
    """Ağ gerektirmeyen içerik kuralları."""
    hata = []
    metin = m.get("text", "")
    if ingilizce_mi(metin):
        hata.append("metin Türkçe değil (İngilizce görünüyor)")
    alanlar = set()
    for k in m.get("sources", []):
        a = alan(k.get("url", ""))
        if not a:
            hata.append(f"sabit kaynak listesinde olmayan adres: {k.get('url')}")
        else:
            alanlar.add(a)
    if kategori == "yabanci-basin" and (not alanlar or not alanlar <= YABANCI_BASIN):
        hata.append("yabancı basın köşesinde yalnızca yabancı basın kaynağı olur")
    soylenti = metin.startswith("Söylenti:")
    if soylenti:
        if kategori not in SOYLENTI_KATEGORI:
            hata.append("söylenti yalnızca spor ve kültür-sanat (magazin) bölümünde olabilir")
        if HASSAS.search(metin):
            hata.append("söylentide sağlık ve suç konusu olmaz")
        if OZEL_HAYAT.search(metin):
            hata.append("söylentide özel hayat olmaz")
    else:
        if BELIRSIZ.search(metin):
            hata.append("kesinleşmemiş ifade (iddia, öne sürülen, söylenti)")
        resmi = BUYUK_YAYIN | (TEK_YETER_KOSE if kategori == "gunun-kosesi" else set())
        if len(alanlar) < 2 and not alanlar & resmi:
            hata.append("tek kaynak büyük yayın listesinde değil; ikinci bir kaynak gerekli")
        if HASSAS.search(metin) and len(alanlar) < 2 and not ACIKLAYAN.search(metin):
            hata.append("hassas haber: iki kaynak ya da açıklamayı yapan gerekli")
    return hata


# Özetin başlığa eklediği bilgi: başlıkta ve kaynak adlarında olmayan içerik kelimesi kökleri.
OZET_EN_AZ_YENI = 4
_DOLGU = set("""ve ile bir bu şu da de için olarak olan oldu göre ise ki gibi daha en çok yeni yıl yılı
yılında tarafından üzerine bildirildi bildirdi açıkladı duyurdu açıklandı belirtti ifade etti yaptı
yapıldı edildi etti verdi aktardı haber habere haberine""".split())


def _kokler(metin):
    metin = metin.replace("İ", "i").replace("I", "ı").lower()
    kokler = set()
    for k in re.findall(r"[0-9a-zçğıöşüâîû,.']+", metin):
        k = k.split("'")[0].strip(".,")
        if len(k) < 3 or k in _DOLGU:
            continue
        kokler.add(k if k[0].isdigit() else k[:5])
    return kokler


def ozet_yeni_bilgi(m):
    """Özette başlıkta olmayan kaç içerik kökü var (kaynak adları sayılmaz)."""
    kaynak = set()
    for k in m.get("sources", []):
        kaynak |= _kokler(k.get("title", ""))
    return len(_kokler(m.get("summary", "")) - _kokler(m.get("text", "")) - kaynak)


def ozet_temizle(m, kategori):
    """Kurala uymayan özeti siler (madde kalır). Silindiyse nedeni döner."""
    ozet = m.get("summary")
    if ozet is None:
        return None
    neden = None
    if not isinstance(ozet, str) or not ozet.strip():
        neden = "boş"
    elif len(ozet) > OZET_EN_UZUN:
        neden = f"{OZET_EN_UZUN} karakterden uzun"
    elif kategori in OZETSIZ:
        neden = "bu kategoride özet yok"
    elif (HASSAS.search(m.get("text", "")) or HASSAS.search(ozet)) and not HASSAS_IBARE.search(ozet):
        neden = "hassas haberin özeti dayanılan açıklamayı ya da kesin karar olmadığını söylemeli"
    elif m.get("text", "").lower().startswith("söylenti"):
        neden = "söylentide özet yok"
    elif ingilizce_mi(ozet):
        neden = "Türkçe değil"
    if neden:
        del m["summary"]
    return neden


def tdk_hatasi(url):
    """TDK sözlük sayfası betikle açılır; kelime, TDK'nın kendi veri servisinden doğrulanır."""
    kelime = urllib.parse.unquote(urlparse(url).path.rstrip("/").split("/")[-1])
    if not kelime or "/kelime/" not in urlparse(url).path:
        return "TDK bağlantısı https://sozluk.gov.tr/kelime/<kelime> biçiminde olmalı"
    adres = "https://sozluk.gov.tr/gts?ara=" + urllib.parse.quote(kelime)
    try:
        with urllib.request.urlopen(urllib.request.Request(adres, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as c:
            veri = json.loads(c.read(500_000).decode("utf-8", "ignore"))
    except Exception as e:
        return f"TDK doğrulaması yapılamadı ({e})"
    if not isinstance(veri, list) or not veri:
        return f"TDK sözlüğünde '{kelime}' bulunamadı"
    return None


def sayfa_hatasi(url, simdi=None):
    """Kaynak sayfası açılıp okunamıyorsa ya da eskiyse nedenini döndürür."""
    if alan(url) == "sozluk.gov.tr":
        return tdk_hatasi(url)
    istek = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; bulten-denetim)",
                                                 "Accept-Language": "tr,en"})
    for deneme in (1, 2):
        try:
            with urllib.request.urlopen(istek, timeout=20) as cevap:
                sayfa = cevap.read(3_000_000).decode("utf-8", "ignore")
            break
        except Exception as e:
            if deneme == 2:
                return f"sayfa açılmadı ({e})"
    metin = re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>|<[^>]+>", " ", sayfa)
    if len(" ".join(metin.split())) < 600:
        return "sayfada okunabilir metin yok"
    if alan(url) in TARIH_KAYNAKLARI:
        return None  # tarihî kaynakta yayın tarihi aranmaz
    tarih = re.search(r'(?:article:published_time"\s+content=|"datePublished"\s*:\s*)"([^"]+)"', sayfa)
    if tarih:
        try:
            an = datetime.fromisoformat(tarih.group(1).strip().replace("Z", "+00:00"))
            if an.tzinfo is None:
                an = an.replace(tzinfo=timezone(timedelta(hours=3)))
            if (simdi or datetime.now(timezone.utc)) - an > EN_ESKI:
                return f"haber eski ({an:%d.%m.%Y})"
        except ValueError:
            pass
    return None


def _link(url):
    return url.split("#")[0].rstrip("/").lower()


def onceki_linkler(yol, b):
    """Bu bültenden hemen önce yayınlanan başka sürümün (en çok 20 saat önce) kaynak linkleri.

    Öğle sabahla, akşam öğleyle, sabah dünkü akşamla karşılaştırılır. Aynı sürümün
    gün içindeki güncellemeleri (11-14-17, 20-23) birbirinin üzerine yazdığı için sayılmaz.
    """
    import os
    try:
        ben = datetime.fromisoformat(b["edition"]["publishedAt"])
    except (KeyError, ValueError):
        return set()
    klasor = os.path.dirname(os.path.abspath(yol))
    aday = None
    for slot in SLOTLAR:
        p = os.path.join(klasor, f"{slot}.json")
        if not os.path.exists(p) or os.path.abspath(p) == os.path.abspath(yol):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                o = json.load(f)
            an = datetime.fromisoformat(o["edition"]["publishedAt"])
        except (OSError, ValueError, KeyError):
            continue
        if an < ben and ben - an <= timedelta(hours=20) and (aday is None or an > aday[0]):
            aday = (an, o)
    if not aday:
        return set()
    return {_link(k.get("url", "")) for r in aday[1].get("regions", []) for s in r.get("sections", [])
            if s.get("id") not in OZETSIZ for m in s.get("items", []) for k in m.get("sources", [])}


def sorunlu_maddeler(b, ag=True, onceki=frozenset()):
    """{madde id: [nedenler]}"""
    maddeler = [(m, s.get("id")) for r in b.get("regions", []) for s in r.get("sections", []) for m in s.get("items", [])]
    sayfalar = {}
    if ag:
        adresler = sorted({k.get("url", "") for m, _ in maddeler for k in m.get("sources", []) if alan(k.get("url", ""))})
        with ThreadPoolExecutor(8) as havuz:
            sayfalar = dict(zip(adresler, havuz.map(sayfa_hatasi, adresler)))
    sorunlu, metinler = {}, set()
    for m, kategori in maddeler:
        # Okunamayan kaynak maddeden düşülür; kurallar kalan kaynaklarla uygulanır.
        kalan = [k for k in m.get("sources", []) if not sayfalar.get(k.get("url", ""))]
        nedenler = []
        if not kalan:
            nedenler = [f"{u}: {h}" for u, h in ((k.get("url"), sayfalar.get(k.get("url"))) for k in m.get("sources", [])) if h]
        nedenler += kural_hatalari({**m, "sources": kalan}, kategori)
        metin = " ".join(m.get("text", "").lower().split())
        if (kategori, metin) in metinler:
            nedenler.append("yinelenen madde")
        metinler.add((kategori, metin))
        if not m.get("text") or len(m.get("text", "")) > EN_UZUN:
            nedenler.append(f"metin boş veya {EN_UZUN} karakterden uzun")
        if m.get("unverified"):
            nedenler.append("doğrulanmamış haber yayınlanmaz")
        if kategori not in OZETSIZ and any(_link(k.get("url", "")) in onceki for k in m.get("sources", [])):
            nedenler.append("önceki sürümde yayınlandı (tekrar)")
        if nedenler:
            sorunlu[m.get("id")] = nedenler
        else:
            m["sources"] = kalan
            ozet_neden = ozet_temizle(m, kategori)
            if ozet_neden:
                print("ÖZET SİLİNDİ", m.get("id"), "-", ozet_neden)
    return sorunlu


def yas_dakika(m, yayin):
    """Haberin yayın anına göre yaşı (dakika); saat yoksa None."""
    saat = m.get("time")
    if not saat or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(saat)):
        return None
    fark = (yayin.hour * 60 + yayin.minute - int(saat[:2]) * 60 - int(saat[3:])) % 1440
    return 0 if fark > 1380 else fark  # yayından biraz sonraki saat: saat farkı sayılır


def temizle(b, sorunlu):
    try:
        yayin = datetime.fromisoformat(b["edition"]["publishedAt"])
    except (KeyError, ValueError):
        yayin = None
    for r in b.get("regions", []):
        bolumler = {s.get("id"): s for s in r.get("sections", [])}
        for s in list(bolumler.values()):
            s["items"] = [m for m in s.get("items", []) if m.get("id") not in sorunlu]
            for m in s["items"]:
                # Uygulama ilk kaynağı gösterir: AA dışı kaynak varsa öne alınır (çeşitlilik).
                m["sources"] = sorted(m.get("sources", []), key=lambda k: alan(k.get("url", "")) == "aa.com.tr")
        if yayin and "son-dakika" in bolumler:
            # Eskiyen son dakika haberi silinmez, Gündem'e taşınır.
            sd = bolumler["son-dakika"]
            eski = [m for m in sd["items"] if (yas_dakika(m, yayin) or 0) > SON_DAKIKA_SAAT * 60]
            if eski:
                sd["items"] = [m for m in sd["items"] if m not in eski]
                bolumler.setdefault("gundem", {"id": "gundem", "title": "Gündem", "items": []})["items"] += eski
        for k, s in bolumler.items():
            if yayin:  # eski haberi at
                pencere = PENCERE_SAAT.get(k, 24) * (2 if yayin.hour < 10 or yayin.hour >= 22 else 1)
                s["items"] = [m for m in s["items"] if (yas_dakika(m, yayin) or 0) <= min(pencere, 24) * 60]
            # Sıra görevin verdiği önem sırasıdır (en popüler üstte); betik sıralamaz.
            s["items"] = s["items"][:TAVAN.get(k, KATEGORI_TAVANI)]
        r["sections"] = [bolumler[k] for k in KATEGORILER if k in bolumler and bolumler[k]["items"]]


def denetle(b):
    hata, uyari = [], []
    if b.get("schemaVersion") != 1:
        hata.append("schemaVersion 1 olmalı")
    e = b.get("edition", {})
    for ad_ in ["id", "date", "slot", "generatedAt", "publishedAt"]:
        if not e.get(ad_):
            hata.append(f"edition.{ad_} eksik")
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
            if s.get("id") == "yabanci-basin" and r.get("id") != "turkiye":
                hata.append("yabancı basın köşesi yalnızca Türkiye bölgesinde olur")
            for m in s.get("items", []):
                ad = m.get("id")
                if not ad or ad in idler:
                    hata.append(f"id eksik veya yinelenen: {ad}")
                idler.add(ad)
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
                if (s.get("id") not in OZETSIZ and not m.get("summary") and not HASSAS.search(m.get("text", ""))
                        and not m.get("text", "").lower().startswith("söylenti")):
                    uyari.append(f"{ad}: özet yok")
                elif m.get("summary") and ozet_yeni_bilgi(m) < OZET_EN_AZ_YENI:
                    # Silinmez: özet kalır, görev bu uyarıyı kaynağı okuyup özeti genişleterek giderir.
                    uyari.append(f"{ad}: özet başlığı tekrarlıyor, kaynaktan ayrıntı ekleyerek genişlet")
    haberler = [m for r in b.get("regions", []) for s in r.get("sections", []) if s.get("id") not in OZETSIZ
                for m in s.get("items", [])]
    yalniz_aa = [m for m in haberler if {alan(k.get("url", "")) for k in m.get("sources", [])} == {"aa.com.tr"}]
    if haberler:
        pay = len(yalniz_aa) / len(haberler)
        print(f"KAYNAK yalnızca AA: {len(yalniz_aa)}/{len(haberler)} (%{pay * 100:.0f})")
        if pay > AA_PAYI_EN_COK:
            uyari.append(f"yalnızca AA'ya dayanan haber %{pay * 100:.0f}; en çok %{AA_PAYI_EN_COK * 100:.0f} olmalı. "
                         "Bu haberlere başka sitelerden ikinci kaynak ekle ya da diğer sitelerin haberlerini seç")
    if not idler:
        hata.append("bülten boş")
    return hata, uyari


if __name__ == "__main__":
    yol = sys.argv[-1]
    with open(yol, encoding="utf-8") as dosya:
        bulten = json.load(dosya)
    sorunlu = sorunlu_maddeler(bulten, ag="--baglantisiz" not in sys.argv, onceki=onceki_linkler(yol, bulten))
    for ad, nedenler in sorunlu.items():
        print("SİLİNDİ" if "--temizle" in sys.argv else "HATA", ad, "-", "; ".join(nedenler))
    if "--temizle" in sys.argv:
        temizle(bulten, sorunlu)
        with open(yol, "w", encoding="utf-8") as dosya:
            json.dump(bulten, dosya, ensure_ascii=False, indent=2)
        sorunlu = {}
    hatalar, uyarilar = denetle(bulten)
    for u in uyarilar:
        print("UYARI", u)
    for h in hatalar:
        print("HATA", h)
    gecti = not hatalar and not sorunlu
    print("Geçti" if gecti else "Yayınlanamaz")
    sys.exit(0 if gecti else 1)

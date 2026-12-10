"""
Firo islemi (cuzdan bazli) + DEFTER sistemi
- Bot her EVM cekilisine katilirken cuzdani KENDISI secer ve deftere yazar:
  "bu hesap, bu cekilise, su cuzdanla girdi".
- kazanan.py yeni bir kazanc gorunce deftere bakar; o cuzdanin o projeden kazandigini
  kaydeder (mailde ve kazanclar.txt'de cuzdanin son 4 hanesi yazar).
- Bir cuzdan bir projeden herhangi bir WL kazandiysa (GTD, FCFS, ne olursa) o hesap o
  projenin yeni cekilislerine o cuzdanla DEGIL, diger cuzdanlarla katilir. Ayni projenin
  cekilislerinde en az kullanilmis cuzdan secilir (girisler cuzdanlara dagilir).
- Hesabin butun cuzdanlari o projeden kazandiysa o hesap atlanir.
- Cuzdan listesi GitHub secret'i CUZDANLAR'dan gelir. Dosyalarda adresin kendisi degil,
  sadece kisa ozeti (hash) ve son 4 hanesi tutulur.
- Proje; Alphabot projectId'si VEYA X (Twitter) kullanici adiyla taninir.
- Sadece EVM cekilislerinde calisir (Solana, Bitcoin vb. cekilislere karismaz).

GERI ALMAK ICIN: asagidaki DEFTER_ACIK = True satirini DEFTER_ACIK = False yap.
Bot o zaman cuzdan secmez, deftere yazmaz; Alphabot'un kendi Auto-rotate'i calisir.
"""
import atexit
import glob
import hashlib
import json
import os
import re
import sys
import time

DEFTER_ACIK = True

DOSYA = "kazanilan_projeler.json"
DEFTER_DOSYA = {  # hangi bot hangi deftere yazar (ayri dosyalar: kayitlar cakismasin)
    "alphabot_bildirim.py": "defter_kisa.json",
    "katilim.py": "defter_link.json",
    "gunluk.py": "defter_gunluk.json",
    "kanal.py": "defter_kanal.json",
}
DEFTER_GUN = 30  # bu kadar gunden eski kayitlar silinir
EVM_DISI = {"SOL", "SOLANA", "BTC", "BITCOIN", "ORDINALS", "ORDINAL", "SUI", "APT", "APTOS",
            "TON", "TRX", "TRON", "ADA", "CARDANO", "NEAR", "SEI", "INJ", "XRP", "DOGE", "STX"}

SECIM = {}          # (hesap, slug) -> bu kayit icin secilen adres
_yeni = {}          # bu calismada deftere yazilacaklar: {hesap: {slug: kayit}}
_silinecek = set()  # (hesap, slug): kayit yapilmadi (zaten katilmisti vb.)
_veri = None
_defter = None


def x_kullanici(url):
    url = str(url or "").strip()
    if not url:
        return ""
    return url.rstrip("/").split("?")[0].split("/")[-1].lstrip("@").lower()


def garanti_mi(isim):
    n = str(isim or "").lower()
    return ("gtd" in n or "guaranteed" in n) and "fcfs" not in n


def ozet(adres):
    return hashlib.sha256(str(adres).strip().lower().encode()).hexdigest()[:16]


def son4(adres):
    return str(adres or "")[-4:].upper()


def kisa(adres):
    a = str(adres or "")
    return "…" + a[-4:] if len(a) > 6 else a


def yukle():
    try:
        with open(DOSYA) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def cuzdanlar():
    """{hesap: [adres, ...]} - CUZDANLAR secret'indan (bosluk / satir sonu onemsiz)."""
    metin = re.sub(r"\s+", "", os.environ.get("CUZDANLAR", ""))
    sonuc = {}
    adlar = list(re.finditer(r"(Chrome|Edge|Firefox|Brave)=", metin, re.IGNORECASE))
    for i, m in enumerate(adlar):
        son = adlar[i + 1].start() if i + 1 < len(adlar) else len(metin)
        adresler = re.findall(r"0x[0-9a-fA-F]{40}", metin[m.end():son])
        if adresler:
            sonuc[m.group(1).capitalize()] = adresler
    return sonuc


CUZDANLAR = cuzdanlar()


def proje_anahtarlari(r):
    anahtarlar = []
    pid = str(r.get("projectId") or "")
    if pid:
        anahtarlar.append("p:" + pid)
    x = x_kullanici(r.get("twitterUrl"))
    if x:
        anahtarlar.append("x:" + x)
    return anahtarlar


def kazanan_ozetler(veri, hesap, r):
    d = ((veri or {}).get("_cuzdan") or {}).get(hesap) or {}
    s = set()
    for k in proje_anahtarlari(r):
        s.update(d.get(k, []))
    return s


# ---------------- Defter ----------------
def defter_hepsi():
    """Butun defter dosyalari birlesik: {hesap: {slug: kayit}}"""
    global _defter
    if _defter is None:
        _defter = {}
        for yol in sorted(glob.glob("defter_*.json")):
            try:
                with open(yol) as f:
                    d = json.load(f)
            except (OSError, json.JSONDecodeError):
                continue
            for h, kayitlar in d.items():
                if isinstance(kayitlar, dict):
                    _defter.setdefault(h, {}).update(kayitlar)
    return _defter


def defter_bul(hesap, slug):
    return (defter_hepsi().get(hesap) or {}).get(slug)


def defter_sil(hesap, slug):
    """Kayit olmadiysa (zaten katilmisti, hata vb.) deftere yazilan secimi geri al."""
    if (_yeni.get(hesap) or {}).pop(slug, None) is not None:
        _silinecek.add((hesap, slug))


def _kullanim(hesap, anahtarlar):
    """Bu projede hangi cuzdan kac kez kullanildi (defter + bu calisma)."""
    sayac = {}
    for kayitlar in (defter_hepsi().get(hesap) or {}, _yeni.get(hesap) or {}):
        for k in kayitlar.values():
            if set(k.get("p") or []) & set(anahtarlar):
                sayac[k.get("o")] = sayac.get(k.get("o"), 0) + 1
    return sayac


def _defteri_kaydet():
    dosya = DEFTER_DOSYA.get(os.path.basename(sys.argv[0] or ""))
    if not dosya:
        return
    try:
        with open(dosya) as f:
            d = json.load(f)
    except (OSError, json.JSONDecodeError):
        d = {}
    for h, kayitlar in _yeni.items():
        d.setdefault(h, {}).update(kayitlar)
    for h, s in _silinecek:
        if (h, s) not in {(hh, ss) for hh, kk in _yeni.items() for ss in kk}:
            (d.get(h) or {}).pop(s, None)
    sinir = time.time() - DEFTER_GUN * 86400
    for h in list(d):
        d[h] = {s: k for s, k in d[h].items() if k.get("t", 0) >= sinir}
    with open(dosya, "w") as f:
        json.dump(d, f, indent=0, sort_keys=True)


atexit.register(_defteri_kaydet)


# ---------------- Karar ----------------
def atla_mi(veri, hesap, r):
    """r: cekilis verisi. True = bu hesap bu cekilise girmesin.
    Girecekse kullanilacak cuzdani SECIM'e yazar ve False dondurur."""
    global _veri
    if not r or not DEFTER_ACIK:
        return False
    if not veri:
        if _veri is None:
            _veri = yukle()
        veri = _veri
    if str(r.get("blockchain") or "ETH").upper() in EVM_DISI:
        return False
    liste = CUZDANLAR.get(hesap) or []
    slug = r.get("slug")
    if not liste or not slug:
        return False  # cuzdan listesi yok: Alphabot'un kendi secimi
    if (hesap, slug) in SECIM:
        return False  # tekrar denemelerde ayni cuzdan
    kazanan = kazanan_ozetler(veri, hesap, r)
    bos = [a for a in liste if ozet(a) not in kazanan]
    if not bos:
        print(f"[firo] {hesap} {slug}: butun cuzdanlar bu projeden kazanmis, atlaniyor")
        return True
    anahtarlar = proje_anahtarlari(r) or ["s:" + slug]
    sayac = _kullanim(hesap, anahtarlar)
    baslangic = int(hashlib.sha256(slug.encode()).hexdigest(), 16) % len(bos)
    sira = sorted(range(len(bos)),
                  key=lambda i: (sayac.get(ozet(bos[i]), 0), (i - baslangic) % len(bos)))
    adres = bos[sira[0]]
    SECIM[(hesap, slug)] = adres
    _yeni.setdefault(hesap, {})[slug] = {"o": ozet(adres), "s": son4(adres), "p": anahtarlar,
                                         "t": int(time.time())}
    not_ = f" ({len(kazanan)} kazanan cuzdan atlandi)" if kazanan else ""
    print(f"[firo] {hesap} {slug}: {kisa(adres)} ile katilacak{not_}")
    return False


def secilen_cuzdan(hesap, slug):
    return SECIM.get((hesap, slug))


def govde(hesaplar, api_key, slug):
    """/register icin istek govdesi. Firo bir cuzdan sectiyse mintAddress ekler."""
    g = {"slug": slug}
    hesap = next((ad for ad, k in hesaplar if k == api_key), None)
    mint = secilen_cuzdan(hesap, slug) if hesap else None
    if mint:
        g["mintAddress"] = mint
    return g


_ilk_sonuc = set()


def sonuc_bildir(hesaplar, api_key, slug, durum):
    """kayit_ol sonucu. ILK denemede 'zaten' geldiyse hesap bu cekilise daha once (belki baska
    cuzdanla) girmis demektir: secimi deftere yazma. Sonraki denemelerdeki 'zaten' bizim kaydimizdir."""
    hesap = next((ad for ad, k in hesaplar if k == api_key), None)
    if not hesap or (hesap, slug) in _ilk_sonuc:
        return
    _ilk_sonuc.add((hesap, slug))
    if durum == "zaten":
        defter_sil(hesap, slug)


def kazanan_ekle_ozet(veri, hesap, r, oz):
    """kazanan.py: bu hesabin bu cuzdani (ozet) bu projeden kazandi."""
    d = veri.setdefault("_cuzdan", {}).setdefault(hesap, {})
    for k in proje_anahtarlari(r):
        liste = d.setdefault(k, [])
        if oz not in liste:
            liste.append(oz)

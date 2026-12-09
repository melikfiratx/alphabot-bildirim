"""
Firo islemi (cuzdan bazli)
- Bir hesabin bir CUZDANI bir projeden herhangi bir WL kazandiysa (GTD, FCFS, ne olursa),
  o hesap o projenin yeni cekilislerine o cuzdanla DEGIL, kazanmamis bir cuzdanla katilir.
- Hesabin butun cuzdanlari o projeden kazandiysa o hesap atlanir.
- Kazanan cuzdanlari kazanan.py ogrenir ve kazanilan_projeler.json icindeki "_cuzdan"
  bolumune yazar. Cuzdanlar dosyada acik yazilmaz, sadece kisa ozetleri (hash) tutulur.
- Hesaplarin cuzdan listesi GitHub secret'i CUZDANLAR'dan gelir. Ornek:
      Chrome=0xaaa...,0xbbb...
      Edge=0xccc...,0xddd...
- Proje; Alphabot projectId'si VEYA X (Twitter) kullanici adiyla taninir.
- Sadece EVM cekilislerinde calisir (Solana, Bitcoin vb. cekilislere karismaz).
"""
import hashlib
import json
import os
import re

DOSYA = "kazanilan_projeler.json"
EVM_DISI = {"SOL", "SOLANA", "BTC", "BITCOIN", "ORDINALS", "ORDINAL", "SUI", "APT", "APTOS",
            "TON", "TRX", "TRON", "ADA", "CARDANO", "NEAR", "SEI", "INJ", "XRP", "DOGE", "STX"}

# (hesap, slug) -> bu kayit icin secilen mintAddress (atla_mi doldurur, kayit_ol kullanir)
SECIM = {}
_SAYAC = {}
_veri = None


def x_kullanici(url):
    url = str(url or "").strip()
    if not url:
        return ""
    return url.rstrip("/").split("?")[0].split("/")[-1].lstrip("@").lower()


def garanti_mi(isim):
    n = str(isim or "").lower()
    return ("gtd" in n or "guaranteed" in n) and "fcfs" not in n


def ozet(adres):
    """Cuzdan adresinin kisa ozeti (dosyada acik adres tutmamak icin)."""
    return hashlib.sha256(str(adres).strip().lower().encode()).hexdigest()[:16]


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
    """{hesap: [adres, ...]} - CUZDANLAR secret'indan."""
    # Bosluk ve satir sonlari onemsiz: "Chrome=" alt satirda da olsa, adres bolunmus da olsa okunur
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


def atla_mi(veri, hesap, r):
    """r: cekilis verisi. True = bu hesap bu cekilise girmesin.
    Kazanmamis bir cuzdan varsa onu SECIM'e yazar ve False dondurur."""
    global _veri
    if not r:
        return False
    if veri is None or not veri:
        if _veri is None:
            _veri = yukle()
        veri = _veri
    zincir = str(r.get("blockchain") or "ETH").upper()
    if zincir in EVM_DISI:
        return False
    kazanan = kazanan_ozetler(veri, hesap, r)
    if not kazanan:
        return False  # bu projeden bu hesabin kazanan cuzdani yok: normal katil
    liste = CUZDANLAR.get(hesap) or []
    if not liste:
        print(f"[firo] {hesap}: CUZDANLAR'da cuzdan listesi yok, normal katiliyor")
        return False
    bos = [a for a in liste if ozet(a) not in kazanan]
    slug = r.get("slug")
    if not bos:
        print(f"[firo] {hesap} {slug}: butun cuzdanlar bu projeden kazanmis, atlaniyor")
        return True
    if (hesap, slug) in SECIM:
        return False  # bu cekilis icin zaten secildi (tekrar denemelerde ayni cuzdan)
    # Ayni projenin farkli cekilisleri farkli cuzdanlara dagilsin: ayni turda sirayla,
    # baslangic noktasi cekilise gore degisir.
    pkey = (hesap, (proje_anahtarlari(r) or [slug])[0])
    if pkey not in _SAYAC:
        _SAYAC[pkey] = int(hashlib.sha256(str(slug).encode()).hexdigest(), 16)
    sira = _SAYAC[pkey] % len(bos)
    _SAYAC[pkey] += 1
    adres = bos[sira]
    if slug:
        SECIM[(hesap, slug)] = adres
    print(f"[firo] {hesap} {slug}: kazanan cuzdan(lar) atlandi, {kisa(adres)} ile katilacak")
    return False


def secilen_cuzdan(hesap, slug):
    return SECIM.get((hesap, slug))


def kazanan_ekle(veri, hesap, r, mint_adres):
    """kazanan.py kullanir: bu hesabin bu cuzdani bu projeden kazandi."""
    d = veri.setdefault("_cuzdan", {}).setdefault(hesap, {})
    o = ozet(mint_adres)
    for k in proje_anahtarlari(r):
        liste = d.setdefault(k, [])
        if o not in liste:
            liste.append(o)


def govde(hesaplar, api_key, slug):
    """/register icin istek govdesi. Firo bir cuzdan sectiyse mintAddress ekler."""
    g = {"slug": slug}
    hesap = next((ad for ad, k in hesaplar if k == api_key), None)
    mint = secilen_cuzdan(hesap, slug) if hesap else None
    if mint:
        g["mintAddress"] = mint
    return g

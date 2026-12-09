"""
Gunluk otomatik katilim (her gun 00:00 ve 16:00)
- Edge hesabinin listesi: My communities + Unregistered + aktif, en yakinda biten once.
- 00:00 turu: 16:15'e kadar bitecekler. 16:00 turu: gece 00:15'e kadar bitecekler.
  (15 dk tasma: sinirdan hemen sonra biten cekilisler kacmasin; zaten katildiklari
  listeye bir daha gelmedigi icin cift katilim olmaz.)
- 4 hesapla katilir (Firo: GTD'si olan hesap atlanir), hata alanlari 1 kez daha dener.
- Dogrulama: Alphabot "kaydin aliniyor" deyip sonradan kaydi dusurebiliyor. Bu yuzden
  tur sonunda her hesabin "katilmadiklarim" listesine bakar; katildi sandigi ama
  listede hala duran cekilislere tekrar katilir.
- Sonucu @AlphaKatilimBot'tan yazar. katilim.py ve firo.py'yi kullanir.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import firo
import katilim as kt

EDGE_KEY = os.environ["ALPHABOT_API_KEY"].strip()
MAX_WINNERS = int(os.environ.get("MAX_WINNERS", "0") or 0)  # 0 = sinir yok
HARIC = [w.strip().lower() for w in os.environ.get("HARIC", "").split(",") if w.strip()]
TR = timezone(timedelta(hours=3))
BEKLEME_SN = 0.8
TASMA_DK = 15            # pencere sinirindan sonra kac dakikaya kadar bitenler de alinsin
DOGRULAMA_BEKLEME = 180  # kayitlardan sonra Alphabot'un islemesi icin bekleme (sn)
KURTARMA_ARALIK = 10     # dusen kayitlari yeniden denerken her kayit arasi (sn)
KURTARMA_SURE_SINIRI = 70 * 60  # tur bu kadar surduyse kurtarmayi birak (GitHub siniri 90 dk)
BASLANGIC = time.time()
TEKRAR_YOK = ("Çekiliş bitmiş", "Çekiliş bulunamadı", "API anahtarı geçersiz", "Çekiliş henüz başlamadı")


def to_ms(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return v if v > 1e11 else v * 1000
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000
    except ValueError:
        return None


def pencere_sonu(simdi):
    """Bir sonraki sinir: 16:00 ya da 00:00 (en az 30 dk sonrasi)."""
    gun = simdi.replace(hour=0, minute=0, second=0, microsecond=0)
    for aday in (gun + timedelta(hours=16), gun + timedelta(days=1), gun + timedelta(days=1, hours=16)):
        if aday > simdi + timedelta(minutes=30):
            return aday


def sayfa_getir(sayfa, key=None):
    params = {"scope": "community", "filter": "unregistered", "status": "active",
              "sort": "ending", "sortDir": 1, "pageSize": 50, "pageNum": sayfa}
    url = "https://api.alphabot.app/v1/raffles?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key or EDGE_KEY}",
                                               "User-Agent": "alphabot-gunluk"})
    for deneme in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.load(r).get("data", {})
            return d.get("raffles", []), d.get("finalPage", True)
        except urllib.error.HTTPError as e:
            if e.code == 429 and deneme < 2:
                print("429 (limit) - 2 dk bekleniyor")
                time.sleep(120)
                continue
            raise
    return [], True


def cekilisleri_getir(sinir_ms, key=None):
    hepsi, eksik = [], False
    for sayfa in range(6):
        try:
            raffles, son = sayfa_getir(sayfa, key)
        except Exception as e:
            print(f"Sayfa {sayfa} alinamadi: {e}")
            eksik = True
            break
        hepsi += raffles
        bitisler = [b for b in (to_ms(r.get("endDate")) for r in raffles) if b]
        penceredeki = sum(1 for b in bitisler if b <= sinir_ms)
        if bitisler:
            ilk = datetime.fromtimestamp(min(bitisler) / 1000, TR).strftime("%d.%m %H:%M")
            son_b = datetime.fromtimestamp(max(bitisler) / 1000, TR).strftime("%d.%m %H:%M")
            print(f"  sayfa {sayfa}: {len(raffles)} cekilis, pencerede {penceredeki} (bitisler {ilk} - {son_b})")
        # Siralamaya guvenmeden: son sayfaya kadar (en fazla 6 sayfa) hepsini al
        if son or not raffles or len(raffles) < 50:
            break
        time.sleep(3)
    return hepsi, eksik


def katilmadiklar(key, sinir_ms):
    """Bu hesabin hala 'katilmadim' gorunen cekilisleri (slug kumesi). Olmazsa None."""
    raffles, eksik = cekilisleri_getir(sinir_ms, key)
    if eksik and not raffles:
        return None
    return {r.get("slug") for r in raffles if r.get("slug")}


def dogrula(secilen, sonuclar, aktif, sinir_ms):
    """Katildi sanilan ama Alphabot'ta kaydi olmayanlara tekrar katil.
    (yeniden katilinan, hala olmayan) sayilarini dondurur."""
    simdi_ms = time.time() * 1000
    hedef = {r["slug"] for r in secilen if (to_ms(r.get("endDate")) or 0) > simdi_ms + 60_000}
    yeniden, kayip = 0, 0
    for tur in range(2):
        print(f"Dogrulama {tur + 1}: {DOGRULAMA_BEKLEME} sn bekleniyor")
        time.sleep(DOGRULAMA_BEKLEME)
        dusen = []  # (slug, hesap, anahtar)
        for ad, key in aktif:
            liste = katilmadiklar(key, sinir_ms)
            if liste is None:
                print(f"{ad}: liste alinamadi, dogrulama atlandi")
                continue
            for s in sorted(hedef & liste):
                if sonuclar[s][ad][0] not in ("ok", "zaten"):
                    continue
                print(f"[dogrulama] {ad} {s}: kayit gorunmuyor")
                dusen.append((s, ad, key))
            time.sleep(2)
        if not dusen:
            break
        if tur == 0:
            # Yavas kurtarma: tek tek ve aralikli (link botuyla elle atinca kabul ediliyor;
            # toplu gonderimde Alphabot'un kontrolleri basarisiz oluyor olabilir)
            dusen.sort(key=lambda x: (x[0], x[1]))
            print(f"{len(dusen)} kayit yavasca yeniden denenecek ({KURTARMA_ARALIK} sn arayla)")
            for s, ad, key in dusen:
                if time.time() - BASLANGIC > KURTARMA_SURE_SINIRI:
                    print("Sure siniri: kalan kurtarma denemeleri atlandi")
                    break
                d, a = kt.kayit_ol(key, s)
                if d in ("ok", "zaten"):
                    yeniden += 1
                else:
                    sonuclar[s][ad] = ("hata", a + " (kayıt düşmüştü, tekrar denendi)")
                time.sleep(KURTARMA_ARALIK)
        else:
            for s, ad, key in dusen:
                sonuclar[s][ad] = ("hata", "Alphabot kabul etmedi (şart eksik olabilir)")
                kayip += 1
    return max(yeniden - kayip, 0), kayip


def main():
    simdi = datetime.now(TR)
    sinir = pencere_sonu(simdi)
    simdi_ms = simdi.timestamp() * 1000
    sinir_ms = (sinir + timedelta(minutes=TASMA_DK)).timestamp() * 1000
    etiket = f"{simdi.strftime('%H:%M')} → {sinir.strftime('%d.%m %H:%M')}"
    # Ana turlar 00:00 ve 16:00 (gecikmeli baslasa da). Digerleri telafi turu: sessiz,
    # sadece yeni bir katilim olursa kisa bir mesaj atar.
    dk = simdi.hour * 60 + simdi.minute
    telafi = not (dk < 60 or dk >= 23 * 60 + 45 or 15 * 60 + 45 <= dk < 17 * 60)

    # Her hesabin kendi "katilmadiklarim" listesi alinir ve birlestirilir.
    # (Boylece sonradan eklenen / geride kalan bir hesap da eksiklerini tamamlar.)
    aktif = [(ad, key) for ad, key in kt.HESAPLAR if key]
    raffles, eksik, hesap_listesi, gorulen = [], False, {}, set()
    for ad, key in aktif:
        liste, eks = cekilisleri_getir(sinir_ms, key)
        eksik = eksik or eks
        hesap_listesi[ad] = None if (eks and not liste) else {r.get("slug") for r in liste}
        for r in liste:
            if r.get("slug") not in gorulen:
                gorulen.add(r.get("slug"))
                raffles.append(r)
        print(f"{ad}: {len(liste)} katilmadigi cekilis")
        time.sleep(2)
    print(f"{len(raffles)} cekilis geldi, pencere: {etiket} (+{TASMA_DK} dk)")

    secilen, atlanan_cok, atlanan_haric = [], [], []
    for r in raffles:
        end, slug = to_ms(r.get("endDate")), r.get("slug")
        if not slug or end is None or not (simdi_ms < end <= sinir_ms):
            continue
        ad = str(r.get("name") or slug)
        wc = r.get("winnerCount")
        if MAX_WINNERS and isinstance(wc, (int, float)) and wc > MAX_WINNERS:
            atlanan_cok.append(ad)
        elif any(w in ad.lower() for w in HARIC):
            atlanan_haric.append(ad)
        elif slug not in [x["slug"] for x in secilen]:
            secilen.append(r)

    if not secilen:
        if not telafi:
            kt.mesaj_at(f"🌙 Günlük katılım ({etiket}): bu pencerede katılınacak çekiliş yok.")
        else:
            print("Telafi turu: katilinacak cekilis yok.")
        return

    if not telafi:
        kt.mesaj_at(f"🌙 Günlük katılım başladı ({etiket}): {len(secilen)} çekiliş, {len(aktif)} hesap...")

    firo_veri = firo.yukle()
    sonuclar = {r["slug"]: {} for r in secilen}
    # En yakinda biten cekilis once: her cekilise 4 hesapla arka arkaya katil
    secilen.sort(key=lambda r: to_ms(r.get("endDate")) or 0)
    for r in secilen:
        s = r["slug"]
        for ad, key in aktif:
            if firo.atla_mi(firo_veri, ad, r):
                sonuclar[s][ad] = ("atla", "")
                continue
            if hesap_listesi.get(ad) is not None and s not in hesap_listesi[ad]:
                sonuclar[s][ad] = ("zaten", "")  # bu hesap zaten katilmis
                continue
            sonuclar[s][ad] = kt.kayit_ol(key, s)
            time.sleep(BEKLEME_SN)  # dakikada 100 kayit sinirinin altinda kal

    # Ikinci deneme
    tekrar = [(r["slug"], ad, key) for ad, key in aktif for r in secilen
              if sonuclar[r["slug"]][ad][0] == "hata" and not sonuclar[r["slug"]][ad][1].startswith(TEKRAR_YOK)]
    duzelen = 0
    if tekrar:
        print(f"{len(tekrar)} kayit ikinci kez denenecek")
        time.sleep(60)
        for s, ad, key in tekrar:
            d, a = kt.kayit_ol(key, s)
            if d in ("ok", "zaten"):
                d, a = "ok", ""
                duzelen += 1
            else:
                a += " (2 kez denendi)"
            sonuclar[s][ad] = (d, a)
            time.sleep(BEKLEME_SN)

    # Dogrulama: Alphabot'un sessizce dusurdugu kayitlar
    try:
        yeniden, kayip = dogrula(secilen, sonuclar, aktif, sinir_ms)
    except Exception as e:
        print("Dogrulama yapilamadi:", e)
        yeniden, kayip = 0, 0

    # Rapor (kisa): sadece sorunlu olanlar ayrintili
    IKON = {"ok": "✅", "zaten": "☑️", "hata": "⚠️", "atla": "⏭️"}
    sayac = {"ok": 0, "zaten": 0, "hata": 0, "atla": 0}
    sorunlar = []
    for r in secilen:
        s = r["slug"]
        gruplar = {}
        for ad, _ in aktif:
            d, a = sonuclar[s][ad]
            sayac[d] += 1
            if d == "hata":
                gruplar.setdefault(a, []).append(ad)
        if gruplar:
            ikonlar = " ".join(f"{ad[0]}{IKON[sonuclar[s][ad][0]]}" for ad, _ in aktif)
            for aciklama, hesaplar in gruplar.items():
                sorunlar.append(f"⚠️ {aciklama} ({', '.join(hesaplar)})  [{ikonlar}]\n   https://www.alphabot.app/{s}")

    mesaj = [f"🌙 Günlük katılım bitti ({etiket})",
             f"{len(secilen)} çekiliş · ✅ {sayac['ok']} katılım · ☑️ {sayac['zaten']} zaten · "
             f"⏭️ {sayac['atla']} GTD'n var · ⚠️ {sayac['hata']} sorun"]
    if duzelen:
        mesaj.append(f"🔁 {duzelen} kayıt ikinci denemede tamamlandı")
    if yeniden:
        mesaj.append(f"🔎 {yeniden} kaydı Alphabot düşürmüştü, tekrar katıldım")
    if kayip:
        mesaj.append(f"❗ {kayip} kayıt tekrar denemeye rağmen Alphabot'ta görünmüyor (aşağıda)")
    if sorunlar:
        mesaj += ["", "Sorunlu olanlar (C=Chrome E=Edge F=Firefox B=Brave):"] + sorunlar
    if atlanan_cok:
        mesaj += ["", f"{MAX_WINNERS}+ kazanan olduğu için atlanan: {len(atlanan_cok)}"]
    if atlanan_haric:
        mesaj += ["", "Hariç listesinden atlanan: " + ", ".join(atlanan_haric)]
    if eksik:
        mesaj += ["", "ℹ️ Alphabot istek sınırı yüzünden liste tam alınamadı; bazı çekilişler eksik olabilir."]
    if not telafi:
        kt.mesaj_at("\n".join(mesaj))
        return
    # Telafi turu: tam ozet sadece logda; Telegram'a sadece yeni katilimlar
    print("\n".join(mesaj))
    yeni = [r["slug"] for r in secilen
            if any(sonuclar[r["slug"]][ad][0] == "ok" for ad, _ in aktif)]
    if yeni:
        satir = [f"🔄 Telafi turu ({simdi.strftime('%H:%M')}): {len(yeni)} çekilişe yeni katılım"]
        for s in yeni:
            hesaplar = ", ".join(ad for ad, _ in aktif if sonuclar[s][ad][0] == "ok")
            satir.append(f"✅ {hesaplar}\n   https://www.alphabot.app/{s}")
        kt.mesaj_at("\n".join(satir))


if __name__ == "__main__":
    main()

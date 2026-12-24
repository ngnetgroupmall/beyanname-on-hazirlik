"""Luca sorgularını çalıştırır ve sonucu E-Mükellef sonuçlarıyla aynı biçimde (emukellef._sonuc) hazırlar.

Hepsi salt okunur: Defteri Kebir, Mizan (seçilen ay / 01.01 - ay sonu), Hesap Planı, Akıllı Entegrasyon alış-satış listeleri,
Bordro Dökümü.
İndirilen dosyalar çağırana "dosya" sözlüğüyle döner (kaydı cikti.luca_kaydet yapar).
"""
import calendar
import re
import time
from datetime import date, datetime

import emukellef
import kdv_kar
import luca

AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]

# (anahtar, ad) — çalışma sırası
SORGULAR = [
    ("luca_kebir", "Luca Defteri Kebir"),
    ("luca_mizan_ay", "Luca Mizan (seçilen ay)"),
    ("luca_mizan_yil", "Luca Mizan (01.01 - ay sonu)"),
    ("luca_hesap_plani", "Luca Hesap Planı"),
    ("luca_ae_alis", "Luca Akıllı Entegrasyon Alış Belgeleri"),
    ("luca_ae_satis", "Luca Akıllı Entegrasyon Satış Belgeleri"),
    ("luca_esmm_alis", "Luca e-SMM Alış (serbest meslek makbuzları)"),
    ("luca_esmm_satis", "Luca e-SMM Satış (serbest meslek makbuzları)"),
    ("luca_bordro", "Luca Bordro Dökümü"),
    ("luca_utts", "Luca UTTS Akaryakıt Giderleri"),
]
ANAHTARLAR = {k for k, _ in SORGULAR}
AD = dict(SORGULAR)
BIRIM = {"luca_kebir": "hesap", "luca_mizan_ay": "hesap", "luca_mizan_yil": "hesap", "luca_ae_alis": "belge", "luca_ae_satis": "belge",
         "luca_bordro": "satır", "luca_utts": "fiş", "luca_hesap_plani": "hesap",
         "luca_esmm_alis": "makbuz", "luca_esmm_satis": "makbuz"}
ESMM_SORGULARI = {"luca_esmm_alis": "alis", "luca_esmm_satis": "satis"}
ESMM_SON_GUN = 10      # e-SMM: beyan ayı + sonraki ayın 1-10'u getirilir (kullanıcı kararı 12.12.2026)
KDV_KEBIRLERI = ("190", "191", "391", "360")
BOS_BORDRO_SATIRI = 11        # bordrosu olmayan ayda Luca yalnız başlık satırlarını döndürür (19.11.2026'da görüldü)
KAYNAK_ADI = {"gib_efatura_alis": "GİB e-fatura", "gib_efatura_satis": "GİB e-fatura", "gib_ebelge_alis": "GİB e-arşiv",
              "gib_ebelge_satis": "GİB e-arşiv", "turmob_alis": "TÜRMOB", "turmob_satis": "TÜRMOB", "isnet_alis": "İşnet",
              "isnet_satis": "İşnet", "efix": "Luca Ön Muhasebe", "belge_app": "BelgeApp", "qr_alis": "QR", "qr_satis": "QR",
              "treewin": "TreeWin", "gib_530": "GİB", "gib_esmm_alis": "GİB e-SMM",
              "gib_esmm_satis": "GİB e-SMM"}


def _tl(v):
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _sayi(v):
    """Tutar hücresi -> float; boş / okunamayan 0. Kural kdv_kar.sayi_coz ile ortaktır (mizan ve KDV raporu aynı sayıyı okusun)."""
    if isinstance(v, (int, float)):
        return float(v)
    x = kdv_kar.sayi_coz(v)
    return float(x) if x is not None else 0.0


def _tarih(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    for bicim in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(str(v).strip(), bicim).date()
        except ValueError:
            continue
    return None


def ay_araligi(ay, yil):
    return date(yil, ay, 1), date(yil, ay, calendar.monthrange(yil, ay)[1])


def _donem_tarihi(donem, alan):
    try:
        return datetime.strptime(str(donem.get(alan) or ""), "%d/%m/%Y").date()
    except ValueError:
        return None


# ================================================================ dosyaları tabloya çevirme
def kebir_ozeti(satirlar, ay, yil):
    """Kebir satırlarından dönem ayının hareketleri: kebir hesap bazında ve KDV kebirlerinde alt hesap bazında borç/alacak.
    Sütunlar: 0 kebir, 1 kebir adı, 2 tarih, 4 fiş no, 7 hesap kodu, 8 hesap adı, 10 borç, 11 alacak.
    Döner: (kolonlar, tablo, {kebir: (borç, alacak)}, toplam satır sayısı, dönem satır sayısı)"""
    bas, bit = ay_araligi(ay, yil)
    kebir, alt, toplam, donem_say = {}, {}, 0, 0
    for r in satirlar[1:]:
        if len(r) < 12 or r[0] in (None, "", " "):
            continue
        t = _tarih(r[2])
        if t is None:
            continue
        toplam += 1
        if not (bas <= t <= bit):
            continue
        donem_say += 1
        k = str(r[0]).strip()
        b, a = _sayi(r[10]), _sayi(r[11])
        e = kebir.setdefault(k, [str(r[1] or "").strip(), 0.0, 0.0, 0])
        e[1] += b
        e[2] += a
        e[3] += 1
        if k in KDV_KEBIRLERI:
            kod = str(r[7] or "").strip()
            x = alt.setdefault(kod, [str(r[8] or "").strip(), 0.0, 0.0, 0])
            x[1] += b
            x[2] += a
            x[3] += 1
    kolonlar = ["Düzey", "Hesap", "Hesap adı", "Dönem borç", "Dönem alacak", "Satır"]
    tablo = [["kebir", k, v[0], round(v[1], 2), round(v[2], 2), v[3]] for k, v in sorted(kebir.items())]
    tablo += [["alt hesap", k, v[0], round(v[1], 2), round(v[2], 2), v[3]] for k, v in sorted(alt.items())]
    return kolonlar, tablo, {k: (round(v[1], 2), round(v[2], 2)) for k, v in kebir.items()}, toplam, donem_say


def mizan_tablosu(satirlar):
    """Mizan dosyasının satırları: (kolonlar, [[kod, ad, borç, alacak, borç bakiyesi, alacak bakiyesi]])."""
    bas = next((i for i, r in enumerate(satirlar) if r and str(r[0] or "").strip().upper() == "HESAP KODU"), None)
    if bas is None:
        raise luca.LucaHatasi("Mizan dosyası beklenen yapıda değil ('HESAP KODU' başlığı yok).")
    tablo = []
    for r in satirlar[bas + 1:]:
        r = list(r) + [None] * 7
        kod = str(r[0] or "").strip()
        if not kod or not kod[0].isdigit():
            continue
        tablo.append([kod, str(r[1] or "").strip()] + [round(_sayi(v), 2) if v not in (None, "", " ") else None for v in r[3:7]])
    return ["Hesap kodu", "Hesap adı", "Borç", "Alacak", "Borç bakiyesi", "Alacak bakiyesi"], tablo


MIZAN_KOLONLARI = ["Hesap kodu", "Hesap adı", "Borç", "Alacak", "Borç bakiyesi", "Alacak bakiyesi"]


def mizan_kebirden(satirlar, bas, bit):
    """Kebir 'Excel Liste' satırlarından bas..bit (date, dahil) tarih aralığı mizanı; mizan_tablosu ile aynı kolonlar.
    Sütunlar: 0 kebir, 1 kebir adı, 2 tarih, 7 hesap kodu, 8 hesap adı, 10 borç, 11 alacak. Her hesap kodunun noktalı önekleri
    (120.01.001 -> 120.01, 120) ve 1-2 haneli sınıf/grup (1, 12) de toplanır. 11.12.2026: 173 kebir + Luca mizanı çiftinde
    (ay ve 01.01-ay sonu) tüm hesaplar kuruşu kuruşuna tuttu; mizan indirmesi (en uzun süren Luca raporu) böylece kalkar."""
    top, adlar = {}, {}
    for r in satirlar[1:]:
        if len(r) < 12 or r[0] in (None, "", " "):
            continue
        t = _tarih(r[2])
        if t is None or not (bas <= t <= bit):
            continue
        kod = str(r[7] or "").strip()
        if not kod or not kod[0].isdigit():
            continue
        b, a = _sayi(r[10]), _sayi(r[11])
        adlar.setdefault(kod, str(r[8] or "").strip())
        adlar.setdefault(str(r[0]).strip(), str(r[1] or "").strip())
        parca = kod.split(".")
        kodlar = {".".join(parca[:i]) for i in range(1, len(parca) + 1)}
        if len(parca[0]) >= 3:
            kodlar |= {parca[0][:1], parca[0][:2]}
        for k in kodlar:
            e = top.setdefault(k, [0.0, 0.0])
            e[0] += b
            e[1] += a
    tablo = []
    for k in sorted(top, key=lambda k: (k.split(".")[0].ljust(3), k)):
        b, a = round(top[k][0], 2), round(top[k][1], 2)
        fark = round(b - a, 2)
        tablo.append([k, adlar.get(k, ""), b, a, fark if fark > 0 else 0.0, -fark if fark < 0 else 0.0])
    return list(MIZAN_KOLONLARI), tablo


def mizan_xlsx(tablo, bas, bit, not_metni):
    """Kebirden hesaplanan mizanın Excel'i (Luca mizan dosyasının başlık düzeninde: mizan_tablosu geri okuyabilir)."""
    import io
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Mizan"
    ws.append([f"MİZAN {bas:%d.%m.%Y} - {bit:%d.%m.%Y}"])
    ws.append([not_metni])
    ws.append(["HESAP KODU", "HESAP ADI", None, "BORÇ", "ALACAK", "BORÇ BAKİYESİ", "ALACAK BAKİYESİ"])
    for r in tablo:
        ws.append([r[0], r[1], None, r[2], r[3], r[4], r[5]])
    tampon = io.BytesIO()
    wb.save(tampon)
    return tampon.getvalue()


def hesap_plani_tablosu(satirlar):
    """Hesap Planı Listesi dosyasının satırları: (kolonlar, tablo). Kolonlar dosyanın kendi başlıklarıdır (ilk ikisi HESAP KODU,
    HESAP ADI; sonra döviz kodu, hesap tipi ve — istenmişse — tutar sütunları). Hesap kodu metin olarak korunur; toplam satırı alınmaz."""
    bas = next((i for i, r in enumerate(satirlar) if r and str(r[0] or "").strip().upper() == "HESAP KODU"), None)
    if bas is None or len(satirlar[bas]) < 2 or "HESAP AD" not in str(satirlar[bas][1] or "").upper():
        raise luca.LucaHatasi("Hesap planı dosyası beklenen yapıda değil ('HESAP KODU' / 'HESAP ADI' başlıkları yok).")
    basliklar = [str(b or "").strip() for b in satirlar[bas]]
    while basliklar and not basliklar[-1]:
        basliklar.pop()
    n = len(basliklar)
    tutar = {i for i, b in enumerate(basliklar) if any(k in b.upper() for k in ("BORÇ", "ALACAK", "BAKİYE"))}
    tablo = []
    for r in satirlar[bas + 1:]:
        r = (list(r) + [None] * n)[:n]
        kod = str(r[0] if r[0] is not None else "").strip()
        if not kod or not kod[0].isdigit():         # boş satır / "GENEL TOPLAM :"
            continue
        tablo.append([kod] + [(round(_sayi(v), 2) if v not in (None, "", " ") else None) if i in tutar else str(v if v is not None else "").strip()
                              for i, v in enumerate(r) if i > 0])
    ad = {"HESAP KODU": "Hesap kodu", "HESAP ADI": "Hesap adı", "KOD": "Döviz", "HESAP TİPİ": "Hesap tipi", "BORÇ": "Borç",
          "ALACAK": "Alacak", "BORÇ BAKİYESİ": "Borç bakiyesi", "ALACAK BAKİYESİ": "Alacak bakiyesi"}
    return [ad.get(b.upper(), b) for b in basliklar], tablo


def _iptal_metni(b):
    return " / ".join(str(b.get(k)).strip() for k in ("iptal_itiraz", "iptal_itiraz_durumu", "turmob_iptal_itiraz", "turmob_iptal_itiraz_durum")
                      if str(b.get(k) or "").strip())


def ae_tablosu(liste):
    kolonlar = ["Tarih", "Belge no", "VKN/TCKN", "Ünvan", "Belge türü", "Kaynak", "Onay", "Fiş no", "İptal/itiraz", "ETTN"]
    tablo = []
    for b in liste:
        tablo.append([str(b.get("belge_tarihi") or ""), str(b.get("belge_numarasi") or ""), str(b.get("alici_vkn_tckn") or ""),
                      str(b.get("alici_unvan_ad_soyad") or "").strip(" -"), str(b.get("belge_turu") or ""),
                      KAYNAK_ADI.get(str(b.get("entegrasyon_tur") or ""), str(b.get("entegrasyon_tur") or "")),
                      str(b.get("onay_durumu") or ""), str(b.get("fis_no") or ""), _iptal_metni(b), str(b.get("ettn") or "").split("#")[0]])
    tablo.sort(key=lambda r: (r[0][6:10] + r[0][3:5] + r[0][:2], r[1]))
    return kolonlar, tablo


def ae_tekillestir(tablo):
    """AE tablosunda aynı belgenin birden çok kaynaktan gelen satırlarını (ör. TÜRMOB + 'GİB'den Getir' kopyası) teke indirir
    (11.12.2026). Anahtar ETTN; yoksa (VKN 10 haneye tamamlanmış, belge no). Tutulan: fiş no dolu olan, eşitse GİB dışı kaynak
    (GİB kopyası kilitli kalır, TÜRMOB ekranından muhasebeleşir), eşitse ilk. Kaynak ve iptal/itiraz metinleri birleşir; kolonlar
    aynı kalır (ozet indeksle okur). ETTN'siz satır, (VKN, no)'su TEK bir ETTN grubuyla aynıysa o gruba katılır; tutulan satır
    ETTN'sizse grubun ETTN'si ona yazılır (25.12.2026). Döner: (tablo, mükerrer satır sayısı, iki ayrı fişte görünen belgeler)."""
    def no_anahtari(r):
        return ("no", r[2].strip().zfill(10), r[1].strip().upper()) if r[1].strip() and r[2].strip() else None

    def anahtar(r):
        if r[9].strip():
            return ("ettn", r[9].strip().lower())
        k = no_anahtari(r)
        if k is not None and len(ettnli.get(k, ())) == 1:       # ETTN'siz kopya: aynı (VKN, no)'lu TEK ETTN grubuna katılır
            return next(iter(ettnli[k]))
        return k
    ettnli = {}                                     # ilk geçiş: (VKN, no) -> o kimlikle görülen ETTN anahtarları
    for r in tablo:
        if r[9].strip() and no_anahtari(r) is not None:
            ettnli.setdefault(no_anahtari(r), set()).add(("ettn", r[9].strip().lower()))
    gruplar, sira = {}, []
    for r in tablo:
        k = anahtar(r)
        if k is None:
            sira.append([r])
            continue
        if k not in gruplar:
            gruplar[k] = []
            sira.append(gruplar[k])
        gruplar[k].append(r)
    out, mukerrer, iki_fis = [], 0, []
    for g in sira:
        if len(g) == 1:
            out.append(g[0])
            continue
        mukerrer += len(g) - 1
        sec = sorted(g, key=lambda r: (not r[7].strip(), r[5].startswith("GİB")))[0][:]
        sec[5] = " + ".join(dict.fromkeys(r[5] for r in g if r[5]))
        sec[8] = " / ".join(dict.fromkeys(r[8] for r in g if r[8].strip()))
        if not sec[9].strip():                      # tutulan satır ETTN'siz kopyaysa grubun ETTN'si kaybolmasın
            sec[9] = next((r[9] for r in g if r[9].strip()), sec[9])
        fisler = list(dict.fromkeys(r[7].strip() for r in g if r[7].strip()))
        if len(fisler) > 1:
            iki_fis.append(f"{sec[1]} (fiş {', '.join(fisler)})")
        out.append(sec)
    return out, mukerrer, iki_fis


def ae_kebir_kolonu(kolonlar, tablo, kebir_ev):
    """AE tablosuna son kolon olarak "Kebirde fiş" ekler: AE'de fiş no BOŞ olan belgenin evrak no'su kebirde geçiyorsa o fiş(ler).
    kebir_ev: kebir_evraklari() ya da None (kebir bu koşuda yok: kolon boş kalır). Eşleşme yalnız evrak no iledir (kebirde VKN
    yok): farklı satıcının aynı numaralı belgesi de olabilir, bu yüzden kesin kayıt değil ADAYDIR. İlk 10 kolon değişmez."""
    ek = []
    for r in tablo:
        fisler = () if kebir_ev is None or r[7].strip() or not r[1].strip() else kebir_ev.get(r[1].strip().upper(), ())
        ek.append(r + [", ".join(sorted(fisler))])
    return list(kolonlar) + ["Kebirde fiş"], ek


def ae_fis_ozeti(tablo, kebir_var):
    """AE tablosunun (ae_kebir_kolonu sonrası) muhasebeleşme cümlesi (saf işlev; testlenir)."""
    fisli = sum(1 for r in tablo if r[7].strip())
    elle = [r for r in tablo if not r[7].strip() and r[10]]
    kalan = len(tablo) - fisli - len(elle)
    if not kebir_var:
        return (f"{len(tablo)} belge; {fisli} muhasebeleşmiş, {kalan} muhasebeleşmemiş (yalnız AE fiş no'ya göre; kebir bu koşuda yok, "
                "elle kesilmiş fiş kontrol edilemedi — luca_kebir ile birlikte çalıştırın).")
    mesaj = f"{len(tablo)} belge; {fisli} muhasebeleşmiş (AE fiş no)"
    if elle:
        mesaj += (f", {len(elle)} belge AE'de fiş no boş ama KEBİRDE evrak no ile bulundu (elle kesilmiş fiş olabilir; yalnız evrak no "
                  "eşleşmesi — yeniden muhasebeleştirmeden önce belgeyle doğrulayın): "
                  + ", ".join(f"{r[1]} (fiş {r[10]})" for r in elle[:5]) + (" …" if len(elle) > 5 else ""))
    return mesaj + f"; {kalan} muhasebeleşmemiş (AE fiş no boş, kebirde evrak no yok)."


# ================================================================ çalıştırma
def calistir(anahtar, ctx, pg, sirket_id, ay, yil, gunluk, iptal=lambda: False, onbellek=None, yaz=True):
    """Luca'da firma/dönem açılır, sorgu çalışır. Döner: (sonuç, dosya | None).
    dosya: {"tur": 'kebir'|'mizan'|'hesap_plani'|'bordro'|'utts', "bayt", "bas": date, "bit": date}  (kaydı çağıran yapar)
    onbellek: aynı koşunun sözlüğü; kebir satırları burada tutulur, mizanlar aynı firma/dönemin kebirinden hesaplanır.
    yaz: False ise e-SMM'de ünvan Luca'ya yazılmaz (GİB'den Getir kapalıyken sorgu tümüyle salt okunur).
    luca.LucaHatasi çağırana çıkar (oturum düşmesi vb. orada ele alınır)."""
    ad = AD[anahtar]
    donem_id = luca.firma_sec(pg, sirket_id, yil, ay, gunluk, iptal)
    ay_bas, ay_bit = ay_araligi(ay, yil)
    ay_adi = f"{AYLAR[ay - 1]} {yil}"

    if anahtar == "luca_kebir":
        bayt, donem = luca.kebir_indir(ctx, pg, sirket_id, donem_id, gunluk, iptal)
        try:                                        # tek okuma (büyük kebirde okuma başına 5–30 sn): yapı kontrolü aynı satırlarla
            satirlar = luca.xlsx_satirlari(bayt)
        except Exception:
            satirlar = None                         # açılamayan dosya: kontrol kendi hata metnini üretir
        uyari = luca.kebir_xlsx_kontrol(bayt, satirlar)
        if uyari:
            raise luca.LucaHatasi("Kebir dosyası beklenen yapıda değil: " + "; ".join(uyari))
        kolonlar, tablo, kdv, toplam, donem_say = kebir_ozeti(satirlar, ay, yil)
        if onbellek is not None:
            onbellek["kebir"] = (str(sirket_id), str(donem_id), satirlar)
        bas, bit = _donem_tarihi(donem, "donem_bas") or date(yil, 1, 1), _donem_tarihi(donem, "donem_bit") or date(yil, 12, 31)
        kapsam = f"Mali dönem {bas:%d.%m.%Y} - {bit:%d.%m.%Y} (tablo: {ay_adi} hareketleri)"
        parca = []
        for k in KDV_KEBIRLERI:
            if k in kdv:
                parca.append(f"{k} borç {_tl(kdv[k][0])} / alacak {_tl(kdv[k][1])}")
            else:
                parca.append(f"{k} hareket yok")
        mesaj = f"Kebir indirildi ({toplam} satır). {ay_adi}: {donem_say} satır; " + "; ".join(parca) + "."
        if not donem_say:
            mesaj += " Dönem ayında Luca'da hiç hareket yok (kayıtlar henüz işlenmemiş olabilir)."
        return emukellef._sonuc(ad, kapsam, "veri", mesaj, kolonlar, tablo), {"tur": "kebir", "bayt": bayt, "bas": bas, "bit": bit}

    if anahtar in ("luca_mizan_ay", "luca_mizan_yil"):
        # mali dönem yıl/ay başından başlamayabilir (yeni firma) ya da ay ortasında bitebilir: aralık dönemin içinde kalır
        d = luca.donem_bilgisi(ctx, pg, sirket_id, donem_id)
        db, de = _donem_tarihi(d, "donem_bas"), _donem_tarihi(d, "donem_bit")
        bas = ay_bas if anahtar == "luca_mizan_ay" else date(yil, 1, 1)       # ay mizanı ay başından, yıl mizanı 01.01'den
        if db is not None and db > bas:
            bas = db
        ay_bit = de if (de is not None and de < ay_bit) else ay_bit
        keb = (onbellek or {}).get("kebir")
        kaynak = ""
        if keb and keb[0] == str(sirket_id) and keb[1] == str(donem_id):     # aynı koşunun kebiri: indirmeden hesapla
            kolonlar, tablo = mizan_kebirden(keb[2], bas, ay_bit)
            kaynak = "Kebirden hesaplandı (Luca'dan indirilmedi). "
            bayt = mizan_xlsx(tablo, bas, ay_bit, "Luca'dan indirilmedi: aynı koşuda indirilen Luca Defteri Kebir'den hesaplandı "
                                                  "(Kebirler klasöründeki aynı günlü dosya).")
        else:
            bayt, donem = luca.mizan_indir(ctx, pg, sirket_id, donem_id, bas, ay_bit, gunluk, iptal)
            kolonlar, tablo = mizan_tablosu(luca.xlsx_satirlari(bayt))
        kapsam = f"{bas:%d.%m.%Y} - {ay_bit:%d.%m.%Y}"
        dosya = {"tur": "mizan", "bayt": bayt, "bas": bas, "bit": ay_bit}
        if not tablo:
            return emukellef._sonuc(ad, kapsam, "kayit_yok", kaynak + "Bu tarih aralığında Luca'da hareket yok.", kolonlar), dosya
        satir = {r[0]: r for r in tablo}
        parca = []
        for k in KDV_KEBIRLERI:
            r = satir.get(k)
            if r:
                parca.append(f"{k} borç {_tl(r[2] or 0)} / alacak {_tl(r[3] or 0)} (bakiye {'B ' + _tl(r[4]) if r[4] else 'A ' + _tl(r[5] or 0)})")
            else:
                parca.append(f"{k} yok")
        return emukellef._sonuc(ad, kapsam, "veri", kaynak + f"{len(tablo)} hesap. " + "; ".join(parca) + ".", kolonlar, tablo), dosya

    if anahtar == "luca_hesap_plani":
        bayt, donem = luca.hesap_plani_indir(ctx, pg, sirket_id, donem_id, gunluk, iptal)
        kolonlar, tablo = hesap_plani_tablosu(luca.xlsx_satirlari(bayt))
        bas, bit = _donem_tarihi(donem, "donem_bas") or date(yil, 1, 1), _donem_tarihi(donem, "donem_bit") or date(yil, 12, 31)
        kapsam = f"Mali dönem {bas:%d.%m.%Y} - {bit:%d.%m.%Y}"
        if not tablo:
            return emukellef._sonuc(ad, kapsam, "kayit_yok", "Luca'da bu firma/dönem için hesap planı boş.", kolonlar), None
        tip_i = next((i for i, k in enumerate(kolonlar) if k == "Hesap tipi"), None)
        mesaj = f"Hesap planı indirildi: {len(tablo)} hesap"
        if tip_i is not None:
            say = {}
            for r in tablo:
                say[r[tip_i]] = say.get(r[tip_i], 0) + 1
            mesaj += " (" + ", ".join(f"{v} {k.lower()}" for k, v in sorted(say.items()) if k) + ")"
        return emukellef._sonuc(ad, kapsam, "veri", mesaj + ".", kolonlar, tablo), {"tur": "hesap_plani", "bayt": bayt, "bas": bas, "bit": bit}

    if anahtar in ("luca_ae_alis", "luca_ae_satis"):
        yon = "alis" if anahtar == "luca_ae_alis" else "satis"
        liste = luca.akilli_entegrasyon_listesi(ctx, pg, sirket_id, yon, ay_bas, ay_bit, iptal)
        kapsam = f"Belge tarihi {ay_adi} (Luca'ya getirilmiş belgeler)"
        kolonlar, tablo = ae_tablosu(liste)
        tablo, mukerrer, iki_fis = ae_tekillestir(tablo)
        keb = (onbellek or {}).get("kebir")         # aynı koşunun kebiri: AE'de fiş no boş ama elle fişi kesilmiş belge bulunur
        kebir_ev = kebir_evraklari(keb[2]) if keb and keb[0] == str(sirket_id) and keb[1] == str(donem_id) else None
        kolonlar, tablo = ae_kebir_kolonu(kolonlar, tablo, kebir_ev)
        if not tablo:
            return emukellef._sonuc(ad, kapsam, "kayit_yok", "Luca Akıllı Entegrasyon'da bu ay için belge yok "
                                    "(Luca'da 'Belgeleri Getir' yapılmamış olabilir).", kolonlar), None
        iptalli = [r for r in tablo if r[8]]
        mesaj = ae_fis_ozeti(tablo, kebir_ev is not None)
        if iptalli:
            mesaj = (f"ACİL: {len(iptalli)} belgede iptal/itiraz bilgisi var: " + "; ".join(f"{r[1]} {r[3][:25]} ({r[8]})" for r in iptalli[:5])
                     + (" …" if len(iptalli) > 5 else "") + ". " + mesaj)
        son_tarih = max((r[0][6:10] + r[0][3:5] + r[0][:2] for r in tablo if len(r[0]) == 10), default="")
        if son_tarih:
            mesaj += f" Son belge tarihi {son_tarih[6:8]}.{son_tarih[4:6]}.{son_tarih[:4]}."
        if mukerrer:
            mesaj += f" {mukerrer} mükerrer satır (aynı belge iki kaynakta, ör. TÜRMOB + GİB) teke indirildi."
        if iki_fis:
            mesaj = "ACİL: aynı belge iki ayrı fişte: " + "; ".join(iki_fis[:5]) + (" …" if len(iki_fis) > 5 else "") + ". " + mesaj
        return emukellef._sonuc(ad, kapsam, "veri", mesaj, kolonlar, tablo), None

    if anahtar in ESMM_SORGULARI:
        keb = (onbellek or {}).get("kebir")
        kebir = keb[2] if keb and keb[0] == str(sirket_id) and keb[1] == str(donem_id) else None
        return _esmm_calistir(ctx, pg, sirket_id, donem_id, ay, yil, ESMM_SORGULARI[anahtar], ad, gunluk, iptal, yaz, kebir)

    if anahtar == "luca_utts":
        return _utts_calistir(ctx, pg, sirket_id, ay, yil, ad, gunluk, iptal)

    if anahtar == "luca_bordro":
        bayt, donem = luca.bordro_indir(ctx, pg, sirket_id, donem_id, ay, yil, gunluk, iptal)
        n = len(luca.xlsx_satirlari(bayt))
        if n <= BOS_BORDRO_SATIRI:                  # yalnız başlık bloğu: o ay bordro yok
            return emukellef._sonuc(ad, ay_adi, "kayit_yok", f"Luca'da {ay_adi} bordrosu yok (rapor yalnız {n} başlık satırı döndürdü)."), None
        mesaj = f"Bordro dökümü indirildi ({n} satır). Kişisel veri içerdiğinden sonuç dosyasına satırlar yazılmadı; dosyanın kendisine bakın."
        return emukellef._sonuc(ad, ay_adi, "veri", mesaj), {"tur": "bordro", "bayt": bayt, "bas": ay_bas, "bit": ay_bit}

    raise ValueError(anahtar)


# ================================================================ UTTS akaryakıt giderleri (kullanıcı kararı 19.11.2026)
UTTS_KOLONLAR = ["Tarih", "Plaka", "Araç tipi", "İstasyon VKN", "İstasyon ünvanı", "UTTS fiş no", "Yakıt", "Miktar", "Birim fiyat",
                 "Matrah", "KDV oranı", "KDV", "Toplam", "Ödeme tipi", "Satış tipi", "Luca fiş no", "ETTN"]


def _num(v):
    """Luca'nın sayıları hem '1.234,56' hem '1234.56' biçiminde gelebilir."""
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v or "").strip().replace(" ", "")
    if not s:
        return 0.0
    try:
        if "," in s:
            return float(s.replace(".", "").replace(",", "."))
        if s.count(".") > 1:
            return float(s.replace(".", ""))
        return float(s)
    except ValueError:
        return 0.0


def utts_araliklari(ay, yil, bugun=None):
    """GİB'den getir aralıkları (kullanıcı kararı 19.11.2026): beyan döneminin ilk-son günü + sonraki ayın 1'i-15'i (bugünü geçmez).
    Luca aralığın aynı ay içinde olmasını istediğinden iki ayrı aralıktır. Döner: (aralıklar, notlar)"""
    return getir_araliklari(ay, yil, 15, bugun)


def getir_araliklari(ay, yil, son_gun=15, bugun=None):
    """Beyan ayının tamamı + sonraki ayın 1'i - son_gun'ü (bugünü geçmez); e-SMM'de son_gun=10. Döner: (aralıklar, notlar)"""
    bugun = bugun or date.today()
    bas, bit = ay_araligi(ay, yil)
    araliklar, notlar = [], []
    if bas > bugun:
        return [], [f"{AYLAR[ay - 1]} {yil} henüz başlamadı; GİB'den getirilmedi."]
    araliklar.append((bas, min(bit, bugun)))
    s_ay, s_yil = (1, yil + 1) if ay == 12 else (ay + 1, yil)
    s_bas = date(s_yil, s_ay, 1)
    if s_bas <= bugun:                          # Aralık döneminde bu aralık yeni yılın Luca döneminde getirilir
        araliklar.append((s_bas, min(date(s_yil, s_ay, son_gun), bugun)))
    return araliklar, notlar


def utts_tablosu(liste):
    tablo = []
    for k in liste:
        tablo.append([str(k.get("belgeTarihi") or ""), str(k.get("plaka") or ""), "Binek" if str(k.get("aracTipi")) == "1" else "Diğer",
                      str(k.get("mukellefVknTckn") or "").strip(), str(k.get("mukellefUnvan") or "").strip(), str(k.get("uttsFisNo") or ""),
                      str(k.get("yakitAdi") or ""), round(_num(k.get("miktar")), 3), round(_num(k.get("birimTutar")), 4),
                      round(_num(k.get("matrah")), 2), str(k.get("vergiOrani") or ""), round(_num(k.get("vergiTutari")), 2),
                      round(_num(k.get("toplamTutar")), 2), str(k.get("odemeTipi") or ""), str(k.get("satisTipi") or ""),
                      str(k.get("fisNo") or ""), str(k.get("ettn") or "")])
    tablo.sort(key=lambda r: (r[0][6:10] + r[0][3:5] + r[0][:2], r[1], r[5]))
    return UTTS_KOLONLAR, tablo


def _utts_calistir(ctx, pg, sirket_id, ay, yil, ad, gunluk, iptal):
    ay_bas, ay_bit = ay_araligi(ay, yil)
    kapsam = f"Belge tarihi {AYLAR[ay - 1]} {yil}; GİB'den getir: {AYLAR[ay - 1]} tamamı + {AYLAR[ay % 12]} 1-15"
    fr = luca.utts_ekrani(pg, sirket_id)
    notlar, hatalar = [], []

    # 1) GİB'den getir (Luca'nın kendi işlevleriyle; çift kayıt önlenir)
    plakalar = luca.utts_plakalar(fr)
    araliklar, a_notlar = utts_araliklari(ay, yil)
    notlar += a_notlar
    gelen = kaydedilen = atlanan = 0
    if not plakalar:
        notlar.append("Luca'da bu firma için UTTS plakası tanımlı değil (UTTS ekranı > plaka tanımları); GİB'den getirilemedi.")
    elif araliklar:
        mevcut = {str(k.get("ettn") or "").strip() for k in luca.utts_liste(fr, date(ay_bas.year - (ay_bas.month == 1), (ay_bas.month - 2) % 12 + 1, 1),
                                                                            date.today())}
        mevcut.discard("")
        adim = 0
        for a_bas, a_bit in araliklar:
            if a_bas.year != yil:                   # Aralık dönemi: Ocak 1-15 yeni yılın Luca dönemine kaydedilmeli
                try:
                    luca.firma_sec(pg, sirket_id, a_bas.year, a_bas.month, gunluk, iptal)
                    fr = luca.utts_ekrani(pg, sirket_id)
                    if not luca.utts_plakalar(fr):
                        raise luca.LucaHatasi(f"{a_bas.year} döneminde UTTS plakası tanımlı değil")
                    mevcut |= {str(k.get("ettn") or "").strip() for k in luca.utts_liste(fr, a_bas, min(date.today(), date(a_bas.year, 1, 31)))}
                    mevcut.discard("")
                except luca.LucaHatasi as e:
                    notlar.append(f"{a_bas:%d.%m}-{a_bit:%d.%m.%Y} getirilemedi ({str(e)[:80]}); {a_bas.year} döneminde ayrıca çalıştırın.")
                    continue
            haftalar = luca.utts_haftalar(fr, a_bas, a_bit)
            toplam = len(haftalar) * len(plakalar)
            gunluk(f"  {ad}: GİB'den {a_bas:%d.%m.%Y} - {a_bit:%d.%m.%Y} ({len(plakalar)} plaka, {len(haftalar)} hafta) getiriliyor…")
            for h in haftalar:
                for p in plakalar:
                    if iptal():
                        raise luca.Iptal("İptal edildi.")
                    adim += 1
                    r = luca.utts_getir(fr, p["plaka"], p.get("binekMi"), h["start"], h["end"], mevcut)
                    mevcut.update(r.get("ettnler") or [])
                    gelen += r["gelen"]
                    kaydedilen += r["kaydedilen"]
                    atlanan += r["atlanan"]
                    if r["hata"] and not re.search(r"bulunama|kayıt yok|bulunmamakta", str(r["hata"]), re.I):
                        hatalar.append(f"{p['plaka']} {h['start'][8:10]}.{h['start'][5:7]}-{h['end'][8:10]}.{h['end'][5:7]}: {str(r['hata'])[:80]}")
                    hatalar += [f"{p['plaka']}: {m[:80]}" for m in r["kayit_hatalari"]]
            gunluk(f"  {ad}: {a_bas:%d.%m}-{a_bit:%d.%m.%Y} tamamlandı ({adim} istek; şimdiye dek {gelen} fiş geldi, {kaydedilen} yeni kaydedildi).")
        if any(a.year != yil for a, _ in araliklar):  # listelemeden önce beyan döneminin Luca dönemine geri dön
            luca.firma_sec(pg, sirket_id, yil, ay, gunluk, iptal)
            fr = luca.utts_ekrani(pg, sirket_id)
        notlar.append(f"GİB'den getir: {len(plakalar)} plaka, " + ", ".join(f"{a:%d.%m}-{b:%d.%m.%Y}" for a, b in araliklar)
                      + f"; {gelen} fiş geldi, {kaydedilen} yeni fiş Luca'ya kaydedildi, {atlanan} fiş zaten Luca'daydı.")

    # 2) Dönem listesi + ünvan sorgulama (yalnız ünvanı boş kayıtlar)
    liste = luca.utts_liste(fr, ay_bas, ay_bit)
    if liste and any(not str(k.get("mukellefUnvan") or "").strip() for k in liste):
        u = luca.utts_unvan_sorgula(fr, sirket_id, liste)
        notlar.append(f"Ünvan sorgulama: {u['yazilan']} fişe istasyon ünvanı yazıldı"
                      + (f"; ünvanı bulunamayan VKN: {', '.join(u['bulunamayan'][:5])}" if u["bulunamayan"] else "") + ".")
        hatalar += [f"ünvan {m[:80]}" for m in u["hatalar"]]
        liste = luca.utts_liste(fr, ay_bas, ay_bit)
    kolonlar, tablo = utts_tablosu(liste)
    if not tablo:
        durum = "hata" if hatalar else "kayit_yok"
        return emukellef._sonuc(ad, kapsam, durum, " ".join(notlar + [f"{AYLAR[ay - 1]} {yil} için Luca'da UTTS fişi yok."]
                                                            + ([f"Sorun: {'; '.join(hatalar[:5])}"] if hatalar else [])), kolonlar), None

    # 3) Özet + Excel (Luca'nın kendi ayrıntılı Excel çıktısı)
    binek = [r for r in tablo if r[2] == "Binek"]
    t_kdv, b_kdv = sum(r[11] for r in tablo), sum(r[11] for r in binek)
    mesaj = (f"{len(tablo)} fiş; matrah {_tl(sum(r[9] for r in tablo))}, KDV {_tl(t_kdv)}, toplam {_tl(sum(r[12] for r in tablo))}. "
             f"Binek araç (Luca plaka tanımına göre): {len(binek)} fiş, KDV {_tl(b_kdv)} — binek araç giderlerinde gider kısıtlaması "
             f"ve KDV indirimi açısından kontrol edin; diğer araçlar {len(tablo) - len(binek)} fiş, KDV {_tl(t_kdv - b_kdv)}.")
    unvansiz = sum(1 for r in tablo if not r[4])
    if unvansiz:
        mesaj += f" {unvansiz} fişte istasyon ünvanı boş."
    fissiz = sum(1 for r in tablo if not r[15])
    mesaj += f" {len(tablo) - fissiz} fiş muhasebeleşmiş, {fissiz} muhasebeleşmemiş."
    dosya = None
    try:
        bayt = luca.utts_excel(ctx, pg, liste)
        if bayt[:2] == b"PK":
            dosya = {"tur": "utts", "bayt": bayt, "bas": ay_bas, "bit": ay_bit}
        else:
            hatalar.append("Luca'nın UTTS Excel'i beklenen biçimde (xlsx) gelmedi; ayrıntılar sonuç dosyasındaki 'Luca UTTS' sayfasında.")
    except luca.LucaHatasi as e:
        hatalar.append(f"Luca UTTS Excel'i alınamadı ({str(e)[:100]}); ayrıntılar sonuç dosyasındaki 'Luca UTTS' sayfasında.")
    sonuc = emukellef._sonuc(ad, kapsam, "hata" if hatalar else "veri",
                             " ".join(notlar + [mesaj] + ([f"Sorun: {'; '.join(hatalar[:5])}"] if hatalar else [])), kolonlar, tablo)
    return sonuc, dosya


# ================================================================ GİB e-SMM (serbest meslek makbuzu) — kullanıcı kararı 12.12.2026
# Akış (tarayici önce Luca'da 'GİB'den Getir' yapar: beyan ayı + sonraki ayın 1-10'u): liste (önceki ay başı – getir sonu) → her makbuzun
# detayı (brüt/KDV/stopaj; salt okunur) → ünvanı '?????' gelenler için 'Unvan Sorgula' (karşı taraf VKN'si detayla doğrulananlar) →
# yeniden liste ('Yenile') → tablo + Excel. Toplamlar yalnız beyan ayı tarihli, kesin iptal olmayan makbuzlardan.
ESMM_KOLONLAR = ["Tarih", "Makbuz no", "VKN/TCKN", "Ünvan", "Brüt", "KDV oranı", "KDV", "GV stopajı", "KDV tevkifatı", "Net ödenecek",
                 "Onay", "Fiş no", "İptal/itiraz", "Dönem", "ETTN", "Kebirde (evrak no)"]


def _r2(x):
    return round(float(x or 0) + 0.0, 2)


def esmm_tutarlari(d):
    """Detaydan tutarlar (her tutar TEK kaynaktan; 'vergi' sözlüğü toplama katılmaz, yalnız yedek): (brüt, KDV oranı metni, KDV, stopaj,
    tevkifat, net) ya da detay yoksa None."""
    if not d:
        return None
    satirlar = d.get("satirlar") or []
    brut = _num(d.get("toplam")) if d.get("toplam") not in (None, "") else sum(_num(x.get("tutar")) for x in satirlar)
    kdv_s = d.get("kdv") or {}
    kdv = sum(_num(v) for v in kdv_s.values()) if kdv_s else sum(_num(x.get("kdvTutar")) for x in satirlar)
    vergi = d.get("vergi") or {}
    stopaj = _num(d.get("stopaj")) if d.get("stopaj") not in (None, "") else _num(vergi.get("0003"))
    tev_s = d.get("tevkifat") or {}
    tevkifat = sum(_num(v) for v in tev_s.values()) if tev_s else sum(_num(x.get("tevkifatTutar")) for x in satirlar)
    oranlar = sorted({str(k).split("_")[0] for k in kdv_s} or {str(x.get("kdvOran")) for x in satirlar if x.get("kdvOran") not in (None, "")})
    oran = ", ".join(f"%{o}" for o in oranlar if o not in ("", "None"))
    return _r2(brut), oran, _r2(kdv), _r2(stopaj), _r2(tevkifat), _r2(brut + kdv - stopaj - tevkifat)


def _esmm_donem(tarih, ay, yil):
    t = _tarih(tarih)
    if t is None:
        return "?"
    if (t.year, t.month) == (yil, ay):
        return "beyan ayı"
    o_ay, o_yil = (12, yil - 1) if ay == 1 else (ay - 1, yil)
    s_ay, s_yil = (1, yil + 1) if ay == 12 else (ay + 1, yil)
    if (t.year, t.month) == (o_yil, o_ay):
        return "önceki ay"
    if (t.year, t.month) == (s_yil, s_ay):
        return "sonraki ay"
    return f"{t:%m.%Y}"


def esmm_anahtari(b):
    """Makbuzun kimliği: ETTN; yoksa (karşı taraf VKN/TCKN, belge no). Belge no TEK BAŞINA kimlik değildir: iki ayrı serbest
    meslek erbabı aynı numarayı kullanabilir."""
    return (str(b.get("ettn") or "").split("#")[0].strip().lower()
            or (str(b.get("alici_vkn_tckn") or "").strip(), str(b.get("belge_numarasi") or "")))


def esmm_tekillestir(liste):
    """Aynı makbuzun (ETTN; yoksa VKN + belge no) tekrar eden satırlarını teke indirir; fiş no dolu olan tutulur. Döner: (liste, mükerrer)"""
    gruplar, sira = {}, []
    for b in liste:
        k = str(b.get("ettn") or "").strip().lower() or (str(b.get("alici_vkn_tckn") or "").strip(), str(b.get("belge_numarasi") or ""))
        if k not in gruplar:
            gruplar[k] = []
            sira.append(k)
        gruplar[k].append(b)
    out = [sorted(gruplar[k], key=lambda b: not str(b.get("fis_no") or "").strip())[0] for k in sira]
    return out, len(liste) - len(out)


def kebir_evraklari(satirlar):
    """Kebir satırlarından evrak no → fiş no'lar (sütun 5 evrak no, 4 fiş no). Elle kesilmiş makbuz fişlerini bulmak için."""
    out = {}
    for r in (satirlar or [])[1:]:
        if len(r) < 6:
            continue
        ev = str(r[5] or "").strip().upper()
        if ev:
            fis = r[4] if r[4] not in (None, "") else r[3]
            fis = str(int(fis)) if isinstance(fis, float) and fis.is_integer() else str(fis or "")
            out.setdefault(ev, set()).add(fis)
    return out


def esmm_tablosu(liste, detaylar, ay, yil, kebir_ev=None):
    """liste: akilli_entegrasyon_listesi satırları; detaylar: {esmm_anahtari: detay}; kebir_ev: kebir_evraklari() (None: kebir yok).
    Döner: (kolonlar, tablo)"""
    tablo = []
    for b in liste:
        no = str(b.get("belge_numarasi") or "")
        t = esmm_tutarlari(detaylar.get(esmm_anahtari(b)))
        brut, oran, kdv, stopaj, tev, net = t if t else ("", "", "", "", "", "")
        unvan = str(b.get("alici_unvan_ad_soyad") or "").strip(" -")
        tablo.append([str(b.get("belge_tarihi") or ""), no, str(b.get("alici_vkn_tckn") or ""), "" if re.fullmatch(r"\?+", unvan) else unvan,
                      brut, oran, kdv, stopaj, tev, net, str(b.get("onay_durumu") or ""), str(b.get("fis_no") or ""), _iptal_metni(b),
                      _esmm_donem(b.get("belge_tarihi"), ay, yil), str(b.get("ettn") or "").split("#")[0],
                      "" if kebir_ev is None else ", ".join(sorted(kebir_ev.get(no.upper(), ())))])
    tablo.sort(key=lambda r: (r[0][6:10] + r[0][3:5] + r[0][:2], r[1]))
    return list(ESMM_KOLONLAR), tablo


def esmm_xlsx(kolonlar, tablo, baslik):
    import io
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "e-SMM"
    ws.append([baslik])
    ws.append(kolonlar)
    for r in tablo:
        ws.append(r)
    tampon = io.BytesIO()
    wb.save(tampon)
    return tampon.getvalue()


def esmm_ozet(tablo, yon, ay, yil, notlar=(), kebir_var=False):
    """Mesaj + durum (saf işlev; testlenir). Döner: (durum, mesaj)."""
    ay_adi = f"{AYLAR[ay - 1]} {yil}"
    beyan = [r for r in tablo if r[13] == "beyan ayı"]
    gecerli = [r for r in beyan if not (r[12] and re.search(r"iptal", r[12], re.I) and not re.search(r"red|ret", r[12], re.I))]
    tutarsiz = [r for r in gecerli if r[4] == ""]
    parca = list(notlar)
    if not beyan:
        durum = "kayit_yok"
        parca.append(f"{ay_adi} tarihli e-SMM makbuzu yok.")
    else:
        durum = "veri"
        t = lambda i: _tl(sum(r[i] for r in gecerli if r[i] != ""))
        fisli = sum(1 for r in beyan if r[11] or r[15])
        parca.append(f"{ay_adi}: {len(beyan)} makbuz" + (f" ({len(beyan) - len(gecerli)} iptal, toplama katılmadı)" if len(beyan) != len(gecerli) else "")
                     + f"; brüt {t(4)}, KDV {t(6)}, GV stopajı {t(7)}" + (f", KDV tevkifatı {t(8)}" if any(r[8] for r in gecerli) else "")
                     + f", net {t(9)}" + (" (KISMİ: tutarı alınamayan makbuz var)" if tutarsiz else "")
                     + f"; {fisli} muhasebeleşmiş, {len(beyan) - fisli} muhasebeleşmemiş"
                     + (" (AE fiş no ya da kebirde evrak no)." if kebir_var else " (yalnız AE fiş no'ya göre; kebir bu koşuda yok, elle kesilmiş fiş "
                        "kontrol edilemedi — luca_kebir ile birlikte çalıştırın)."))
        elle = [r for r in beyan if r[15] and not r[11]]
        if elle:
            parca.append(f"{len(elle)} makbuz kebirde elle kayıtlı (AE'de fiş no boş; e-SMM ekranından YENİDEN muhasebeleştirmeyin): "
                         + ", ".join(f"{r[1]} (fiş {r[15]})" for r in elle[:5]) + ".")
        parca.append("Alış: KDV1 indirim (191) ve MUHSGK serbest meslek stopajı (360) ile karşılaştırın." if yon == "alis" else
                     "Satış: hesaplanan KDV (391) ve 193 peşin ödenen stopaj ile karşılaştırın.")
        if tutarsiz:
            durum = "hata"
            parca.append(f"UYARI: {len(tutarsiz)} makbuzun tutarı Luca'dan alınamadı: " + ", ".join(r[1] for r in tutarsiz[:5]) + ".")
    iptalli = [r for r in tablo if r[12]]
    if iptalli:
        parca.insert(0, f"ACİL: {len(iptalli)} makbuzda iptal/itiraz bilgisi var: " + "; ".join(f"{r[1]} {r[3][:25]} ({r[12]})" for r in iptalli[:5]) + ".")
    disi = [r for r in tablo if r[13] == "önceki ay" and not r[11] and not r[15]]
    if disi:
        parca.insert(0, f"UYARI: önceki ay tarihli {len(disi)} makbuz muhasebeleşmemiş (geç gelmiş olabilir; KDV indirimi ve stopaj dönemini kontrol edin): "
                     + "; ".join(f"{r[0]} {r[1]} {r[3][:25]} brüt {_tl(r[4]) if r[4] != '' else '?'}" for r in disi[:5]) + ".")
    sonraki = [r for r in tablo if r[13] == "sonraki ay"]
    if sonraki:
        parca.append(f"Bilgi: sonraki ay tarihli {len(sonraki)} makbuz listede (bu döneme ait değil, toplama katılmadı).")
    unvansiz = [r for r in tablo if not r[3]]
    if unvansiz:
        parca.append(f"{len(unvansiz)} makbuzda ünvan hâlâ boş (Unvan Sorgula sonuç vermedi).")
    return durum, " ".join(parca)


def _esmm_calistir(ctx, pg, sirket_id, donem_id, ay, yil, yon, ad, gunluk, iptal, yaz=True, kebir=None):
    tur = luca.AE_ESMM_TURLERI[yon]
    araliklar, _ = getir_araliklari(ay, yil, ESMM_SON_GUN)
    ay_bas, ay_bit = ay_araligi(ay, yil)
    l_bas = date(yil - 1, 12, 1) if ay == 1 else date(yil, ay - 1, 1)
    l_bit = max([b for _, b in araliklar] + [ay_bit])
    kapsam = (f"Belge tarihi {AYLAR[ay - 1]} {yil} (liste {l_bas:%d.%m.%Y} - {l_bit:%d.%m.%Y}); GİB'den getir: {AYLAR[ay - 1]} tamamı + "
              f"{AYLAR[ay % 12]} 1-{ESMM_SON_GUN}")
    notlar, hatalar = [], []

    def listele():
        liste = luca.akilli_entegrasyon_listesi(ctx, pg, sirket_id, "esmm_" + yon, l_bas, l_bit, iptal)
        liste = [b for b in liste if str(b.get("entegrasyon_tur") or tur) == tur]
        return esmm_tekillestir(liste)

    liste, mukerrer = listele()
    if not liste:
        kolonlar, tablo = esmm_tablosu([], {}, ay, yil)
        durum, mesaj = esmm_ozet(tablo, yon, ay, yil)
        return emukellef._sonuc(ad, kapsam, durum, mesaj, kolonlar), None

    # detay: beyan ayı makbuzları + muhasebeleşmemiş önceki ay makbuzları (ünvan doğrulaması da bunlardan)
    fr = luca.ae_belge_ekrani(pg, sirket_id, donem_id, tur)
    detaylar, alinamayan = {}, []
    for b in liste:
        dn = _esmm_donem(b.get("belge_tarihi"), ay, yil)
        if dn != "beyan ayı" and (str(b.get("fis_no") or "").strip() or dn != "önceki ay") and not luca._unvansiz(b):
            continue
        if iptal():
            raise luca.Iptal("İptal edildi.")
        d, h = luca.ae_esmm_detay(fr, b, tur, sirket_id, donem_id)
        no = str(b.get("belge_numarasi") or "")
        if d:
            detaylar[esmm_anahtari(b)] = d
        else:
            alinamayan.append(f"{no}: {h}")
        time.sleep(0.3)
    if alinamayan:
        hatalar.append("detay alınamadı: " + "; ".join(alinamayan[:3]))

    # ünvan sorgula: yalnız ünvanı '?????' olan ve VKN'si detayda karşı taraf olarak doğrulanan makbuzlar
    unvansiz = [b for b in liste if luca._unvansiz(b) and str(b.get("alici_vkn_tckn") or "").strip()]
    if unvansiz and not yaz:
        notlar.append(f"{len(unvansiz)} makbuzda ünvan '?????' (GİB'den Getir kapalı olduğundan Unvan Sorgula yapılmadı).")
    elif unvansiz:
        dogru, supheli = set(), set()
        for b in unvansiz:
            d = detaylar.get(esmm_anahtari(b))
            if not d:
                supheli.add(str(b.get("belge_numarasi") or ""))
                continue
            karsi, kendi = (d["tedarikci"], d["musteri"]) if yon == "alis" else (d["musteri"], d["tedarikci"])
            vkn = str(b.get("alici_vkn_tckn") or "").strip()
            if vkn.lstrip("0") == str(karsi.get("vkn") or "").lstrip("0") and vkn.lstrip("0") != str(kendi.get("vkn") or "").lstrip("0"):
                dogru.add(str(b.get("belge_numarasi") or ""))
            else:
                supheli.add(str(b.get("belge_numarasi") or ""))
        dogru -= supheli
        atlanan = sum(1 for b in unvansiz if str(b.get("belge_numarasi") or "") not in dogru)
        if dogru:
            u = luca.ae_unvan_sorgula(fr, tur, sirket_id, donem_id, liste, vkn_izinli=dogru)
            notlar.append(f"Unvan Sorgula: {u['yazilan']} makbuza ünvan yazıldı"
                          + (f"; GİB'de ünvanı bulunamayan VKN/TCKN: {', '.join(u['bulunamayan'][:5])}" if u["bulunamayan"] else "") + ".")
            hatalar += [f"ünvan {m[:80]}" for m in u["hatalar"][:3]]
            if u["yazilan"]:
                liste, mukerrer = listele()             # ekrandaki "Yenile"
        if atlanan:
            notlar.append(f"{atlanan} makbuzda karşı taraf VKN'si detayla doğrulanamadığından ünvan sorgulanmadı.")
    if mukerrer:
        notlar.append(f"{mukerrer} mükerrer satır (aynı ETTN) teke indirildi.")

    kebir_ev = kebir_evraklari(kebir) if kebir is not None else None
    kolonlar, tablo = esmm_tablosu(liste, detaylar, ay, yil, kebir_ev)
    durum, mesaj = esmm_ozet(tablo, yon, ay, yil, notlar, kebir_var=kebir_ev is not None)
    if hatalar:
        mesaj += " Sorun: " + "; ".join(hatalar[:5])
        if durum == "kayit_yok":
            durum = "hata"
    bayt = esmm_xlsx(kolonlar, tablo, f"Luca GİB e-SMM {'Alış' if yon == 'alis' else 'Satış'} — {kapsam}")
    return emukellef._sonuc(ad, kapsam, durum, mesaj, kolonlar, tablo), {"tur": "esmm_" + yon, "bayt": bayt, "bas": l_bas, "bit": l_bit}

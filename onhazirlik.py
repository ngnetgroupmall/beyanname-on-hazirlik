"""Beyanname Ön Hazırlık — E-Mükellef ve Luca'dan dönem verilerini indirir.

Çalıştırma: "Beyanname On Hazirlik.bat" (veya: python -X utf8 onhazirlik.py). Başka bilgisayar için taşınabilir paket: paketle.py
(paket baslat.pyw ile açılır; kayıt klasörü ve firma eşlemesinin yeri için bkz. ayar.py).
Tarayıcı arka planda (penceresiz) çalışır. Giriş gerekirse program kendi giriş penceresini açar: e-posta + şifre
(istenirse bu bilgisayarda Windows hesabına bağlı şifreli saklanır, bkz. giris_kasasi.py) + güvenlik kodu (captcha;
program çözmez, kullanıcı yazar) + E-Mükellef isterse doğrulama kodu. "Tarayıcıyı göster" elle giriş/sorun giderme yedeğidir.
Not: Chrome profili (%LOCALAPPDATA%\\KdvOnHazirlik\\chrome-profil) oturum çerezlerini saklar.
Tam firma listesi E-Mükellef'ten giriş kontrolünde alınır ve %LOCALAPPDATA%\\KdvOnHazirlik\\mukellefler.json'da tutulur.
Firma -> klasör eşlemesi firmalar.json'dadır; tanımsız firmada Başlat'ta sorulur.
E-Mükellef adresi ofise özeldir; ilk açılışta sorulur (ayar.py). İndirilecekler seçimi "Bu seçimi kaydet" ile ayarlara yazılır ve
sonraki açılışta öyle gelir. Taşınabilir paket GitHub'dan kendini günceller (guncelle.py, baslat.pyw).
Luca: Luca sorgusu seçiliyse Başlat'ta Luca girişi istenir (üye no + kullanıcı adı + parola; captcha yok, bkz. luca_kasasi.py);
firmanın Luca'daki karşılığı (luca_sirket_id) tanımlı değilse Luca firma listesinden seçtirilir ve firmalar.json'a yazılır.
"""
import base64
import json
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

KLASOR = Path(__file__).resolve().parent
sys.path.insert(0, str(KLASOR))

import ayar  # noqa: E402
import birikim  # noqa: E402
import cikti  # noqa: E402
import emukellef  # noqa: E402
import giris_kasasi  # noqa: E402
import gunluk_cekim  # noqa: E402
import guncelle  # noqa: E402
import luca_havuz  # noqa: E402
import luca_islem  # noqa: E402
import luca_kasasi  # noqa: E402
import pano  # noqa: E402
import tarayici  # noqa: E402
import totp_kasasi  # noqa: E402
from tarayici import EMK_SORGULARI, FATURA_SORGULARI, LUCA_SORGULARI, SORGULAR, Isci, acil_metni, kisa_sonuc  # noqa: E402
import sistem
import mihsap_kasasi  # noqa: E402
import mihsap_masaustu  # noqa: E402
import onizleme  # noqa: E402

PROGRAM_ADI = "Beyanname Ön Hazırlık"
VERI = sistem.veri_klasoru()
GUNLUK = VERI / "gunluk.txt"
MUKELLEF_ONBELLEK = VERI / "mukellefler.json"
LUCA_FIRMA_ONBELLEK = VERI / "luca_firmalar.json"
LUCA_FIRMA_ONBELLEK2 = VERI / "luca_firmalar_ikinci.json"   # ikinci Luca hesabının (855'li) firma listesi (15.12.2026)
AYARLAR = VERI / "ayarlar.json"
KOMUT_KLASORU = VERI / "komut"               # komut.py buraya istek bırakır (Claude eksik veriyi programdan çalıştırır)
KOMUT_ISTEK, KOMUT_DURUM = KOMUT_KLASORU / "istek.json", KOMUT_KLASORU / "durum.json"
KOMUT_LUCA_KLASORU = KOMUT_KLASORU / "luca"  # komut.py luca: istek başına <kid>.json (paralel Luca işçi havuzu, luca_havuz.py)
FIRMALAR_JSON = ayar.firmalar_json()         # program klasöründe varsa o; yoksa (taşınabilir paket) kullanıcı verisinde
HUKUKI_EK = {"ltd", "ltd.", "limited", "şti", "şti.", "sti", "a.ş", "a.ş.", "a.", "ş.", "anonim", "şirketi", "san", "san.",
             "sanayi", "tic", "tic.", "ticaret", "ve", "dış", "iç", "ithalat", "ihracat", "inşaat", "pazarlama", "ins."}

# ---------------------------------------------------------------- görünüm
YAZI = sistem.yazi_tipi()
R = {"lacivert": "#1f3a5f", "zemin": "#f1f3f6", "kart": "#ffffff", "cizgi": "#d9dde3", "gri": "#6b7785", "acik_gri": "#8a94a3",
     "yazi": "#1f2933", "yesil": "#1a7f37", "yesil_z": "#e8f5ec", "kirmizi": "#b42318", "kirmizi_z": "#fde8e6",
     "mavi": "#1f5fbf", "mavi_z": "#e3edfb", "sari": "#b36b00", "sari_z": "#fff4de", "yok": "#55606e", "yok_z": "#eef0f3",
     "dugme_z": "#f6f8fb", "dugme_k": "#c8d0db", "secili_z": "#dbe7f6"}

# (grup adı, sorgu anahtarları) — sıra ekrandaki sıradır; SOL_GRUPLAR sol sütuna girer
GRUPLAR = [
    ("Beyannameler", ["beyan", "muhsgk", "gecici_kurumlar", "sgk6661", "sgk_giris_cikis"]),
    ("Faturalar", ["efatura_gelen", "efatura_giden", "earsiv", "earsiv_giden", "adina", "iptal_itiraz"]),
    ("Ödemeler ve borç", ["kdv2", "s109", "alindi", "tahsilat", "borc"]),
    ("Satış kanalları", ["okc", "pos", "todeb"]),
    ("İthalat ve araç", ["ithalat", "arac", "arac_gecmis", "arac_alim"]),
    ("GİB yazışmaları", ["bildirim", "karsit", "etebligat"]),
    ("Luca", ["luca_kebir", "luca_mizan_ay", "luca_mizan_yil", "luca_hesap_plani", "luca_ae_alis", "luca_ae_satis", "luca_esmm_alis", "luca_esmm_satis",
              "luca_bordro", "luca_utts"]),
    ("Mihsap", ["mihsap_satis", "mihsap_alis", "mihsap_ent"]),
]
SOL_GRUPLAR = (0, 1, 3, 4)                    # dar ekranda iki sütun — sol: 16 sorgu; sağ (ödemeler, GİB yazışmaları, Luca): 15 sorgu
UC_SUTUN = ((0, 1), (2, 3, 4), (5, 6, 7))        # geniş ekranda üç sütun (alt panel/sonuç kutuları için yer kalsın)
GENIS_EKRAN = 1500                            # ekran bu genişlikteyse pencere genişler ve sorgular üç sütuna dizilir
_gruplu = {k for _, ks in GRUPLAR for k in ks}
_diger = [k for k, _ in SORGULAR if k not in _gruplu]
if _diger:                                   # yeni eklenen sorgu gruba konmadıysa kaybolmasın
    GRUPLAR.append(("Diğer", _diger))
KISA_AD = {"beyan": "Önceki dönem KDV1 / KDV2", "muhsgk": "MUHSGK", "gecici_kurumlar": "Geçici / kurumlar vergisi", "sgk6661": "SGK 6661 asgari ücret desteği",
           "sgk_giris_cikis": "SGK işe giriş / çıkış bildirgeleri", "efatura_gelen": "Gelen e-fatura", "efatura_giden": "Giden e-fatura",
           "earsiv": "Gelen e-arşiv", "earsiv_giden": "Giden e-arşiv", "adina": "Adına düzenlenenler", "iptal_itiraz": "E-arşiv iptal / itiraz",
           "kdv2": "KDV2 ödemesi (4017)", "s109": "109 sorumlu sıfatıyla KDV", "alindi": "Ödeme / alındı", "tahsilat": "GİB tahsilat bilgileri",
           "borc": "Vergi borcu", "okc": "ÖKC (Z raporu)", "pos": "POS tahsilatı", "todeb": "TÖDEB", "ithalat": "İthalde ödenen KDV",
           "arac": "Araçlar (mevcut)", "arac_gecmis": "Araçlar (geçmiş)", "arac_alim": "Araç alım / satım",
           "bildirim": "Bildirimlerim", "karsit": "Karşıt inceleme tutanakları", "etebligat": "E-tebligatlar",
           "luca_kebir": "Defteri Kebir", "luca_mizan_ay": "Mizan (seçilen ay)", "luca_mizan_yil": "Mizan (01.01 – ay sonu)",
           "luca_hesap_plani": "Hesap planı",
           "luca_ae_alis": "Akıllı Ent. alış belgeleri", "luca_ae_satis": "Akıllı Ent. satış belgeleri", "luca_bordro": "Bordro dökümü",
           "luca_utts": "UTTS akaryakıt (GİB'den getir)", "luca_esmm_alis": "e-SMM alış makbuzları (GİB'den getir)",
           "luca_esmm_satis": "e-SMM satış makbuzları (GİB'den getir)",
           "mihsap_satis": "Z raporları / satış belgeleri", "mihsap_alis": "Alış fişleri (kâğıt)", "mihsap_ent": "Entegratör red / iptal"}
# KDV işinde gerekmeyen sorgular (kullanıcı kararı 10.12.2026): varsayılanda işaretsiz; bordro/6661/alındı MUHSGK'da istenir
# luca_esmm_satis: e-SMM satışı her firmada olmaz, varsayılanda işaretsiz; alış her firmada çalışır (kullanıcı kararı 12.12.2026)
KDV_DISI = ("luca_bordro", "sgk6661", "sgk_giris_cikis", "alindi", "tahsilat", "luca_esmm_satis", "gecici_kurumlar")
HAZIR = [("KDV (varsayılan)", [k for k, _ in SORGULAR if k not in KDV_DISI]),
         ("MUHSGK", [k for k in ("muhsgk", "luca_bordro", "sgk6661", "sgk_giris_cikis", "alindi", "luca_kebir", "luca_esmm_alis")
                     if k in dict(SORGULAR)]),
         ("Tümü", [k for k, _ in SORGULAR]), ("Yalnız faturalar", GRUPLAR[1][1]),
         ("Beyanname + ödemeler", GRUPLAR[0][1] + GRUPLAR[2][1]), ("Yalnız GİB yazışmaları", GRUPLAR[5][1]),
         ("Yalnız Luca", GRUPLAR[6][1]), ("Luca hariç", [k for k, _ in SORGULAR if k not in LUCA_SORGULARI]), ("Hiçbiri", [])]
# durum -> (yazı rengi, zemin, sembol)
DURUM_STIL = {"bekliyor": (R["acik_gri"], R["kart"], "○"), "calisiyor": (R["mavi"], R["mavi_z"], "●"),
              "veri": (R["yesil"], R["yesil_z"], "✓"), "kayit_yok": (R["yok"], R["yok_z"], "✓"),
              "hata": (R["kirmizi"], R["kirmizi_z"], "✕"), "calistirilmadi": (R["acik_gri"], R["yok_z"], "–"),
              "acil": ("#ffffff", R["kirmizi"], "!")}
BITEN = ("veri", "kayit_yok", "hata", "calistirilmadi")
# önceki indirmeden gelen sonuç (zeminsiz, eğik): durum -> (yazı rengi, sembol)
ONCEKI_STIL = {"veri": (R["yesil"], "✓"), "kayit_yok": (R["yok"], "✓"), "hata": (R["kirmizi"], "✕"), "calistirilmadi": (R["acik_gri"], "–")}
OTURUM_SAAT = 8          # programda son işlemden sonra arka plan giriş denetiminin (oturumu açık tutan) süreceği saat
# Luca girişi programın içinden yapılır mı? Hayır (kullanıcı kararı 19.11.2026): Luca'nın geçiş sayfası gizli tarayıcıda sunucu hatası
# veriyor (LUCA_NOTLARI.md), bu yüzden Luca'ya görünür tarayıcı penceresinden elle girilir. True yapılırsa program içi giriş formu döner.
# İstisna (kullanıcı kararı 27.11.2026): kayıtlı Luca hesabının Authenticator anahtarı tanımlıysa (totp_kasasi.py) giriş programın içinden
# yapılır: işçi girişi GÖRÜNÜR pencerede yapar, "İki Aşamalı Doğrulama" kodunu program üretip bir kez gönderir, paketi kendisi açar.
LUCA_PROGRAM_ICI_GIRIS = False

# Önceki indirme notu (kullanıcı isteği 20.11.2026): seçilen firma + dönemde daha önce indirilmiş veri ekranda not olarak ve sorgu
# kutularının yanında (tarihli, eğik yazıyla) görünür. Veri dönem klasöründeki sonuç dosyalarından arka planda okunur; sade özet,
# sonuç dosyaları değişmedikçe önbellekten gelir. Aynı anda tek okuma yapılır (_ONCEKI_KILIT).
_ONCEKI_ONBELLEK = {}
_ONCEKI_KILIT = threading.Lock()


def _onceki_sadele(birlesik):
    ad_anahtar = {ad: a for a, ad in SORGULAR}
    sonuclar, fatura = {}, 0
    for s in birlesik:
        a = ad_anahtar.get(s.get("sorgu"))
        if not a:
            continue                                # programdan kaldırılmış / adı değişmiş sorgu
        z = str(s.get("sorgu_zamani") or "")
        sonuclar[a] = {"durum": s["durum"], "kisa": kisa_sonuc(a, s), "mesaj": str(s.get("mesaj") or ""), "kapsam": str(s.get("kapsam") or ""),
                       "zaman": z, "gun": z[:5] if len(z) >= 5 else "?", "acil": s["durum"] == "veri" and bool(acil_metni(s)),
                       "son_deneme": s.get("son_deneme")}
        if a in FATURA_SORGULARI and s["durum"] == "veri":
            fatura += len(s.get("satirlar") or [])
        if a == "kdv2" and s["durum"] == "veri":     # vergi dönemine göre 4017 ödemeleri (pano 'Ödendi' için)
            k = list(s.get("kolonlar") or [])
            if "Vergi dönemi" in k and "Tutar" in k:
                i, t, odeme = k.index("Vergi dönemi"), k.index("Tutar"), {}
                for r in s.get("satirlar") or []:
                    try:
                        odeme[str(r[i]).strip()] = odeme.get(str(r[i]).strip(), 0.0) + float(r[t] or 0)
                    except (TypeError, ValueError, IndexError):
                        continue
                sonuclar[a]["odemeler"] = odeme
    return {"sonuclar": sonuclar, "fatura": fatura}


def firma_kimligi(t, tum=()):
    """birikim.onceki_sonuclar için firma kimliği: E-Mükellef no (aynı VKN'nin öteki kayıtlarıyla birlikte; tasfiye) + VKN."""
    vkn = vkn_sade(t.get("vkn"))
    idler = sorted({t["id"]} | {x["id"] for x in tum if vkn and vkn_sade(x.get("vkn")) == vkn})
    return {"emukellef_id": idler, "vkn": t.get("vkn") or ""}


def onceki_durumu(klasor, ay, yil, kimlik=None):
    """Seçilen firma/dönemin önceki indirmeleri (arayüz için sade): sonuclar = sorgu anahtarı -> {durum, kisa, mesaj, kapsam, zaman,
    gun, acil, son_deneme}; kayit (okunabilen sonuç dosyası sayısı), son (en son kayıtlı sorgu zamanı), fatura, ozet, donem_klasoru;
    dosya (dönem klasöründeki dosya sayısı; yalnız alınmış sonuç yoksa sayılır).
    kimlik (firma_kimligi): aynı klasör başka bir firmaya da tanımlıysa onun sonuç dosyaları katılmaz (bkz. birikim.onceki_sonuclar)."""
    d = birikim.donem_dosyalari(klasor, yil, ay)
    v = {"klasor_var": d["klasor_var"], "donem_var": d["donem_var"], "donem_klasoru": d["donem_klasoru"], "ozet": d["ozet"],
         "beyanname": d["beyanname"], "kayit": 0, "son": "", "sonuclar": {}, "fatura": 0, "dosya": 0}
    if not d["donem_var"]:
        return v
    if d["jsonlar"]:
        anahtar = d["donem_klasoru"].casefold() + ("|" + repr(sorted(kimlik.items())) if kimlik else "")
        k = _ONCEKI_ONBELLEK.get(anahtar)
        if d["imza"] is not None and k is not None and k[0] == d["imza"]:
            ozet = k[1]
        else:
            birlesik, son, kayit = birikim.donem_sonuclari(klasor, yil, ay, [ad for _, ad in SORGULAR], kimlik=kimlik)
            ozet = _onceki_sadele(birlesik) | {"son": son, "kayit": kayit}
            if d["imza"] is not None:
                _ONCEKI_ONBELLEK.pop(anahtar, None)
                _ONCEKI_ONBELLEK[anahtar] = (d["imza"], ozet)
                while len(_ONCEKI_ONBELLEK) > 40:   # en eski kayıt atılır
                    _ONCEKI_ONBELLEK.pop(next(iter(_ONCEKI_ONBELLEK)))
        v.update(ozet)
    if not any(o["durum"] in ("veri", "kayit_yok", "hata") for o in v["sonuclar"].values()):
        v["dosya"] = birikim.dosya_sayisi(d["donem_klasoru"])     # alınmış sonuç yoksa: klasörde elle konmuş dosya var mı
    return v


# ================================================================ yardımcılar
def tek_kopya_kilidi():
    """Programın ikinci kopyasını engeller (aynı Chrome profili iki kez açılamaz)."""
    VERI.mkdir(parents=True, exist_ok=True)
    f = open(VERI / "program.lock", "a+")
    try:
        sistem.dosya_kilidi(f)
    except OSError:
        return None
    return f


def luca_hesabi(t):
    """Firma kaydının Luca hesabı: "ikinci" (855'li hesap) ya da "ana"."""
    return "ikinci" if (t or {}).get("luca_hesap") == "ikinci" else "ana"


def norm(s):
    """Türkçe harf ve büyük/küçük harf duyarsız arama anahtarı."""
    s = str(s or "").replace("İ", "i").replace("I", "ı").lower()
    return s.translate(str.maketrans("çğıöşüâîû", "cgiosuaiu"))


def json_oku(yol, varsayilan):
    try:
        return json.loads(Path(yol).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return varsayilan


def eslesme_oku():
    """Firma eşlemesi (firmalar.json) -> (veri, hata). Dosya yoksa boş eşleme. Dosya VAR ama okunamıyorsa (bozuk) hata metni döner:
    çağıran taraf böyle bir dosyanın üzerine YAZMAZ (eşlemeler kaybolmasın)."""
    yol = Path(FIRMALAR_JSON)
    if not yol.exists():
        return {"firmalar": []}, None
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
        if not isinstance(veri, dict) or not isinstance(veri.get("firmalar", []), list):
            raise ValueError("beklenen yapı yok")
        temiz = []                                  # yalnız geçerli kayıtlar: sözlük + tam sayı emukellef_id (çöp satır patlatmasın)
        for x in veri.get("firmalar", []):
            if not isinstance(x, dict):
                continue
            try:
                if x.get("emukellef_id") is not None:
                    int(x["emukellef_id"])
            except (TypeError, ValueError):
                continue
            temiz.append(x)
        veri["firmalar"] = temiz
        return veri, None
    except (OSError, ValueError) as e:
        return {"firmalar": []}, f"Firma eşleme dosyası okunamıyor ({yol}): {type(e).__name__}. Dosya düzeltilmeden yeni eşleme kaydedilmez."


def json_yaz(yol, veri):
    yol = Path(yol)
    yol.parent.mkdir(parents=True, exist_ok=True)
    gecici = yol.with_name(yol.name + ".tmp")
    gecici.write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(gecici, yol)          # kendi ayar dosyamız: güvenli değiştirme


def unvan_sade(unvan):
    return re.sub(r"^z+\.\s*", "", str(unvan or ""), flags=re.I).strip()


def kisa_ad_oner(unvan):
    u = unvan_sade(unvan)
    kelimeler = []
    for k in u.split():
        if norm(k) in {norm(x) for x in HUKUKI_EK}:
            break
        kelimeler.append(k)
        if len(kelimeler) == 3:
            break
    return " ".join(kelimeler) or u[:30]


def klasor_oner(unvan, klasorler):
    u = norm(unvan_sade(unvan))
    bas = [k for k in klasorler if u.startswith(norm(k))]
    if bas:
        return max(bas, key=len)
    ic = [k for k in klasorler if re.search(r"\b" + re.escape(norm(k)) + r"\b", u)]
    return max(ic, key=len) if ic else ""


def vkn_sade(v):
    """Karşılaştırma için VKN/TCKN: yalnız rakamlar, baştaki sıfırlar atılır (bazı kaynaklar baştaki sıfırı yazmaz)."""
    return "".join(c for c in str(v or "") if c.isdigit()).lstrip("0")


def otomatik_klasor(t, klasorler):
    """Klasörü tanımsız firmanın otomatik (unvandan) eşleneceği MEVCUT klasör; yoksa ''."""
    return t.get("klasor_oneri") if t.get("klasor_oneri") in klasorler else klasor_oner(t["unvan"], klasorler)


def klasor_cakismasi(t, klasor, kayitlar, tum, klasorler):
    """Otomatik klasör eşlemesi (komut yolu; pencere açılamaz) güvenli mi -> sakınca nedeni (str) ya da ''.
    kayitlar: firmalar.json kayıtları; tum: firma listesi (mükellef listesi + eşleme); klasorler: mevcut firma klasörleri.
      1) Klasör, VKN'si FARKLI (ya da bilinmeyen) başka bir kayda tanımlıysa atanmaz. Aynı VKN'nin iki E-Mükellef kaydı
         (ör. tasfiye hâlindeki firma) aynı klasörü meşru olarak paylaşır: denetim kayıt no ile değil VKN ile yapılır.
      2) Aynı klasöre, klasörü tanımsız başka (farklı VKN'li) firma(lar) da unvandan uyuyorsa hangisinin olduğu bilinemez: atanmaz."""
    vkn = vkn_sade(t.get("vkn"))
    liste_vkn = {x["id"]: vkn_sade(x.get("vkn")) for x in tum}
    anahtar = str(klasor).casefold()
    for x in kayitlar:
        try:
            mid = int(x.get("emukellef_id") or 0)
        except (TypeError, ValueError):
            continue
        if mid == t["id"] or str(x.get("klasor") or "").casefold() != anahtar:
            continue
        diger = vkn_sade(x.get("vkn")) or liste_vkn.get(mid, "")
        if not (vkn and diger and vkn == diger):
            return (f"'{klasor}' klasörü başka bir firmaya tanımlı ({x.get('ad') or x.get('unvan') or mid}, "
                    f"VKN {x.get('vkn') or diger or 'bilinmiyor'}; bu firmanın VKN'si {t.get('vkn') or 'bilinmiyor'})")
    kn = norm(klasor)
    diger = [x for x in tum if x["id"] != t["id"] and not x.get("klasor") and not (vkn and vkn_sade(x.get("vkn")) == vkn)
             and (x.get("klasor_oneri") == klasor or kn in norm(x["unvan"])) and otomatik_klasor(x, klasorler) == klasor]
    if diger:
        return (f"'{klasor}' klasörüne unvanı uyan {len(diger) + 1} eşlenmemiş firma var ("
                + ", ".join(unvan_sade(x["unvan"])[:30] for x in diger[:3]) + ("…" if len(diger) > 3 else "") + ")")
    return ""


def vkn_engeli(t):
    """Kayıtlı eşlemenin (firmalar.json) VKN'si mükellef listesindeki VKN ile çelişiyorsa sorgu engeli metni, yoksa ''.
    Eşleme silinmez; kullanıcı düzeltene kadar bu firmada sorgu / indirme / Luca işi başlatılmaz."""
    u = (t or {}).get("vkn_uyusmazligi")
    if not u:
        return ""
    return (f"VKN uyuşmazlığı ({u}): kayıtlı klasör / Luca eşlemesi başka bir mükellefe ait olabilir, işlem yapılmadı. "
            "Firma aynıysa firmalar.json kaydındaki VKN'yi düzeltin; değilse bu kaydın klasör ve Luca eşlemesini yeniden tanımlayın")


def mevcut_klasorler():
    try:
        return sorted((p.name for p in cikti.FIRMALAR.iterdir() if p.is_dir() and not p.name.startswith("_")), key=norm)
    except OSError:
        return []


def eposta_maske(e):
    ad, _, alan = str(e or "").partition("@")
    return (ad[:2] + "•••@" + alan) if alan else (ad[:2] + "•••")


def kart(ust, ic_pay=(12, 9)):
    """Beyaz, ince çerçeveli kutu -> (dış çerçeve, içerik çerçevesi)."""
    dis = tk.Frame(ust, bg=R["kart"], highlightbackground=R["cizgi"], highlightcolor=R["cizgi"], highlightthickness=1)
    ic = tk.Frame(dis, bg=R["kart"])
    ic.pack(fill="both", expand=True, padx=ic_pay[0], pady=ic_pay[1])
    return dis, ic


def baslik(ust, metin, no=None):
    f = tk.Frame(ust, bg=R["kart"])
    if no is not None:
        tk.Label(f, text=str(no), bg=R["lacivert"], fg="white", font=(YAZI, 8, "bold"), width=2).pack(side="left", padx=(0, 7))
    tk.Label(f, text=metin, bg=R["kart"], fg=R["lacivert"], font=(YAZI, 9, "bold")).pack(side="left")
    return f


def dugme(ust, metin, komut, ana=False, kucuk=False, zemin=None):
    """Düz, ince kenarlı düğme. Dönen çerçevenin .d özelliği asıl tk.Button'dır."""
    kenar = R["lacivert"] if (ana or not kucuk) else R["dugme_k"]
    c = tk.Frame(ust, bg=kenar)
    b = tk.Button(c, text=metin, command=komut, relief="flat", bd=0, cursor="hand2",
                  bg=R["lacivert"] if ana else (zemin or (R["dugme_z"] if kucuk else R["kart"])),
                  fg="white" if ana else R["lacivert"], activebackground=R["secili_z"], activeforeground=R["lacivert"],
                  disabledforeground=R["acik_gri"], font=(YAZI, 9, "bold" if (ana or not kucuk) else "normal"),
                  padx=10 if not kucuk else 8, pady=4 if not kucuk else 1)
    b.pack(padx=1, pady=1)
    c.d = b
    return c


# ================================================================ klasör eşleme penceresi
SECIM_ANAHTARI = "indirilecekler"
SECIM_SURUMU = 3              # 2: KDV dışı sorgular (KDV_DISI) varsayılanda ve eski kayıtlarda işaretsiz (11.12.2026)
                              # 3: luca_esmm_satis eski kayıtlarda da işaretsiz (12.12.2026)


def secim_kaydi_oku(ayarlar):
    """Ayarlardaki kayıtlı "İndirilecekler" seçimi -> {secili, bilinen, earsiv_gib, pdf, tarih, goc} ya da kayıt yoksa/bozuksa None.
    Sürümü SECIM_SURUMU'ndan eski kayıtta KDV_DISI sorgular seçimden çıkarılır (goc=True; çağıran kaydı yeni sürümle yazar)."""
    k = ayarlar.get(SECIM_ANAHTARI) if isinstance(ayarlar, dict) else None
    if not isinstance(k, dict) or not isinstance(k.get("secili"), list) or not isinstance(k.get("bilinen"), list):
        return None
    gecerli = {a for a, _ in SORGULAR}
    secili = [a for a in k["secili"] if a in gecerli]
    surum = k["surum"] if isinstance(k.get("surum"), int) else 0
    goc = surum < SECIM_SURUMU
    if surum < 2:
        secili = [a for a in secili if a not in KDV_DISI]
    elif surum < 3:                                 # yalnız yeni eklenen; kullanıcının bordro vb. seçimine dokunulmaz
        secili = [a for a in secili if a != "luca_esmm_satis"]
    return {"secili": secili, "bilinen": [a for a in k["bilinen"] if a in gecerli],
            "earsiv_gib": bool(k.get("earsiv_gib", True)), "pdf": bool(k.get("pdf", False)), "tarih": str(k.get("tarih") or "")[:10],
            "goc": goc}


def secim_baslangici(kayit):
    """Sorgu anahtarı -> açılışta işaretli mi. Kayıt varsa o; kayıtta bilinmeyen (sonradan eklenen) sorgu ve kayıt yokken varsayılan:
    KDV_DISI dışındakiler işaretli. ('evrak' — GİB Gelen Evraklar — çalışmadığı için programdan kaldırıldı; kullanıcı kararı 27.11.2026.)"""
    return {a: ((a in kayit["secili"]) if kayit and a in kayit["bilinen"] else a not in KDV_DISI) for a, _ in SORGULAR}


def adres_sor(ust, mevcut=None):
    """E-Mükellef adresini sorar -> 'https://<sunucu>' ya da vazgeçilirse None. ust: Tk kökü (gizli olabilir)."""
    p = tk.Toplevel(ust)
    p.title("E-Mükellef adresi")
    p.resizable(False, False)
    p.configure(bg=R["kart"])
    sonuc = []
    ana = tk.Frame(p, bg=R["kart"], padx=18, pady=14)
    ana.pack(fill="both", expand=True)
    tk.Label(ana, text="E-Mükellef adresiniz", bg=R["kart"], fg=R["lacivert"], font=(YAZI, 13, "bold")).pack(anchor="w")
    tk.Label(ana, text="Ofisinizin E-Mükellef'e girdiği adresi yazın (tarayıcının adres çubuğundaki adres).\n"
                       "Örnek:  ofisadi.emukellef.org   — yalnız 'ofisadi' yazmanız da yeterlidir.",
             bg=R["kart"], fg=R["gri"], font=(YAZI, 9), justify="left").pack(anchor="w", pady=(2, 10))
    giris = ttk.Entry(ana, width=46, font=(YAZI, 11))
    giris.insert(0, (mevcut or "").replace("https://", ""))
    giris.pack(anchor="w")
    mesaj = tk.Label(ana, text="", bg=R["kart"], fg=R["kirmizi"], font=(YAZI, 9))
    mesaj.pack(anchor="w", pady=(6, 0))

    def tamam(*_):
        adres = ayar.adres_duzelt(giris.get())
        if not adres:
            mesaj.configure(text="Adres anlaşılamadı. Örnek: ofisadi.emukellef.org")
            return
        sonuc.append(adres)
        p.destroy()
    alt = tk.Frame(ana, bg=R["kart"])
    alt.pack(fill="x", pady=(10, 0))
    dugme(alt, "Kaydet", tamam, ana=True).pack(side="left")
    dugme(alt, "Vazgeç", p.destroy).pack(side="left", padx=(8, 0))
    giris.bind("<Return>", tamam)
    p.bind("<Escape>", lambda e: p.destroy())
    p.update_idletasks()
    p.geometry(f"+{max(0, (p.winfo_screenwidth() - p.winfo_reqwidth()) // 2)}+{max(0, (p.winfo_screenheight() - p.winfo_reqheight()) // 3)}")
    p.lift()
    p.attributes("-topmost", True)
    p.after(300, lambda: p.attributes("-topmost", False))
    giris.focus_force()
    p.grab_set()
    ust.wait_window(p)
    return sonuc[0] if sonuc else None


class KlasorPenceresi(tk.Toplevel):
    def __init__(self, ust, kayit):
        super().__init__(ust)
        self.title("Firma klasörü")
        self.resizable(False, False)
        self.sonuc = None
        self.kayit = kayit
        klasorler = mevcut_klasorler()
        cerceve = ttk.Frame(self, padding=12)
        cerceve.pack(fill="both", expand=True)
        ttk.Label(cerceve, text=kayit["unvan"], font=(YAZI, 10, "bold")).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(cerceve, text=f"E-Mükellef no {kayit['id']}   VKN {kayit.get('vkn') or '—'}", foreground="#555").grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))
        ttk.Label(cerceve, text="Dosya adlarında kısa ad:").grid(row=2, column=0, sticky="w")
        self.ad = ttk.Entry(cerceve, width=40)
        self.ad.insert(0, kayit.get("ad") or kisa_ad_oner(kayit["unvan"]))
        self.ad.grid(row=2, column=1, sticky="w", pady=2)
        ttk.Label(cerceve, text="Firmalar altındaki klasör:").grid(row=3, column=0, sticky="w")
        self.klasor = ttk.Combobox(cerceve, width=38, values=klasorler)
        self.klasor.set(klasor_oner(kayit["unvan"], klasorler) or kayit.get("klasor_oneri") or kisa_ad_oner(kayit["unvan"]))
        self.klasor.grid(row=3, column=1, sticky="w", pady=2)
        ttk.Label(cerceve, text="Listeden mevcut klasörü seçin; yoksa yeni ad yazın (onayınızla açılır).",
                  foreground="#777").grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 8))
        d = ttk.Frame(cerceve)
        d.grid(row=5, column=0, columnspan=2, sticky="e")
        ttk.Button(d, text="Kaydet", command=self._kaydet).pack(side="left", padx=4)
        ttk.Button(d, text="Vazgeç", command=self.destroy).pack(side="left")
        self.transient(ust)
        self.grab_set()
        self.ad.focus_set()

    def _kaydet(self):
        ad, klasor = self.ad.get().strip(), self.klasor.get().strip()
        if not ad or not klasor or any(c in ad + klasor for c in '\\/:*?"<>|'):
            messagebox.showwarning("Geçersiz ad", "Kısa ad ve klasör adı boş olamaz ve \\ / : * ? \" < > | içeremez.", parent=self)
            return
        yol = cikti.FIRMALAR / klasor
        if not yol.is_dir():
            if not messagebox.askyesno("Yeni firma klasörü", f"{yol}\nklasörü yok. Açılsın mı?", parent=self):
                return
            try:
                if not Path(cikti.FIRMALAR).is_dir():       # kök yoksa kendiliğinden açılmaz (yanlış yere klasör kurulmasın)
                    raise OSError("kayıt klasörüne erişilemiyor")
                yol.mkdir()
            except OSError as e:
                messagebox.showerror("Klasör açılamadı", f"{yol}\n\n{e}", parent=self)
                return
        self.sonuc = {"ad": ad, "klasor": klasor}
        self.destroy()


# ================================================================ giriş penceresi
class LucaFirmaPenceresi(tk.Toplevel):
    """Firmanın Luca'daki karşılığını seçtirir (iki Luca hesabının listesi; yazarak aranır). sonuc: (sirket_id, ad, hesap) ya da None."""

    def __init__(self, ust, kayit, luca_firmalar, luca_firmalar2=()):
        super().__init__(ust)
        self.title("Luca firması")
        self.resizable(False, False)
        self.configure(bg=R["kart"])
        self.sonuc = None
        self.tum = [(str(i), str(a), "ana") for i, a in luca_firmalar] + [(str(i), str(a), "ikinci") for i, a in luca_firmalar2]
        ana = tk.Frame(self, bg=R["kart"], padx=16, pady=14)
        ana.pack(fill="both", expand=True)
        tk.Label(ana, text=unvan_sade(kayit["unvan"]), bg=R["kart"], fg=R["yazi"], font=(YAZI, 10, "bold"), wraplength=440,
                 justify="left").pack(anchor="w")
        tk.Label(ana, text="Bu firmanın Luca'daki karşılığını seçin (bir kez sorulur, firmalar.json'a kaydedilir)."
                 + ("" if luca_firmalar2 else "\nİkinci Luca hesabının (855'li) firmaları, o hesaba bir kez giriş yapılınca listelenir."),
                 bg=R["kart"], fg=R["gri"], font=(YAZI, 9), wraplength=440, justify="left").pack(anchor="w", pady=(0, 8))
        self.ara = ttk.Entry(ana, width=58)
        self.ara.pack(anchor="w")
        lc = tk.Frame(ana, bg=R["kart"])
        lc.pack(fill="x", pady=(6, 0))
        self.liste = tk.Listbox(lc, height=12, width=58, exportselection=False, activestyle="dotbox", font=(YAZI, 9))
        kay = ttk.Scrollbar(lc, orient="vertical", command=self.liste.yview)
        self.liste.config(yscrollcommand=kay.set)
        self.liste.pack(side="left")
        kay.pack(side="left", fill="y")
        self.bilgi = tk.Label(ana, text="", bg=R["kart"], fg=R["acik_gri"], font=(YAZI, 8))
        self.bilgi.pack(anchor="w", pady=(4, 0))
        alt = tk.Frame(ana, bg=R["kart"])
        alt.pack(fill="x", pady=(10, 0))
        dugme(alt, "Seç", self._sec, ana=True).pack(side="left", padx=(0, 6))
        dugme(alt, "Vazgeç", self.destroy).pack(side="left")
        self.ara.bind("<KeyRelease>", self._suz)
        self.ara.bind("<Return>", lambda e: self._sec())
        self.ara.bind("<Down>", lambda e: (self.liste.focus_set(), self.liste.selection_set(0)) if self.gorunen else None)
        self.liste.bind("<Double-Button-1>", lambda e: self._sec())
        self.liste.bind("<Return>", lambda e: self._sec())
        self.bind("<Escape>", lambda e: self.destroy())
        oneri = (kayit.get("ad") or kisa_ad_oner(kayit["unvan"]) or "").split()
        self.ara.insert(0, oneri[0] if oneri else "")
        self.gorunen = []
        self._suz()
        if not self.gorunen:                        # öneri tutmadıysa tam listeyi göster
            self.ara.delete(0, "end")
            self._suz()
        self.transient(ust)
        self.update_idletasks()
        self.geometry(f"+{ust.winfo_rootx() + 380}+{ust.winfo_rooty() + 120}")
        self.grab_set()
        self.ara.focus_set()
        self.ara.select_range(0, "end")

    def _suz(self, event=None):
        if event is not None and event.keysym in ("Down", "Up", "Return"):
            return
        parcalar = norm(self.ara.get().strip()).split()
        self.gorunen = [x for x in self.tum if all(pc in norm(x[1]) for pc in parcalar)]
        self.liste.delete(0, "end")
        for _, ad, hesap in self.gorunen:
            self.liste.insert("end", ad + ("      [Luca 2. hesap]" if hesap == "ikinci" else ""))
        if len(self.gorunen) == 1:
            self.liste.selection_set(0)
        self.bilgi.configure(text=f"{len(self.gorunen)} / {len(self.tum)} Luca firması")

    def _sec(self):
        s = self.liste.curselection()
        if not s and len(self.gorunen) == 1:
            s = (0,)
        if not s:
            self.bilgi.configure(text="Listeden bir firma seçin.", fg=R["kirmizi"])
            return
        self.sonuc = self.gorunen[s[0]]
        self.destroy()


class SikFirmaPenceresi(tk.Toplevel):
    """Sık kullanılan firmaları seçer: solda arama + tüm firmalar, sağda seçilenler. sonuc: id listesi (sırayla) ya da None."""

    def __init__(self, ust, tum, idler):
        super().__init__(ust)
        self.tum = tum
        self.secilen = [i for i in idler if any(t["id"] == i for t in tum)]
        self.sonuc = None
        self.title("Sık kullanılan firmalar")
        self.configure(bg=R["kart"])
        ana = tk.Frame(self, bg=R["kart"], padx=16, pady=12)
        ana.pack(fill="both", expand=True)
        tk.Label(ana, text="Sık kullanılan firmalar", bg=R["kart"], fg=R["lacivert"], font=(YAZI, 13, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
        tk.Label(ana, text="Toplu sorguda bu firmalar sırayla sorgulanır. Çift tıklayarak ekleyip çıkarabilirsiniz.", bg=R["kart"], fg=R["gri"],
                 font=(YAZI, 9)).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self.ara = ttk.Entry(ana)
        self.ara.grid(row=2, column=0, sticky="we")
        self.ara.bind("<KeyRelease>", lambda e: self._ciz())
        self.sayi = tk.Label(ana, text="", bg=R["kart"], fg=R["gri"], font=(YAZI, 9), anchor="w")
        self.sayi.grid(row=2, column=2, sticky="w")
        self.sol = tk.Listbox(ana, width=52, height=18, selectmode="extended", exportselection=False, font=(YAZI, 9))
        self.sag = tk.Listbox(ana, width=44, height=18, selectmode="extended", exportselection=False, font=(YAZI, 9))
        self.sol.grid(row=3, column=0, sticky="nsew", pady=(4, 0))
        self.sag.grid(row=3, column=2, sticky="nsew", pady=(4, 0))
        orta = tk.Frame(ana, bg=R["kart"])
        orta.grid(row=3, column=1, padx=8)
        dugme(orta, "Ekle →", self._ekle, kucuk=True).pack(pady=(0, 6))
        dugme(orta, "← Çıkar", self._cikar, kucuk=True).pack()
        self.sol.bind("<Double-Button-1>", lambda e: self._ekle())
        self.sol.bind("<Return>", lambda e: self._ekle())
        self.sag.bind("<Double-Button-1>", lambda e: self._cikar())
        self.sag.bind("<Delete>", lambda e: self._cikar())
        alt = tk.Frame(ana, bg=R["kart"])
        alt.grid(row=4, column=0, columnspan=3, sticky="e", pady=(10, 0))
        dugme(alt, "Kaydet", self._kaydet, ana=True).pack(side="right")
        dugme(alt, "Vazgeç", self.destroy, kucuk=True).pack(side="right", padx=(0, 8))
        ana.grid_columnconfigure(0, weight=1)
        ana.grid_columnconfigure(2, weight=1)
        ana.grid_rowconfigure(3, weight=1)
        self.transient(ust)
        self.bind("<Escape>", lambda e: self.destroy())
        self._ciz()
        self.update_idletasks()
        self.geometry(f"+{ust.winfo_rootx() + 40}+{ust.winfo_rooty() + 40}")
        self.grab_set()
        self.ara.focus_set()

    def _ciz(self):
        parcalar = norm(self.ara.get().strip()).split()
        self.gorunen = [t for t in self.tum if t["id"] not in self.secilen and all(p in t["anahtar"] for p in parcalar)]
        self.sol.delete(0, "end")
        for t in self.gorunen:
            self.sol.insert("end", t["goster"])
        self.sag.delete(0, "end")
        for i in self.secilen:
            t = next(t for t in self.tum if t["id"] == i)
            self.sag.insert("end", unvan_sade(t["unvan"]) + ("" if t.get("klasor") else "   — klasör tanımsız"))
        self.sayi.configure(text=f"Seçilen: {len(self.secilen)} firma")

    def _ekle(self):
        for n in self.sol.curselection():
            if self.gorunen[n]["id"] not in self.secilen:
                self.secilen.append(self.gorunen[n]["id"])
        self._ciz()

    def _cikar(self):
        cik = {self.secilen[n] for n in self.sag.curselection()}
        self.secilen = [i for i in self.secilen if i not in cik]
        self._ciz()

    def _kaydet(self):
        self.sonuc = list(self.secilen)
        self.destroy()


class AktarPenceresi(tk.Toplevel):
    """'GİB'den aktar' onayı: arama aralığı (beyannamenin GİB'e yüklendiği tarih) ve seçenekler. sonuc: işçi görevinin parametreleri ya da None."""

    def __init__(self, ust):
        super().__init__(ust)
        self.sonuc = None
        self.title("GİB'den E-Mükellef'e aktar")
        self.resizable(False, False)
        self.configure(bg=R["kart"])
        ana = tk.Frame(self, bg=R["kart"], padx=18, pady=14)
        ana.pack(fill="both", expand=True)
        tk.Label(ana, text="GİB'den E-Mükellef'e aktar", bg=R["kart"], fg=R["lacivert"], font=(YAZI, 13, "bold")).pack(anchor="w")
        tk.Label(ana, text="E-Mükellef masaüstü programı sürülerek, seçilen tarih aralığında GİB'e verilmiş beyanname ve tahakkuklar "
                           "E-Mükellef sitesine aktarılır.\n\n"
                           "• TÜM firmalar kapsanır; yalnız siteye daha önce yüklenmemiş evraklar aktarılır (program kendisi işaretler).\n"
                           "• Mükelleflere mail / SMS / bildirim GÖNDERİLMEZ.\n"
                           "• E-Mükellef masaüstü programı açık olmalı; işlem sürerken programa dokunmayın, GİB'e bağlanan başka bir "
                           "program açmayın. Yükleme başladıktan sonra durdurulamaz.",
                 bg=R["kart"], fg=R["yazi"], font=(YAZI, 9), wraplength=440, justify="left").pack(anchor="w", pady=(4, 10))
        g = tk.Frame(ana, bg=R["kart"])
        g.pack(anchor="w")
        bugun = date.today()
        self.bas, self.bit = ttk.Entry(g, width=12), ttk.Entry(g, width=12)
        self.bas.insert(0, date.fromordinal(bugun.toordinal() - 7).strftime("%d.%m.%Y"))
        self.bit.insert(0, bugun.strftime("%d.%m.%Y"))
        tk.Label(g, text="Verilme tarihi", bg=R["kart"], font=(YAZI, 9)).grid(row=0, column=0, sticky="w")
        self.bas.grid(row=0, column=1, padx=(8, 4))
        tk.Label(g, text="–", bg=R["kart"], font=(YAZI, 9)).grid(row=0, column=2)
        self.bit.grid(row=0, column=3, padx=(4, 0))
        self.sgk, self.liste, self.indir = tk.BooleanVar(value=True), tk.BooleanVar(value=False), tk.BooleanVar(value=True)
        for metin, v in (("MUHSGK varsa SGK tahakkuk ve hizmet belgelerini de aktar", self.sgk),
                         ("Aktarılan KDV1 / KDV2 / MUHSGK beyannamelerini firma klasörlerine indir ve Beyanname Takip'te işaretle", self.indir),
                         ("Yalnız listele (deneme): yüklenecek evrakları göster, yükleme yapma", self.liste)):
            tk.Checkbutton(ana, text=metin, variable=v, bg=R["kart"], activebackground=R["kart"], font=(YAZI, 9), anchor="w").pack(anchor="w", pady=(6, 0))
        self.mesaj = tk.Label(ana, text="", bg=R["kart"], fg=R["kirmizi"], font=(YAZI, 9), wraplength=440, justify="left")
        self.mesaj.pack(anchor="w", pady=(6, 0))
        alt = tk.Frame(ana, bg=R["kart"])
        alt.pack(anchor="w", pady=(8, 0))
        dugme(alt, "Başlat", self._tamam, ana=True).pack(side="left")
        dugme(alt, "Vazgeç", self.destroy, kucuk=True).pack(side="left", padx=(8, 0))
        self.transient(ust)
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Return>", lambda e: self._tamam())
        self.update_idletasks()
        self.geometry(f"+{ust.winfo_rootx() + max(0, (ust.winfo_width() - self.winfo_reqwidth()) // 2)}"
                      f"+{ust.winfo_rooty() + max(0, (ust.winfo_height() - self.winfo_reqheight()) // 3)}")
        self.grab_set()

    def _tamam(self):
        try:
            b, s = (datetime.strptime(k.get().strip(), "%d.%m.%Y").date() for k in (self.bas, self.bit))
        except ValueError:
            self.mesaj.configure(text="Tarihleri gg.aa.yyyy biçiminde yazın (ör. 25.11.2026).")
            return
        if b > s or s > date.today() or (s - b).days > 92:
            self.mesaj.configure(text="Başlangıç bitişten sonra olamaz, bitiş bugünden ileri olamaz, aralık 3 ayı geçemez.")
            return
        self.sonuc = {"tarih_bas": b.strftime("%d.%m.%Y"), "tarih_bit": s.strftime("%d.%m.%Y"), "sgk": self.sgk.get(),
                      "yalniz_listele": self.liste.get(), "indir": self.indir.get()}
        self.destroy()


class TotpPenceresi(tk.Toplevel):
    """Bir hesabın Authenticator anahtarını tanımlar ya da siler (totp_kasasi.py). Anahtar maskeli yazılır; günlüğe yazılmaz."""

    def __init__(self, ust, ad, hesap_yazisi, hizmet="Luca", aranan="luca"):
        super().__init__(ust)
        self.ad, self.degisti = ad, False
        self.hizmet, self.aranan = hizmet, aranan
        self.title("Authenticator anahtarı")
        self.resizable(False, False)
        self.configure(bg=R["kart"])
        ana = tk.Frame(self, bg=R["kart"], padx=18, pady=14)
        ana.pack(fill="both", expand=True)
        tk.Label(ana, text="Authenticator anahtarı", bg=R["kart"], fg=R["lacivert"], font=(YAZI, 13, "bold")).pack(anchor="w")
        tanimli = totp_kasasi.oku(ad) is not None
        tk.Label(ana, text=f"Hesap: {hesap_yazisi}\n"
                           + ("Bu hesap için anahtar TANIMLI; yenisini yazarsanız eskisinin yerine geçer.\n\n" if tanimli else "\n")
                           + f"{hizmet} hesabında iki aşamalı doğrulamayı Authenticator ile kurarken gösterilen anahtarı (\"kodu elle gir\") ya da "
                             "Google Authenticator'ın \"Hesapları aktar\" adresini (otpauth-migration://…) buraya yapıştırın. "
                             "Program doğrulama kodunu bu anahtardan üretir ve girişte kendisi yazar; telefonunuzdaki uygulama "
                             "çalışmaya devam eder.\n\nAnahtar bu bilgisayarda, Windows hesabınıza bağlı şifreli saklanır.",
                 bg=R["kart"], fg=R["yazi"], font=(YAZI, 9), wraplength=420, justify="left").pack(anchor="w", pady=(4, 8))
        self.kutu = ttk.Entry(ana, width=56, show="•")
        self.kutu.pack(anchor="w")
        self.kutu.bind("<Return>", lambda e: self._kaydet())
        self.mesaj = tk.Label(ana, text="", bg=R["kart"], fg=R["kirmizi"], font=(YAZI, 9), wraplength=420, justify="left")
        self.mesaj.pack(anchor="w", pady=(6, 0))
        alt = tk.Frame(ana, bg=R["kart"])
        alt.pack(anchor="w", pady=(8, 0))
        dugme(alt, "Kaydet", self._kaydet, ana=True).pack(side="left")
        if tanimli:
            dugme(alt, "Anahtarı sil", self._sil, kucuk=True).pack(side="left", padx=(8, 0))
        dugme(alt, "Vazgeç", self.destroy, kucuk=True).pack(side="left", padx=(8, 0))
        self.transient(ust)
        self.bind("<Escape>", lambda e: self.destroy())
        self.update_idletasks()
        self.geometry(f"+{ust.winfo_rootx() + 30}+{ust.winfo_rooty() + 30}")
        self.grab_set()
        self.kutu.focus_set()

    def _kaydet(self):
        try:
            kayit = totp_kasasi.anahtar_coz(self.kutu.get(), aranan=self.aranan, hizmet=self.hizmet)
        except ValueError as e:
            self.mesaj.configure(text=str(e))
            return
        try:
            totp_kasasi.kaydet(self.ad, kayit)
        except Exception as e:
            self.mesaj.configure(text=f"Anahtar saklanamadı ({type(e).__name__}).")
            return
        self.degisti = True
        self.destroy()

    def _sil(self):
        try:
            totp_kasasi.sil(self.ad)
        except Exception as e:
            self.mesaj.configure(text=f"Anahtar silinemedi ({type(e).__name__}).")
            return
        self.degisti = True
        self.destroy()


def dogrulama_resmi(resim, iki_asamali=False):
    """Luca doğrulama görüntüsünü pencerede okunacak boya getirir: küçük güvenlik kodu resmi 2 kat büyütülür, yalnız çok geniş görüntü
    küçültülür. Authenticator ekranında görüntü bilgi amaçlıdır (kod resimde değil), küçük gösterilir."""
    if resim.width() > (640 if iki_asamali else 1000):
        return resim.subsample(2)
    if not iki_asamali and resim.width() <= 400:
        return resim.zoom(2)
    return resim


class LucaGirisPenceresi(tk.Toplevel):
    """Luca girişi programın içinde: üye (müşteri) no + kullanıcı adı + parola (kayıtlıysa sorulmaz).
    Hesabın Authenticator anahtarı tanımlıysa "İki Aşamalı Doğrulama" kodunu program üretir (pencere başına TEK otomatik deneme).
    Luca ek kod isterse (iki aşamalı doğrulama kapalıyken güvenlik kodu) Luca ekranının görüntüsü gösterilir; kodu kullanıcı yazar
    (program çözmez). Bilgiler gizli tarayıcıdaki gerçek Luca giriş formuna yazılır; parola günlüğe yazılmaz.
    sonra: giriş başarılı olunca çağrılır (ör. Başlat'ı sürdürmek için); lucasiz: 'Luca'sız devam et' komutu (varsa düğme çıkar)."""

    def __init__(self, uyg, sonra=None, lucasiz=None, hesap="ana"):
        super().__init__(uyg.kok)
        self.uyg, self.sonra, self.lucasiz = uyg, sonra, lucasiz
        self.hesap = hesap                          # "ana" ya da "ikinci" (855'li hesap: Authenticator yok, kodu kullanıcı yazar)
        self.title("Luca Girişi" + (" — ikinci hesap" if hesap == "ikinci" else ""))
        self.resizable(False, False)
        self.configure(bg=R["kart"])
        self.bekliyor = False
        self.bekleyen = None                        # (üye no, kullanıcı, parola, sakla) — Luca kabul edince saklanır
        self.k_musteri, self.k_kullanici, self.k_parola = luca_kasasi.oku(hesap)
        self.duzenle = not self.k_parola
        self.totp_denendi, self.totp_is = False, None
        self.gorunur_mod = False                    # Luca önce arka planda denenir; paket açılmazsa görünür pencereye geçilir
        # program içi giriş: genel ayar ya da kayıtlı hesabın Authenticator anahtarı tanımlı (kod üretilir, giriş kendiliğinden yapılır)
        self.ici = (LUCA_PROGRAM_ICI_GIRIS or hesap == "ikinci"
                    or bool(self.k_parola and totp_kasasi.oku(self._totp_adi(self.k_musteri, self.k_kullanici))))
        ana = tk.Frame(self, bg=R["kart"], padx=18, pady=14)
        ana.pack(fill="both", expand=True)
        tk.Label(ana, text="Luca Girişi" + (" — İkinci hesap (855'li)" if hesap == "ikinci" else ""), bg=R["kart"], fg=R["lacivert"], font=(YAZI, 13, "bold")).pack(anchor="w")
        self.aciklama = tk.Label(ana, text="", bg=R["kart"], fg=R["gri"], font=(YAZI, 9), wraplength=380, justify="left")
        self.aciklama.pack(anchor="w", pady=(0, 10))
        self.govde = tk.Frame(ana, bg=R["kart"])
        self.govde.pack(fill="both", expand=True)
        self.mesaj = tk.Label(ana, text="", bg=R["kart"], fg=R["kirmizi"], font=(YAZI, 9), wraplength=380, justify="left")
        self.mesaj.pack(anchor="w", pady=(8, 0))
        self.alt = tk.Frame(ana, bg=R["kart"])
        self.alt.pack(fill="x", pady=(10, 0))
        self.sakla = tk.BooleanVar(value=True)
        self.musteri = self.kullanici = self.parola = None
        self.resim = self.kod = None                # Luca'nın istediği doğrulamanın görüntüsü ve kod kutusu
        self.kod_totp = False                       # istenen kod Authenticator kodu mu (değilse resimli güvenlik kodu)
        self._alt_ciz()
        if self.ici:
            self._form()
        else:
            self._tarayici_bilgisi()
        self.transient(uyg.kok)
        self.protocol("WM_DELETE_WINDOW", self._vazgec)
        self.bind("<Escape>", lambda ev: self._vazgec())
        self.update_idletasks()
        x = uyg.kok.winfo_rootx() + max(0, (uyg.kok.winfo_width() - self.winfo_reqwidth()) // 2)
        y = uyg.kok.winfo_rooty() + max(0, (uyg.kok.winfo_height() - self.winfo_reqheight()) // 4)
        self.geometry(f"+{x}+{y}")
        self.grab_set()
        if self.ici and not self.duzenle:           # kayıtlı bilgiyle kendiliğinden dener
            self.after(150, self._giris)

    # ---- Authenticator (TOTP)
    @staticmethod
    def _totp_adi(musteri, kullanici):
        return totp_kasasi.hesap_adi("luca", musteri, kullanici)

    def _alt_ciz(self):
        if self.hesap == "ikinci":
            self.aciklama.configure(text="İkinci Luca hesabı (855'li): bu hesabın firmalarının Luca sorguları için giriş gerekir. "
                                         "Luca kod isterse aşağıya siz yazarsınız. Bu hesapta program yalnız okuma yapar.")
        else:
            self.aciklama.configure(text="Luca sorguları için giriş gerekir. Girişi program arka planda yapar; tarayıcı penceresi görünmez."
                                    if self.ici else "Luca sorguları için giriş gerekir.")
        for w in self.alt.winfo_children():
            w.destroy()

        def baglanti(metin, komut, yan="left", bosluk=0):
            b = tk.Label(self.alt, text=metin, bg=R["kart"], fg=R["mavi"], cursor="hand2", font=(YAZI, 9, "underline"))
            b.pack(side=yan, padx=(bosluk, 0))
            b.bind("<Button-1>", lambda ev: komut())
        if self.hesap == "ikinci":
            pass                                    # ikinci hesap: yalnız program içi form + elle kod
        elif self.ici:
            baglanti("Tarayıcıda elle giriş yap", self._elle)
            baglanti("Authenticator anahtarı", self._totp_tikla, bosluk=14)
        else:
            baglanti("Authenticator ile otomatik giriş", self._ici_gec)
        if self.lucasiz is not None:
            baglanti("Luca'sız devam et", self._lucasiz, yan="right")

    def _ici_gec(self):
        """Tarayıcıdan elle giriş ekranından program içi girişe geçer (bilgiler + Authenticator anahtarı tanımlanır)."""
        if self.bekliyor:
            return
        self.ici = True
        self._alt_ciz()
        self._form()
        self.mesaj.configure(text="Üye no, kullanıcı adı ve parolayı yazın; alttaki 'Authenticator anahtarı' ile anahtarı tanımlayın; "
                                  "sonra 'Giriş yap'.", fg=R["gri"])

    def _totp_tikla(self):
        if self.bekliyor:
            return
        if self.bekleyen:
            m, k = self.bekleyen[0], self.bekleyen[1]
        elif self.duzenle and self.musteri is not None:
            m, k = self.musteri.get().strip(), self.kullanici.get().strip()
        else:
            m, k = self.k_musteri, self.k_kullanici
        if not m or not k:
            self.mesaj.configure(text="Önce üye no ve kullanıcı adını yazın.", fg=R["kirmizi"])
            return
        p = TotpPenceresi(self, self._totp_adi(m, k), f"Luca {m} / {k}")
        self.wait_window(p)
        try:
            self.grab_set()
        except tk.TclError:
            return
        if p.degisti and self.kod is not None and self.kod_totp:
            self.totp_denendi = False               # kod adımında tanımlandı: yeni anahtarla bir kez denenir
            self._totp_gonder()

    def _totp_gonder(self):
        """Authenticator kodunu kayıtlı anahtardan üretip gönderir (pencere başına TEK deneme)."""
        if self.totp_denendi or self.kod is None or not self.bekleyen or self.hesap == "ikinci":     # ikinci hesap: kodu kullanıcı yazar
            return
        m, k, pr, _ = self.bekleyen
        kayit = totp_kasasi.oku(self._totp_adi(m, k))
        if kayit is None:
            return
        self.totp_denendi = True                    # zamanlayıcıdan ÖNCE: form yenilense de ikinci kez denenmez
        self.bekle(True, "Authenticator kodu gönderiliyor…")

        def yap():
            self.totp_is = None
            try:                                    # otomatik giriş / Luca havuzunun kullandığı zaman adımı yeniden gönderilmez
                kod, bekle = tarayici.totp_adim_ayir(self._totp_adi(m, k), kayit)
                if kod is None:                     # süresi bitmek üzere ya da kullanılmış: sonraki adım beklenir
                    self.totp_is = self.after(int(bekle * 1000) + 300, yap)
                    return
                self.uyg.isci.gonder("luca_giris", musteri_no=m, kullanici=k, parola=pr, kod=kod, gorunur=self.gorunur_mod,
                                     hesap=self.hesap)
            except Exception:
                self.bekle(False, "Authenticator kodu üretilemedi; kodu telefonunuzdan yazın.")
        self.totp_is = self.after(50, yap)

    def _tarayici_bilgisi(self):
        """Program içi giriş kapalıyken: kısa açıklama + Luca için tarayıcı penceresini açan düğme."""
        g = self.govde
        tk.Label(g, text="Luca, programın gizli tarayıcısında açılmıyor; giriş tarayıcı penceresinden yapılır.\n\n"
                         "1. Aşağıdaki düğmeye basın; bir Chrome penceresi açılır.\n"
                         "2. O pencerede Luca'ya girip \"LUCA MALİ MÜŞAVİR PAKETİ\"ni açın.\n"
                         "3. Program Luca'yı birkaç saniyede algılar ve kendiliğinden devam eder.",
                 bg=R["kart"], fg=R["yazi"], font=(YAZI, 9), wraplength=380, justify="left").pack(anchor="w")
        b = dugme(g, "Tarayıcıda Luca'ya giriş yap", self._elle, ana=True)
        b.pack(anchor="w", pady=(10, 0))
        self.b_giris = b.d

    # ---- 2. adım: Luca ek kod istiyor (güvenlik kodu / doğrulama kodu). Görüntü yalnız gösterilir; kodu kullanıcı yazar.
    def dogrulama_goster(self, png, mesaj="", iki_asamali=False):
        """iki_asamali: Luca'nın Authenticator kodu ekranı (sayfa ve kutu doğrulandı); anahtar tanımlıysa kodu program gönderir."""
        self.kod_totp = bool(iki_asamali)
        for w in self.govde.winfo_children():
            w.destroy()
        g = self.govde
        tk.Label(g, text=mesaj or "Luca güvenlik kodu istiyor.", bg=R["kart"], fg=R["yazi"], font=(YAZI, 9), wraplength=520,
                 justify="left").pack(anchor="w", pady=(0, 6))
        try:
            if not png:                             # görüntü alınamadı (kod adımı yine de sürer)
                raise tk.TclError("görüntü yok")
            self.resim = dogrulama_resmi(tk.PhotoImage(data=base64.b64encode(png)), iki_asamali)
            tk.Label(g, image=self.resim, bg="#f2f2f2", bd=1, relief="solid").pack(anchor="w")
        except tk.TclError:
            tk.Label(g, text="Görüntü gösterilemedi; 'Tarayıcıda elle giriş yap' ile deneyin.", bg=R["kart"], fg=R["kirmizi"], font=(YAZI, 9)).pack(anchor="w")
        s = tk.Frame(g, bg=R["kart"])
        s.pack(anchor="w", pady=(8, 0))
        tk.Label(s, text="Authenticator kodu" if iki_asamali else "Görüntüdeki kod", bg=R["kart"], font=(YAZI, 9)).pack(side="left")
        self.kod = ttk.Entry(s, width=16, font=(YAZI, 12))
        self.kod.pack(side="left", padx=(8, 8))
        self.kod.bind("<Return>", lambda ev: self._kod_gonder())
        b = dugme(s, "Gönder", self._kod_gonder, ana=True)
        b.pack(side="left")
        self.b_giris = b.d
        dugme(s, "Yeni kod", self._yeni_kod, kucuk=True).pack(side="left", padx=(8, 0))
        self.bekle(False, "")
        self.update_idletasks()
        x, y, en, boy = self.winfo_x(), self.winfo_y(), self.winfo_screenwidth(), self.winfo_screenheight()
        if 0 <= x < en and 0 <= y < boy:            # büyüyen pencere ana ekrandan taşmasın (ikinci monitördeyse yeri değişmez)
            self.geometry(f"+{max(0, min(x, en - self.winfo_reqwidth() - 20))}+{max(0, min(y, boy - self.winfo_reqheight() - 80))}")
        self.kod.focus_set()
        if iki_asamali:
            self._totp_gonder()

    def _kod_gonder(self):
        if self.bekliyor or self.kod is None or not self.bekleyen:
            return
        kod = self.kod.get().strip()
        if not kod:
            self.mesaj.configure(text="Görüntüdeki kodu yazın.", fg=R["kirmizi"])
            return
        m, k, pr, _ = self.bekleyen
        self.bekle(True, "Kod gönderiliyor…")
        self.uyg.isci.gonder("luca_giris", musteri_no=m, kullanici=k, parola=pr, kod=kod, gorunur=self.gorunur_mod, hesap=self.hesap)

    def _yeni_kod(self):
        if self.bekliyor or not self.bekleyen:
            return
        m, k, pr, _ = self.bekleyen
        self.bekle(True, "Yeni kod isteniyor…")
        self.uyg.isci.gonder("luca_giris", musteri_no=m, kullanici=k, parola=pr, gorunur=self.gorunur_mod, hesap=self.hesap)

    def _form(self):
        for w in self.govde.winfo_children():
            w.destroy()
        g = self.govde
        if self.duzenle:
            for satir, (etiket, ad, deger, gizli) in enumerate((("Üye (müşteri) no", "musteri", self.k_musteri, False),
                                                                ("Kullanıcı adı", "kullanici", self.k_kullanici, False),
                                                                ("Parola", "parola", "", True))):
                tk.Label(g, text=etiket, bg=R["kart"], font=(YAZI, 9)).grid(row=satir, column=0, sticky="w", pady=2)
                kutu = ttk.Entry(g, width=30, show="•" if gizli else "")
                kutu.insert(0, deger or "")
                kutu.grid(row=satir, column=1, sticky="w", padx=(8, 0), pady=2)
                kutu.bind("<Return>", lambda ev: self._giris())
                setattr(self, ad, kutu)
        else:
            self.musteri = self.kullanici = self.parola = None
            s = tk.Frame(g, bg=R["yesil_z"])
            s.grid(row=0, column=0, columnspan=2, sticky="we", pady=(0, 4))
            tk.Label(s, text=f"Kayıtlı hesap: {self.k_musteri} / {self.k_kullanici}", bg=R["yesil_z"], fg=R["yazi"], font=(YAZI, 9)).pack(side="left", padx=8, pady=4)
            dg = tk.Label(s, text="Değiştir", bg=R["yesil_z"], fg=R["mavi"], cursor="hand2", font=(YAZI, 9, "underline"))
            dg.pack(side="right", padx=8)
            dg.bind("<Button-1>", lambda ev: self._degistir())
        tk.Checkbutton(g, text="Giriş bilgilerini bu bilgisayarda sakla (Windows hesabınıza bağlı, şifreli)", variable=self.sakla,
                       bg=R["kart"], activebackground=R["kart"], font=(YAZI, 9), anchor="w").grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 8))
        b = dugme(g, "Giriş yap", self._giris, ana=True)
        b.grid(row=4, column=1, sticky="w", padx=(8, 0))
        self.b_giris = b.d
        if self.duzenle:
            (self.musteri if not self.k_musteri else (self.kullanici if not self.k_kullanici else self.parola)).focus_set()

    def _degistir(self):
        if self.bekliyor:
            return
        self.duzenle = True
        self._form()

    def _giris(self):
        if self.bekliyor:
            return
        if self.duzenle:
            m, k, pr = self.musteri.get().strip(), self.kullanici.get().strip(), self.parola.get()
        else:
            m, k, pr = self.k_musteri, self.k_kullanici, self.k_parola
        if not m or not k or not pr:
            self.mesaj.configure(text="Üye no, kullanıcı adı ve parolayı yazın.", fg=R["kirmizi"])
            return
        self.bekleyen = (m, k, pr, self.sakla.get())
        self.bekle(True, "Luca'ya giriş yapılıyor…")
        self.uyg.isci.gonder("luca_giris", musteri_no=m, kullanici=k, parola=pr, gorunur=self.gorunur_mod, hesap=self.hesap)

    def bekle(self, bekliyor, mesaj=""):
        self.bekliyor = bool(bekliyor)
        try:
            self.b_giris.configure(state="disabled" if bekliyor else "normal")
        except tk.TclError:
            pass
        self.mesaj.configure(text=mesaj, fg=R["gri"] if bekliyor else R["kirmizi"])

    def sonuc(self, veri):
        if veri.get("gizli_basarisiz") and not self.gorunur_mod and self.bekleyen:
            # arka planda giriş kabul edildi ama paket açılmadı: bir kez görünür pencerede baştan girilir (yeni kod üretilir)
            self.gorunur_mod, self.totp_denendi, self.kod = True, False, None
            m, k, pr, _ = self.bekleyen
            self.bekle(True, "Arka planda Luca açılamadı; görünür pencerede yeniden giriliyor…")
            self.uyg.isci.gonder("luca_giris", musteri_no=m, kullanici=k, parola=pr, gorunur=True, hesap=self.hesap)
            return
        if veri.get("durum") == "tamam":
            if self.bekleyen:
                m, k, pr, sakla = self.bekleyen
                self.bekleyen = None
                try:
                    if sakla:
                        luca_kasasi.kaydet(m, k, pr, hesap=self.hesap)
                    else:
                        luca_kasasi.sil(self.hesap)
                except Exception as e:
                    self.uyg._yaz(f"UYARI: Luca giriş bilgisi saklanamadı ({type(e).__name__}).")
            sonra = self.sonra
            self.kapat()
            if sonra is not None:
                self.uyg.kok.after(200, sonra)
        else:
            son, self.bekleyen = self.bekleyen, None
            if not self.duzenle or self.kod is not None:    # kayıtlı bilgi kabul edilmedi ya da kod adımındaydı: giriş alanlarına dön
                if son:                             # üye no ve kullanıcı adı yeniden yazdırılmaz (parola yeniden istenir)
                    self.k_musteri, self.k_kullanici = son[0], son[1]
                self.duzenle = True
                self.kod = None
                self._form()
            self.bekle(False, veri.get("mesaj") or "Luca girişi yapılamadı.")

    def _elle(self):
        if self.bekliyor:                           # giriş denemesi sürerken tarayıcı görevi reddedilir
            self.mesaj.configure(text="Giriş denemesi sürüyor; bitince yeniden deneyin.", fg=R["gri"])
            return
        if not self.uyg.tarayici_goster(True, hizmet="luca"):          # işçi meşgul: pencere açık kalır, bekleyen işlem değişmez
            self.mesaj.configure(text="Bir işlem sürüyor; bitince yeniden deneyin.", fg=R["gri"])
            return
        sonra = self.sonra
        self.kapat()
        self.uyg.luca_elle = sonra if sonra is not None else True       # Luca algılanınca sürdürülür

    def _lucasiz(self):
        if self.bekliyor:
            self.mesaj.configure(text="Giriş denemesi sürüyor; bitince yeniden deneyin.", fg=R["gri"])
            return
        komut = self.lucasiz
        self.kapat()
        self.uyg.kok.after(100, komut)

    def _vazgec(self):
        self.kapat()

    def kapat(self):
        if self.totp_is is not None:
            try:
                self.after_cancel(self.totp_is)
            except tk.TclError:
                pass
            self.totp_is = None
        self.uyg.luca_p = None
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


class GirisPenceresi(tk.Toplevel):
    """E-Mükellef girişi programın içinde: e-posta + şifre (kayıtlıysa sorulmaz) + güvenlik kodu, gerekirse doğrulama kodu.
    Bilgiler gizli tarayıcıdaki gerçek giriş formuna yazılır; şifre günlüğe yazılmaz."""

    def __init__(self, uyg):
        super().__init__(uyg.kok)
        self.uyg = uyg
        self.title("E-Mükellef Girişi")
        self.resizable(False, False)
        self.configure(bg=R["kart"])
        self.resim = None
        self.bekliyor = False                       # işçiden yanıt beklenirken yeni gönderim yapılmaz
        self.bekleyen = None                        # (e-posta, şifre, sakla) — site kabul edince saklanır
        self.kayitli_kul, self.kayitli_sifre = giris_kasasi.oku()
        self.duzenle = not self.kayitli_sifre       # kayıt yoksa alanlar açık gelir
        ana = tk.Frame(self, bg=R["kart"], padx=18, pady=14)
        ana.pack(fill="both", expand=True)
        tk.Label(ana, text="E-Mükellef Girişi", bg=R["kart"], fg=R["lacivert"], font=(YAZI, 13, "bold")).pack(anchor="w")
        tk.Label(ana, text="Tarayıcı arka planda çalışıyor; girişi buradan yapın.", bg=R["kart"], fg=R["gri"],
                 font=(YAZI, 9)).pack(anchor="w", pady=(0, 10))
        self.govde = tk.Frame(ana, bg=R["kart"])
        self.govde.pack(fill="both", expand=True)
        self.mesaj = tk.Label(ana, text="", bg=R["kart"], fg=R["kirmizi"], font=(YAZI, 9), wraplength=360, justify="left")
        self.mesaj.pack(anchor="w", pady=(8, 0))
        alt = tk.Frame(ana, bg=R["kart"])
        alt.pack(fill="x", pady=(10, 0))
        self.b_elle = tk.Label(alt, text="Tarayıcıda elle giriş yap", bg=R["kart"], fg=R["mavi"], cursor="hand2", font=(YAZI, 9, "underline"))
        self.b_elle.pack(side="left")
        self.b_elle.bind("<Button-1>", lambda e: self._elle())
        b_totp = tk.Label(alt, text="Authenticator anahtarı", bg=R["kart"], fg=R["mavi"], cursor="hand2", font=(YAZI, 9, "underline"))
        b_totp.pack(side="left", padx=(14, 0))
        b_totp.bind("<Button-1>", lambda e: self._totp_tikla())
        # Authenticator (kullanıcı kararı 27.11.2026): hesabın anahtarı tanımlıysa doğrulama kodunu program üretir (pencere başına TEK deneme)
        self.totp_kul, self.totp_deneme, self.totp_is = None, 0, None
        self.sakla = tk.BooleanVar(value=True)
        self.kul = self.sifre = self.kod = self.dogrulama = None
        self._adim1()
        self.transient(uyg.kok)
        self.protocol("WM_DELETE_WINDOW", self._vazgec)
        self.bind("<Escape>", lambda e: self._vazgec())
        self.update_idletasks()
        x = uyg.kok.winfo_rootx() + max(0, (uyg.kok.winfo_width() - self.winfo_reqwidth()) // 2)
        y = uyg.kok.winfo_rooty() + max(0, (uyg.kok.winfo_height() - self.winfo_reqheight()) // 3)
        self.geometry(f"+{x}+{y}")
        self.grab_set()
        self.captcha_iste()

    # ---- 1. adım: e-posta + şifre + güvenlik kodu
    def _temizle(self):
        for w in self.govde.winfo_children():
            w.destroy()

    def _adim1(self):
        self._temizle()
        g = self.govde
        if self.duzenle:
            tk.Label(g, text="E-posta", bg=R["kart"], font=(YAZI, 9)).grid(row=0, column=0, sticky="w", pady=2)
            self.kul = ttk.Entry(g, width=36)
            self.kul.insert(0, self.kayitli_kul or "")
            self.kul.grid(row=0, column=1, sticky="w", padx=(8, 0), pady=2)
            tk.Label(g, text="Şifre", bg=R["kart"], font=(YAZI, 9)).grid(row=1, column=0, sticky="w", pady=2)
            self.sifre = ttk.Entry(g, width=36, show="•")
            self.sifre.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=2)
        else:
            self.kul = self.sifre = None
            s = tk.Frame(g, bg=R["yesil_z"])
            s.grid(row=0, column=0, columnspan=2, sticky="we", pady=(0, 4))
            tk.Label(s, text=f"Kayıtlı hesap: {eposta_maske(self.kayitli_kul)}", bg=R["yesil_z"], fg=R["yazi"], font=(YAZI, 9)).pack(side="left", padx=8, pady=4)
            d = tk.Label(s, text="Değiştir", bg=R["yesil_z"], fg=R["mavi"], cursor="hand2", font=(YAZI, 9, "underline"))
            d.pack(side="right", padx=8)
            d.bind("<Button-1>", lambda e: self._degistir())
        tk.Checkbutton(g, text="E-posta ve şifreyi bu bilgisayarda sakla (Windows hesabınıza bağlı, şifreli)", variable=self.sakla,
                       bg=R["kart"], activebackground=R["kart"], font=(YAZI, 9), anchor="w").grid(row=2, column=0, columnspan=2, sticky="w", pady=(2, 8))
        tk.Label(g, text="Güvenlik kodu", bg=R["kart"], font=(YAZI, 9)).grid(row=3, column=0, sticky="nw", pady=2)
        c = tk.Frame(g, bg=R["kart"])
        c.grid(row=3, column=1, sticky="w", padx=(8, 0))
        self.captcha = tk.Label(c, text="Güvenlik kodu yükleniyor…", bg="#f2f2f2", fg=R["gri"], width=30, height=4, font=(YAZI, 9))
        self.captcha.pack(side="left")
        y = dugme(c, "Yenile", self.captcha_iste, kucuk=True)
        y.pack(side="left", padx=(8, 0))
        self.b_yenile = y.d
        tk.Label(g, text="Resimdeki kod", bg=R["kart"], font=(YAZI, 9)).grid(row=4, column=0, sticky="w", pady=(8, 2))
        self.kod = ttk.Entry(g, width=16, font=(YAZI, 12))
        self.kod.grid(row=4, column=1, sticky="w", padx=(8, 0), pady=(8, 2))
        self.kod.bind("<Return>", lambda e: self._giris())
        b = dugme(g, "Giriş yap", self._giris, ana=True)
        b.grid(row=5, column=1, sticky="w", padx=(8, 0), pady=(10, 0))
        self.b_giris = b.d
        (self.kul if self.duzenle and not (self.kayitli_kul or "") else (self.sifre if self.duzenle else self.kod)).focus_set()

    def _degistir(self):
        self.duzenle = True
        self._adim1()
        self.captcha_iste()

    def captcha_iste(self):
        if self.bekliyor:
            return
        self.bekle(True, "Güvenlik kodu yükleniyor…")
        self.uyg.isci.gonder("giris_formu")

    def captcha_goster(self, png, mesaj=""):
        """İşçiden gelen captcha resmi (PNG). Program resmi yalnız gösterir."""
        if self.dogrulama is not None:              # 2. adımdayken form başa döndü
            self.dogrulama = None
            self._totp_iptal()
            self.totp_deneme = 0                    # yeni girişte Authenticator yeniden otomatik (kullanılan adım tekrar gönderilmez)
            self._adim1()
        try:
            self.resim = tk.PhotoImage(data=base64.b64encode(png))
            if self.resim.width() < 200:
                self.resim = self.resim.zoom(2)
            self.captcha.configure(image=self.resim, text="", width=self.resim.width(), height=self.resim.height())
        except tk.TclError:
            self.captcha.configure(image="", text="Resim gösterilemedi; Yenile'ye basın.")
        self.bekle(False, mesaj)
        if self.kod is not None:
            self.kod.delete(0, "end")
            self.kod.focus_set()

    def _giris(self):
        if self.bekliyor:
            return
        if self.duzenle:
            kul, sifre = self.kul.get().strip(), self.sifre.get()
        else:
            kul, sifre = self.kayitli_kul, self.kayitli_sifre
        kod = self.kod.get().strip()
        if not kul or not sifre or not kod:
            self.mesaj.configure(text="E-posta, şifre ve güvenlik kodunu yazın.", fg=R["kirmizi"])
            return
        self.bekleyen = (kul, sifre, self.sakla.get())
        self.totp_kul = kul                         # doğrulama adımında Authenticator anahtarı bu hesaba göre aranır
        self.bekle(True, "Giriş yapılıyor…")
        self.uyg.isci.gonder("giris_yap", kul_adi=kul, sifre=sifre, captcha=kod)

    # ---- 2. adım: doğrulama kodu (E-Mükellef isterse)
    def kod_adimi(self, mesaj, tekrar=False):
        """tekrar=True: gönderilen kod açıkça reddedildi (site hâlâ kod istiyor)."""
        self._sakla()                               # e-posta/şifre kabul edildi
        self._temizle()
        g = self.govde
        tk.Label(g, text=mesaj or "E-Mükellef doğrulama kodu istiyor.", bg=R["kart"], fg=R["yazi"], font=(YAZI, 9),
                 wraplength=360, justify="left").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        tk.Label(g, text="Doğrulama kodu", bg=R["kart"], font=(YAZI, 9)).grid(row=1, column=0, sticky="w")
        self.dogrulama = ttk.Entry(g, width=16, font=(YAZI, 12))
        self.dogrulama.grid(row=1, column=1, sticky="w", padx=(8, 0))
        self.dogrulama.bind("<Return>", lambda e: self._dogrula())
        b = dugme(g, "Onayla", self._dogrula, ana=True)
        b.grid(row=2, column=1, sticky="w", padx=(8, 0), pady=(10, 0))
        self.b_giris = b.d
        self.b_yenile = None
        self.bekle(False, mesaj if tekrar else "")
        self.dogrulama.focus_set()
        if self.totp_kul and totp_kasasi.oku(self._totp_adi(self.totp_kul)) is None:
            self.mesaj.configure(text="İpucu: aşağıdaki 'Authenticator anahtarı' bağlantısından anahtarı bir kez tanımlarsanız bu kodu "
                                      "program kendisi yazar.", fg=R["gri"])
        self._totp_gonder(tekrar)                   # anahtar tanımlıysa kodu program yazar (en çok 2 kez); olmazsa kullanıcı yazar

    # ---- Authenticator (TOTP)
    @staticmethod
    def _totp_adi(kul):
        return totp_kasasi.hesap_adi("emukellef", kul)

    def _totp_iptal(self):
        if self.totp_is is not None:
            try:
                self.after_cancel(self.totp_is)
            except tk.TclError:
                pass
            self.totp_is = None

    def _totp_tikla(self):
        if self.bekliyor:
            return
        if self.dogrulama is not None:
            kul = self.totp_kul
        elif self.duzenle and self.kul is not None:
            kul = self.kul.get().strip()
        else:
            kul = self.kayitli_kul
        if not kul:
            self.mesaj.configure(text="Önce e-posta adresini yazın.", fg=R["kirmizi"])
            return
        p = TotpPenceresi(self, self._totp_adi(kul), f"E-Mükellef {eposta_maske(kul)}", hizmet="E-Mükellef",
                          aranan=("mükellef", "mukellef"))
        self.wait_window(p)
        try:
            self.grab_set()
        except tk.TclError:
            return
        if p.degisti and self.dogrulama is not None:
            self.totp_deneme = 0                    # kod adımında tanımlandı: yeni anahtarla yeniden denenir
            self._totp_gonder()

    def _totp_gonder(self, tekrar=False):
        """Authenticator kodunu kayıtlı anahtardan üretip gönderir. İlk kod adımında bir kez; kod AÇIKÇA reddedilirse (tekrar) bir kez
        daha, bir sonraki zaman adımının koduyla (aynı kod iki kez gönderilmez). Belirsiz sonuçta yeniden gönderilmez. Anahtar ve kod
        günlüğe yazılmaz."""
        if self.dogrulama is None or not self.totp_kul or self.bekliyor:
            return
        if not ((self.totp_deneme == 0 and not tekrar) or (self.totp_deneme == 1 and tekrar)):
            return
        kayit = totp_kasasi.oku(self._totp_adi(self.totp_kul))
        if kayit is None:
            return
        self.totp_deneme += 1                       # zamanlayıcıdan ÖNCE: form yenilense de aynı deneme ikinci kez yapılmaz
        self.bekle(True, "Authenticator kodu gönderiliyor…" if self.totp_deneme == 1 else "İlk kod kabul edilmedi; yeni kod bekleniyor…")

        def yap():
            self.totp_is = None
            try:                                    # hesap başına kullanılan zaman adımı ortak kayıtta: aynı kod iki kez gitmez
                kod, bekle = tarayici.totp_adim_ayir(self._totp_adi(self.totp_kul), kayit)
                if kod is None:
                    self.totp_is = self.after(int(bekle * 1000) + 400, yap)     # sonraki zaman adımı beklenir
                    return
                self.uyg.isci.gonder("giris_kod", kod=kod)
            except Exception:
                self.bekle(False, "Authenticator kodu üretilemedi; kodu telefonunuzdan yazın.")
        self.totp_is = self.after(50, yap)

    def _dogrula(self):
        kod = self.dogrulama.get().strip()
        if not kod or self.bekliyor:
            return
        self.bekle(True, "Doğrulanıyor…")
        self.uyg.isci.gonder("giris_kod", kod=kod)

    # ---- ortak
    def _sakla(self):
        if not self.bekleyen:
            return
        kul, sifre, sakla = self.bekleyen
        self.bekleyen = None
        try:
            if sakla:
                giris_kasasi.kaydet(kul, sifre)
            else:
                giris_kasasi.sil()
        except Exception as e:
            self.uyg._yaz(f"UYARI: giriş bilgisi saklanamadı ({type(e).__name__}).")

    def bekle(self, bekliyor, mesaj=""):
        self.bekliyor = bool(bekliyor)
        for b in (getattr(self, "b_giris", None), getattr(self, "b_yenile", None)):
            if b is not None:
                try:
                    b.configure(state="disabled" if bekliyor else "normal")
                except tk.TclError:
                    pass
        self.mesaj.configure(text=mesaj, fg=R["gri"] if bekliyor else R["kirmizi"])

    def sonuc(self, veri):
        if veri.get("durum") == "tamam":
            self._sakla()
            self.kapat()
        else:
            self.bekleyen = None
            self.bekle(False, veri.get("mesaj") or "Giriş yapılamadı.")

    def _elle(self):
        self.kapat()
        self.uyg.tarayici_goster(True)

    def _vazgec(self):
        self.uyg.giris_ertelendi = True
        self.kapat()

    def kapat(self):
        self._totp_iptal()
        self.uyg.giris_p = None
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


# ================================================================ ana pencere
class RaporPenceresi(tk.Toplevel):
    """KDV ve kâr/zarar durumu raporunu ekranda gösterir (kdv_kar.rapor_kur yapısı). Firma/dönem pencerede saklanır: 'PDF' ve
    'Excel' düğmeleri ana ekrandaki güncel seçimi değil, BU raporu kaydeder."""
    RENK = {"kirmizi": R["kirmizi"], "yesil": R["yesil"], "kalin": R["yazi"], "": R["yazi"]}

    def __init__(self, uyg, bilgi):
        super().__init__(uyg.kok)
        self.uyg, self.bilgi = uyg, bilgi
        r = bilgi["rapor"]
        self.title(f"KDV ve kâr / zarar durumu — {r['firma']} · {r['donem']}")
        self.configure(bg=R["zemin"])
        en, boy = 900, min(820, uyg.kok.winfo_screenheight() - 120)
        self.geometry(f"{en}x{boy}+{max(0, (self.winfo_screenwidth() - en) // 2)}+{max(0, (self.winfo_screenheight() - 79 - boy) // 2)}")
        self.minsize(700, 420)
        alt = tk.Frame(self, bg=R["zemin"])
        alt.pack(side="bottom", fill="x", padx=12, pady=10)
        dugme(alt, "PDF'i aç / kaydet", lambda: uyg.rapor_kaydet(bilgi, "pdf", self), ana=True).pack(side="left")
        dugme(alt, "Excel olarak kaydet", lambda: uyg.rapor_kaydet(bilgi, "xlsx", self)).pack(side="left", padx=(8, 0))
        dugme(alt, "Kapat", self.destroy).pack(side="right")
        kayit = bilgi.get("kayit") or {}
        if kayit.get("yol"):                        # rapor düzenlenirken PDF kendiliğinden kaydedildi: tıklanınca açılır
            k_yazi = tk.Label(alt, text="PDF kaydedildi: …\\" + "\\".join(Path(kayit["yol"]).parts[-2:]), bg=R["zemin"], fg=R["mavi"],
                              cursor="hand2", font=(YAZI, 8, "underline"))
            k_yazi.bind("<Button-1>", lambda e: uyg._ac(kayit["yol"]))
        else:
            k_yazi = tk.Label(alt, text=("PDF kaydedilemedi: " + kayit["hata"][:70]) if kayit.get("hata")
                              else "Dosya, dönemin 02_Raporlar klasörüne kaydedilir ve açılır.", bg=R["zemin"],
                              fg=R["kirmizi"] if kayit.get("hata") else R["gri"], font=(YAZI, 8))
        k_yazi.pack(side="left", padx=12)
        tuval = tk.Canvas(self, bg=R["zemin"], highlightthickness=0)
        kaydir = ttk.Scrollbar(self, orient="vertical", command=tuval.yview)
        tuval.configure(yscrollcommand=kaydir.set)
        kaydir.pack(side="right", fill="y")
        tuval.pack(side="left", fill="both", expand=True)
        ic = tk.Frame(tuval, bg=R["zemin"])
        pencere = tuval.create_window((0, 0), window=ic, anchor="nw")
        ic.bind("<Configure>", lambda e: tuval.configure(scrollregion=tuval.bbox("all")))
        tuval.bind("<Configure>", lambda e: tuval.itemconfigure(pencere, width=e.width))
        self.bind("<MouseWheel>", lambda e: tuval.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.bind("<Button-4>", lambda e: tuval.yview_scroll(-1, "units"))     # Linux (X11) tekerleği
        self.bind("<Button-5>", lambda e: tuval.yview_scroll(1, "units"))
        self.bind("<Escape>", lambda e: self.destroy())

        ust = tk.Frame(ic, bg=R["zemin"])
        ust.pack(fill="x", padx=14, pady=(12, 4))
        # ofis logosu (kullanıcı verisinde; PDF'te de başlığın sağında çıkar). Tıklanınca / logo yokken bağlantıyla seçilir.
        logo_kutu = tk.Frame(ust, bg=R["zemin"])
        logo_kutu.pack(side="right", anchor="n")
        self.logo_yazi = tk.Label(logo_kutu, bg=R["zemin"], fg=R["mavi"], cursor="hand2", font=(YAZI, 8, "underline"))
        self.logo_yazi.pack(anchor="e")
        self.logo_yazi.bind("<Button-1>", lambda e: self._logo_sec())
        self.logo_don = tk.Label(logo_kutu, text="Varsayılan logoya dön", bg=R["zemin"], fg=R["mavi"], cursor="hand2",
                                 font=(YAZI, 8, "underline"))
        self.logo_don.bind("<Button-1>", lambda e: self._logo_varsayilan())
        self.logo_resim = None                      # PhotoImage başvurusu pencerede tutulur (yoksa görüntü kaybolur)
        self._logo_goster()
        tk.Label(ust, text="KDV ve Kâr / Zarar Durumu", bg=R["zemin"], fg=R["lacivert"], font=(YAZI, 15, "bold")).pack(anchor="w")
        tk.Label(ust, text=f"{r['firma']} · {r['donem']} · düzenleme {r['uretim']} · kaynak: Luca mizan ve Defteri Kebir", bg=R["zemin"],
                 fg=R["gri"], font=(YAZI, 9)).pack(anchor="w")
        if r.get("bant"):                           # stok yetmiyorsa: en üstte kırmızı bant (tüm stok maliyete atılırsa çıkacak vergi)
            bant = tk.Frame(ic, bg=R["kirmizi"])
            bant.pack(fill="x", padx=14, pady=(6, 0))
            tk.Label(bant, text=r["bant"][1], bg=R["kirmizi"], fg="white", font=(YAZI, 16, "bold")).pack(side="right", padx=12, pady=7)
            sol_b = tk.Frame(bant, bg=R["kirmizi"])
            sol_b.pack(side="left", padx=12, pady=7)
            tk.Label(sol_b, text=r["bant"][0], bg=R["kirmizi"], fg="white", font=(YAZI, 11, "bold"), anchor="w", justify="left",
                     wraplength=560).pack(anchor="w")
            tk.Label(sol_b, text=r["bant"][2], bg=R["kirmizi"], fg="white", font=(YAZI, 10, "bold"), anchor="w", justify="left",
                     wraplength=560).pack(anchor="w", pady=(3, 0))
        kutular = tk.Frame(ic, bg=R["zemin"])
        kutular.pack(fill="x", padx=14, pady=(6, 2))
        for n, (et, deger, stil) in enumerate(r["ozet"]):
            cerceve = tk.Frame(kutular, bg=self.RENK[stil] if stil in ("kirmizi", "yesil") else R["lacivert"])
            cerceve.pack(side="left", fill="both", expand=True, padx=(0 if n == 0 else 8, 0))
            k = tk.Frame(cerceve, bg=R["kirmizi_z"] if stil == "kirmizi" else R["kart"])
            k.pack(fill="both", expand=True, padx=(5, 1), pady=1)
            tk.Label(k, text=et, bg=k["bg"], fg=R["gri"], font=(YAZI, 8), anchor="w", wraplength=max(110, 800 // len(r["ozet"]) - 24), justify="left").pack(fill="x", padx=9, pady=(6, 0))
            tk.Label(k, text=deger, bg=k["bg"], fg=self.RENK[stil], font=(YAZI, 15 if len(r["ozet"]) <= 3 else 11, "bold"), anchor="w").pack(fill="x", padx=9, pady=(0, 6))
        for b in r["bolumler"]:
            dis, k = kart(ic)
            dis.pack(fill="x", padx=14, pady=(10, 0))
            tk.Label(k, text=b["baslik"], bg=R["kart"], fg=R["lacivert"], font=(YAZI, 10, "bold"), anchor="w").pack(fill="x", pady=(0, 5))
            tablo = tk.Frame(k, bg=R["cizgi"])
            tablo.pack(fill="x")
            adet = len(b["kolonlar"])
            for i, ad in enumerate(b["kolonlar"]):
                tablo.grid_columnconfigure(i, weight=3 if i == 0 else 1, uniform=None)
                tk.Label(tablo, text=ad, bg=R["lacivert"], fg="white", font=(YAZI, 9, "bold"), anchor="w" if i == 0 else "e",
                         padx=8, pady=3).grid(row=0, column=i, sticky="nsew")
            for n, s in enumerate(b["satirlar"]):
                stil = b["stil"].get(n, "")
                zemin = R["kirmizi_z"] if stil == "kirmizi" else R["kart"]
                for i in range(adet):
                    v = s[i] if i < len(s) else ""
                    sayi = i > 0 and (i == adet - 1 or adet > 3)
                    tk.Label(tablo, text=str(v), bg=zemin, fg=self.RENK[stil], font=(YAZI, 9, "bold" if stil else "normal"),
                             anchor="e" if sayi else "w", padx=8, pady=2, wraplength=0 if sayi else 430, justify="left"
                             ).grid(row=n + 1, column=i, sticky="nsew", pady=(1, 0))
            if b.get("not"):
                tk.Label(k, text=b["not"], bg=R["kart"], fg=R["gri"], font=(YAZI, 8), anchor="w", justify="left",
                         wraplength=820).pack(fill="x", pady=(5, 0))
        if r["uyarilar"]:
            dis, k = kart(ic)
            dis.pack(fill="x", padx=14, pady=(10, 0))
            tk.Label(k, text="Uyarılar ve notlar", bg=R["kart"], fg=R["kirmizi"], font=(YAZI, 10, "bold"), anchor="w").pack(fill="x", pady=(0, 4))
            for u in r["uyarilar"]:
                tk.Label(k, text="•  " + u, bg=R["kart"], fg=R["kirmizi"], font=(YAZI, 9), anchor="w", justify="left",
                         wraplength=820).pack(fill="x", pady=1)
        tk.Frame(ic, bg=R["zemin"], height=14).pack()
        self.transient(uyg.kok)
        self.lift()
        self.focus_set()

    def _logo_goster(self):
        bayt = ayar.logo_oku()
        self.logo_resim = None
        if bayt:
            try:
                resim = tk.PhotoImage(data=base64.b64encode(bayt), format="png")
                oran = max(1, -(-resim.height() // 64), -(-resim.width() // 170))    # en çok 64 x 170 piksel
                self.logo_resim = resim.subsample(oran) if oran > 1 else resim
            except tk.TclError:
                self.logo_resim = None
        if self.logo_resim is not None:
            self.logo_yazi.configure(image=self.logo_resim, text="")
        else:
            self.logo_yazi.configure(image="", text="Ofis logosu ekle (PNG)")
        if ayar.ozel_logo_var():                    # kendi logosunu seçmiş: varsayılana dönebilir
            self.logo_don.pack(anchor="e")
        else:
            self.logo_don.pack_forget()

    def _logo_varsayilan(self):
        try:
            ayar.logo_sil()
        except OSError as e:
            messagebox.showerror("Ofis logosu", f"Logo kaldırılamadı: {e}", parent=self)
            return
        self._logo_goster()
        self.uyg._yaz("Kendi logonuz kaldırıldı; raporlarda programın varsayılan logosu çıkar.")

    def _logo_sec(self):
        yol = filedialog.askopenfilename(parent=self, title="Kendi logonuz (PNG) — raporların başlığında varsayılanın yerine çıkar",
                                         filetypes=[("PNG resmi", "*.png")])
        if not yol:
            return
        try:
            bayt = Path(yol).read_bytes()
            tk.PhotoImage(data=base64.b64encode(bayt), format="png")      # açılabiliyor mu
            ayar.logo_kaydet(bayt)
        except (OSError, ValueError, tk.TclError) as e:
            messagebox.showerror("Ofis logosu", f"Logo kullanılamadı: {e if isinstance(e, ValueError) else 'dosya açılamadı ya da PNG değil'}",
                                 parent=self)
            return
        self._logo_goster()
        self.uyg._yaz("Kendi logonuz kaydedildi; rapor PDF'lerinin başlığında varsayılan logonun yerine çıkar.")


class Uygulama:
    def __init__(self, kok, isci_sinifi=Isci, otomatik=True, acilis_bilgisi="", luca_isci_sinifi=None):
        self.kok = kok
        self.surum = guncelle.yerel_surum()
        kok.title(PROGRAM_ADI + (f" — sürüm {self.surum}" if self.surum else ""))
        kok.configure(bg=R["zemin"])
        ekran_boy = kok.winfo_screenheight()        # görev çubuğu (~48) ve pencere başlığı (~31) için pay bırak
        ekran_en = kok.winfo_screenwidth()
        self.uc_sutun = ekran_en >= GENIS_EKRAN     # Luca grubuyla 30 sorgu: geniş ekranda üç sütun
        en, boy = (min(1500, ekran_en - 36) if self.uc_sutun else 1240), min(850, ekran_boy - 120)
        kok.geometry(f"{en}x{boy}+{max(0, (kok.winfo_screenwidth() - en) // 2)}+{max(0, (ekran_boy - 79 - boy) // 2)}")
        kok.minsize(1100, 620)
        self.olaylar = queue.Queue()
        self.isci = isci_sinifi(self.olaylar)
        # Claude'un Luca işleri (komut.py luca): ana işçiyi beklemeden, ayrı Luca oturumlarında paralel (luca_havuz.py).
        # Ayrı olay kuyruğu: havuzun günlükleri ana komut kanalının 'olay kuyruğu boş mu' koşulunu (bkz. _komut_bak) etkilemesin.
        self.luca_olaylar = queue.Queue()
        self.luca_komutlar = {}                     # kid -> bekleyen/çalışan Luca komutu kaydı (durum.json 'luca_komutlar')
        self.luca_gecmis = {}                       # biten Luca komutları (son 30)
        self.luca_ham = {}                          # kid -> komut.py'nin ham isteği (ana oturuma devretmek için)
        self.luca_ana_bekleyen = []                 # havuz kullanılamadığında program boşalınca ana oturumda çalışacak istekler
        self.luca_havuz = luca_havuz.LucaHavuzu(self.luca_olaylar, self._luca_komut_geri, self._luca_ana_kuyruga,
                                                self._ana_luca_sirketleri, lambda m: self._yaz(m),
                                                **({"isci_sinifi": luca_isci_sinifi} if luca_isci_sinifi else {}))
        self.calisiyor = False
        self.kosu = False                           # Başlat/tekrar çalışıyor mu (Durdur düğmesi)
        self.toplu = None                           # sık kullanılan firmaların toplu sorgusu sürüyorsa durumu (bkz. _toplu_baslat)
        self.aktar_ayar = None                      # süren 'GİB'den aktar' görevinin ayarı (indir zinciri, komut, görev sırası)
        self.aktar_bekleyen = None                  # aktarma sonucu: görev tamamen kapanınca (calisiyor False) işlenir
        self.kosu_baslangic = None
        self.emk, self.gorunur = None, False        # giriş durumu, tarayıcı penceresi görünür mü
        self.luca = None                            # Luca oturumu (None: bakılmadı, False: giriş yok, True: bağlı)
        self.luca_p = None                          # açık Luca giriş penceresi
        self.luca_elle = None                       # görünür tarayıcıda Luca'ya elle giriş bekleniyor (True ya da sonra çağrılacak işlev)
        self.luca_oto_iste = False                  # Luca'ya otomatik giriş istendi (açılışta / oturum düşünce); _saniye_isle uygun anda gönderir
        self.luca_oto_kuyrukta = False
        self.luca_oto_son = 0.0                     # son otomatik giriş denemesinin bitişi (denemeler arası en az 20 dk)
        self.luca_firmalar = [tuple(x) for x in json_oku(LUCA_FIRMA_ONBELLEK, {}).get("liste", []) if isinstance(x, list) and len(x) == 2]
        self.luca2 = None                           # ikinci Luca hesabının oturumu (None: açılmadı, False: giriş yok, True: bağlı)
        self.luca_firmalar2 = [tuple(x) for x in json_oku(LUCA_FIRMA_ONBELLEK2, {}).get("liste", []) if isinstance(x, list) and len(x) == 2]
        self.son_kosu_firma = None                  # son çalıştırmanın firma no'su ("tekrar"da Luca eşlemesi aktarımı için)
        self.giris_p = None
        self.giris_ertelendi = False
        self.komut = None                           # komut.py ile gelen son/çalışan istek (durum.json'a yazılır)
        self.komut_gecmis = {}                      # son komutların sonuçları (id -> kayıt); istemci kendi sonucunu buradan da bulur
        self.komut_onceki = None                    # komuttan önceki kullanıcı seçimleri (koşu bitince geri yüklenir)
        self.komut_ayar = None                      # komutun arayüzde yaptığı ayarlar (kullanıcı koşu sırasında değiştirdiyse ezilmez)
        self.komut_sira = None                      # komutun işçideki görev sırası ('gorev_bitti' olayı bununla eşleşir)
        self.son_hata = ""
        self.durum_dosya_zamani = 0.0
        self.son_gunluk = time.time()               # takılma bekçisi: günlüğe son yazılan an
        self.bekci_son_bakis = time.time()
        self.bekci_tetiklendi = False
        try:                                        # program kapalıyken kalmış eski istek çalıştırılmaz (yeniden başlatma sırasında
            KOMUT_KLASORU.mkdir(parents=True, exist_ok=True)       # bırakılmış taze — 10 dk'dan yeni — istek korunur)
            if KOMUT_ISTEK.is_file() and time.time() - KOMUT_ISTEK.stat().st_mtime > 600:
                KOMUT_ISTEK.unlink()
        except OSError:
            pass
        try:
            KOMUT_LUCA_KLASORU.mkdir(parents=True, exist_ok=True)
            for eski in KOMUT_LUCA_KLASORU.iterdir():
                eski.unlink()
        except OSError:
            pass
        self.son_kontrol = self.son_etkinlik = time.time()
        kok.bind_all("<Button-1>", lambda e: setattr(self, "son_etkinlik", time.time()), add="+")
        kok.bind_all("<Key>", lambda e: setattr(self, "son_etkinlik", time.time()), add="+")
        self.secili_id = None
        self.tum, self.gorunen = [], []
        self.bitis = None
        self.sorgu_durumu, self.sorgu_bilgi = {}, {}
        self.onceki = None                          # seçilen firma/dönemde önceden indirilmiş verinin özeti (arka planda okunur)
        self.onceki_sira = 0                        # yalnız en son istenen okuma kabul edilir
        self.onceki_zamanlayici = None
        self.onceki_yollar = {}                     # nottaki bağlantıların açtığı dosya/klasör
        self.kosu_hedef = None                      # son Başlat'ın (firma no, ay, yıl): sorgu kutularındaki canlı sonuçlar buna aittir
        self.beyan_kosu = False                     # 'Verilen beyannameyi indir' görevi gönderildi ve bitmedi (Başlat kilitli, Durdur açık)
        self.beyan_sira = None                      # o görevin işçideki sırası ('gorev_bitti' olayı bununla eşleşir)
        self.ayarlar = ayar.ayarlari_oku()
        self.kayitli_secim = secim_kaydi_oku(self.ayarlar)      # kullanıcının kaydettiği "İndirilecekler" seçimi (yoksa None)
        self.secim_gocu = bool(self.kayitli_secim and self.kayitli_secim.get("goc"))
        if self.secim_gocu:                         # eski kayıt: KDV dışı sorgular çıkarıldı, yeni sürümle yazılır (günlüğe sonra yazılır)
            ks = self.kayitli_secim
            try:
                self.ayarlar = ayar.ayar_yaz(**{SECIM_ANAHTARI: {"secili": ks["secili"], "bilinen": ks["bilinen"], "earsiv_gib": ks["earsiv_gib"],
                                                                 "pdf": ks["pdf"], "tarih": ks["tarih"], "surum": SECIM_SURUMU}})
            except OSError:
                pass
        # kayıt kökü: firma klasörlerinin ana klasörü (bilgisayara göre değişir; bkz. ayar.py). Tanımlı ama erişilemiyorsa ayar korunur.
        self.kok_yolu, self.kok_durumu = ayar.kayit_koku(self.ayarlar)
        if self.kok_yolu is not None:
            cikti.FIRMALAR = Path(self.kok_yolu)
        self.eslesme_hatasi = None                  # firmalar.json bozuksa uyarı metni
        self.kok_soruluyor = 0                       # >0: kayıt klasörü penceresi/seçicisi açık (arka plan giriş denetimi beklesin)
        onceki = date.today().replace(day=1)
        self.ay_no, self.yil_no = (12, onceki.year - 1) if onceki.month == 1 else (onceki.month - 1, onceki.year)
        self._listeyi_kur()
        try:
            ttk.Style().configure("TEntry", padding=3)
        except tk.TclError:
            pass

        self._ust_bant()
        if self.ayarlar.get("onizleme_acik") and onizleme.destek():     # canlı izleme son kapanışta açıktıysa yeniden açılır
            kok.after(800, lambda: self._onizleme_ac(kaydet=False))
        self.govde = govde = tk.Frame(kok, bg=R["zemin"])
        govde.pack(fill="both", expand=True, padx=12, pady=12)
        sol = tk.Frame(govde, bg=R["zemin"], width=372)
        sol.pack(side="left", fill="y")
        sol.pack_propagate(False)
        sag = tk.Frame(govde, bg=R["zemin"])
        sag.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self._sol_sutun(sol)
        self._sag_sutun(sag)
        # Firma panosu (kullanıcı kararı 27.11.2026): klasik ekranın durum değişkenlerini paylaşan ikinci görünüm (pano.py)
        self.pano_g = pano.Pano(kok, self, sys.modules[__name__])
        g = self.ayarlar.get("gorunum")
        self.gorunum = g if g in ("pano", "klasik") else "klasik"

        self._suz()
        self._donem_guncelle()
        self._durum_goster()
        self._kok_goster()
        self._gorunum_uygula(self.gorunum, kaydet=False)
        kok.protocol("WM_DELETE_WINDOW", self._kapat)
        kok.after(150, self._olaylari_isle)
        kok.after(1000, self._saniye)
        kok.after(500, self._luca_komut_bak)
        self._yaz("Program açıldı. Tarayıcı arka planda çalışır; giriş gerekirse giriş penceresi açılır.")
        if self.secim_gocu:
            self._yaz("Kayıtlı indirilecekler seçimi güncellendi: KDV işinde gerekmeyen sorgular (bordro, SGK 6661, Ödeme/Alındı, "
                      "GİB tahsilat) işaretten çıkarıldı. MUHSGK için hazır seçimlerden 'MUHSGK'yı kullanın.")
        self.ara.focus_set()
        if self.eslesme_hatasi:
            self._yaz("UYARI: " + self.eslesme_hatasi)
        if not self._kok_var():
            self._yaz("Kayıt klasörü seçilmedi." if self.kok_yolu is None else f"UYARI: kayıt klasörüne erişilemiyor: {self.kok_yolu}")
        if acilis_bilgisi:
            self._yaz(acilis_bilgisi)
        if otomatik:
            kok.after(400, self._ilk_acilis)

    def _ilk_acilis(self):
        """Kayıt klasörü yoksa önce o sorulur (giriş penceresiyle üst üste binmesin), sonra tarayıcı arka planda açılır.
        Luca'ya otomatik giriş açıksa (kayıtlı bilgi + Authenticator) tarayıcı baştan ekran dışı açılır ve Luca'ya da girilir;
        E-Mükellef güvenlik kodu (captcha) gerekiyorsa Luca girişi o pencere kapanınca başlar."""
        if not self._kok_var():
            self._kok_gerekli()
        if self._luca_oto_acik():
            self.luca_oto_iste = True
            self.isci.gonder("tarayici_ac", gorunur=False, ekran_disi=True)
        else:
            self.isci.gonder("tarayici_ac", gorunur=False)

    def _luca_oto_acik(self):
        return self.ayarlar.get("luca_oto_giris", True) is not False and tarayici.luca_oto_mumkun()

    def _luca_oto_bak(self):
        """Saniyede bir: Luca'ya otomatik giriş istendiyse ve şimdi uygunsa (boşta, giriş penceresi yok, kullanıcı yakın zamanda etkin,
        son denemeden 20 dk geçmiş, otomatik giriş durdurulmamış) görevi BİR kez gönderir."""
        if not self.luca_oto_iste or self.luca_oto_kuyrukta:
            return
        if self.luca is True or not self._luca_oto_acik():
            self.luca_oto_iste = False
            return
        if tarayici.LUCA_OTO["dur"]:
            self.luca_oto_iste = False
            self._yaz(f"Luca'ya otomatik giriş durduruldu ({tarayici.LUCA_OTO['dur']}); Luca'ya 'Luca girişi' ile elle girin.")
            return
        if (self.calisiyor or self.kosu or self.beyan_kosu or self.toplu or not self._isci_bos()
                or (self.giris_p is not None and not getattr(self.isci, "ekran_disi", False))   # E-Mükellef girişi beklenirken de girilir (tarayıcı yeniden açılmadan)
                or self.luca_p is not None or self.luca_elle or (self.gorunur and self.emk is not True) or self.kok_soruluyor
                or self.luca is None):
            return
        if time.time() - self.son_etkinlik >= OTURUM_SAAT * 3600 or time.time() - self.luca_oto_son < 20 * 60:
            return
        self.luca_oto_iste = False
        self.luca_oto_kuyrukta = True
        self.isci.gonder("luca_oto_giris")

    # ------------------------------------------------------------ kayıt klasörü (firma klasörlerinin ana klasörü)
    def _kok_var(self):
        try:
            return self.kok_yolu is not None and Path(self.kok_yolu).is_dir()
        except OSError:
            return False

    def _isci_bos(self):
        kuyruk = getattr(self.isci, "gorevler", None)
        return kuyruk is None or kuyruk.empty()

    def _kok_goster(self):
        """Üst banttaki kayıt klasörü yazısı (tıklanınca değiştirilir)."""
        if self.kok_yolu is not None and self._kok_var():
            self.kok_yazi.pack_forget()              # sorun yok: yol 'Ayarlar' menüsünde görünür
            return
        if self.kok_yolu is None:
            metin = "Kayıt klasörü seçilmedi — seçmek için tıklayın"
        else:
            yol = str(self.kok_yolu)
            metin = "Kayıt klasörüne erişilemiyor: " + (yol if len(yol) <= 44 else yol[:14] + "…" + yol[-28:])
        self.kok_yazi.configure(text=metin, fg="#f0b43c")
        self.kok_yazi.pack(side="left", padx=(0, 10), after=self.ust_baslik)

    def _kok_penceresi(self):
        if self.kok_yolu is None or not self._kok_var():
            self._kok_gerekli()
            return
        if messagebox.askyesno("Kayıt klasörü", f"Firma dosyalarının kaydedildiği ana klasör:\n\n{self.kok_yolu}\n\n"
                               "Her firmanın kendi klasörü bunun içindedir. Değiştirmek ister misiniz?", default="no", parent=self.kok):
            self._kok_sec()

    def _kok_gerekli(self):
        self.kok_soruluyor += 1                      # pencere açıkken arka plan giriş denetimi beklesin (üstüne pencere açılmasın)
        try:
            return self._kok_gerekli_ic()
        finally:
            self.kok_soruluyor -= 1

    def _kok_gerekli_ic(self):
        """Kayıt klasörü kullanılabilir mi; değilse kullanıcıya sorar / uyarır. Kullanılabilir (hâle geldiyse) True."""
        if self._kok_var():
            return True
        if self.kok_yolu is not None:               # tanımlı ama erişilemiyor: ayar korunur, başka klasöre kendiliğinden geçilmez
            if not messagebox.askyesno("Kayıt klasörüne erişilemiyor",
                                       f"{self.kok_yolu}\n\nklasörüne şu an erişilemiyor (ağ sürücüsü ya da harici disk bağlı olmayabilir). "
                                       "Bağlayıp yeniden deneyin.\n\nBunun yerine BAŞKA bir kayıt klasörü seçmek ister misiniz?",
                                       default="no", parent=self.kok):
                self._kok_goster()
                return False
        else:
            messagebox.showinfo("Kayıt klasörü", "Firma dosyalarının kaydedileceği ANA klasörü seçin.\n\nİçinde her firmanın kendi klasörü "
                                "olur (ör. D:\\Firmalar). Sonradan üstteki 'Ayarlar' menüsünden değiştirebilirsiniz.",
                                parent=self.kok)
        return self._kok_sec()

    def _kok_sec(self):
        self.kok_soruluyor += 1
        try:
            return self._kok_sec_ic()
        finally:
            self.kok_soruluyor -= 1

    def _kok_sec_ic(self):
        """Klasör seçtirir ve kayıt klasörü yapar. Seçildiyse True."""
        if self.calisiyor or self.kosu or self.beyan_kosu or not self._isci_bos():
            messagebox.showinfo("Kayıt klasörü", "Bir işlem sürerken kayıt klasörü değiştirilemez; bitince yeniden deneyin.", parent=self.kok)
            return False
        ilk = str(self.kok_yolu) if self._kok_var() else str(Path.home())
        secilen = filedialog.askdirectory(parent=self.kok, title="Firma dosyalarının kaydedileceği ana klasör", initialdir=ilk, mustexist=True)
        if not secilen:
            return False
        yol = Path(secilen)
        try:
            if not yol.is_dir():
                raise OSError("klasör bulunamadı")
            if (yol / "KDV").is_dir() and not messagebox.askyesno(
                    "Kayıt klasörü", f"{yol}\n\nBu klasör bir FİRMA klasörüne benziyor (içinde 'KDV' klasörü var). Ana klasör, firma "
                    "klasörlerinin ÜSTÜNDEKİ klasördür.\n\nYine de bu klasör kullanılsın mı?", default="no", parent=self.kok):
                return False
            deneme = yol / ".kdv_onhazirlik_yazma_denemesi.tmp"     # yazma yetkisi: is_dir bunu göstermez
            deneme.write_bytes(b"")
            deneme.unlink()
        except OSError as e:
            messagebox.showerror("Kayıt klasörü", f"{yol}\n\nklasörü kullanılamıyor (yazılamıyor ya da erişilemiyor):\n{e}", parent=self.kok)
            return False
        try:
            self.ayarlar = ayar.ayar_yaz(**{ayar.KOK_ANAHTARI: str(yol)})
        except OSError as e:
            messagebox.showerror("Kayıt klasörü", f"Ayar kaydedilemedi: {e}", parent=self.kok)
            return False
        self._kok_uygula(yol)
        return True

    def _kok_uygula(self, yol):
        """Yeni kayıt klasörüne geçer: eski çalıştırmanın durumu ve önbellekler temizlenir (eski sonuç yeni klasöre yazılmasın)."""
        self.kok_yolu, self.kok_durumu = Path(yol), "ayar"
        cikti.FIRMALAR = Path(yol)
        _ONCEKI_ONBELLEK.clear()
        self.onceki, self.kosu_hedef, self.bitis = None, None, None
        self.isci.gonder("son_unut", sessiz=True)
        self._durumlari_sifirla()
        self._alt_goster("gunluk")
        secili = self.secili_id
        self._listeyi_kur()
        self.secili_id = secili
        self._suz()
        self._firma_goster()
        self._kok_goster()
        self._pano_yenile()
        self._yaz(f"Kayıt klasörü: {yol}")

    # ------------------------------------------------------------ üst bant
    def _ust_bant(self):
        ust = tk.Frame(self.kok, bg=R["lacivert"], height=54)
        ust.pack(fill="x")
        ust.pack_propagate(False)
        self.ust_baslik = tk.Label(ust, text=PROGRAM_ADI, bg=R["lacivert"], fg="white", font=(YAZI, 13, "bold"))
        self.ust_baslik.pack(side="left", padx=(18, 12))
        # kayıt klasörü ve E-Mükellef adresi 'Ayarlar' menüsündedir (kullanıcı isteği 27.11.2026: bant sade kalsın);
        # klasör seçilmemiş / erişilemiyorsa uyarı yazısı yine bantta görünür (_kok_goster)
        self.kok_yazi = tk.Label(ust, text="", bg=R["lacivert"], fg="#f0b43c", font=(YAZI, 9), cursor="hand2")
        self.kok_yazi.bind("<Button-1>", lambda e: self._kok_penceresi())
        self.b_gorunum = tk.Button(ust, text="", command=self._gorunum_degistir, relief="flat", bd=0, bg="#e8eef6", fg=R["lacivert"],
                                   activebackground="white", activeforeground=R["lacivert"], font=(YAZI, 9, "bold"), padx=10, pady=3,
                                   cursor="hand2")
        self.b_gorunum.pack(side="left", padx=(4, 0))
        self.onizleme_p = None                      # canlı önizleme penceresi (onizleme_pencere.py)
        if onizleme.destek():
            self.b_onizleme = tk.Button(ust, text="◉  Canlı izleme", command=self._onizleme_degistir, relief="flat", bd=0, bg="#2d4d78",
                                        fg="white", activebackground="#3a5f90", activeforeground="white", font=(YAZI, 9), padx=10, pady=3,
                                        cursor="hand2")
            self.b_onizleme.pack(side="left", padx=(8, 0))
            self.kok.bind_all("<F9>", lambda e: self._onizleme_degistir(), add="+")
        self.b_ayar = tk.Button(ust, text="⚙  Ayarlar", command=self._ayar_menusu, relief="flat", bd=0, bg="#2d4d78", fg="white",
                                activebackground="#3a5f90", activeforeground="white", font=(YAZI, 9), padx=10, pady=3, cursor="hand2")
        self.b_ayar.pack(side="left", padx=(8, 0))
        self.b_tarayici = tk.Button(ust, text="Tarayıcıyı göster", command=lambda: self.tarayici_goster(not self.gorunur), relief="flat", bd=0,
                                    bg="#2d4d78", fg="white", activebackground="#3a5f90", activeforeground="white", font=(YAZI, 9),
                                    padx=10, pady=3, cursor="hand2")
        self.b_tarayici.pack(side="right", padx=(8, 18))
        self.b_giris = tk.Button(ust, text="Giriş yap", command=self.giris_ac, relief="flat", bd=0, bg="#e8a317", fg="#1f2933",
                                 activebackground="#f0b43c", font=(YAZI, 9, "bold"), padx=10, pady=3, cursor="hand2")
        self.durum_yazi = tk.Label(ust, text="", bg=R["lacivert"], fg="white", font=(YAZI, 9))
        self.durum_yazi.pack(side="right")
        self.nokta = tk.Canvas(ust, width=12, height=12, bg=R["lacivert"], highlightthickness=0)
        self.nokta.pack(side="right", padx=(0, 6))
        self.nokta_no = self.nokta.create_oval(1, 1, 11, 11, fill="#9aa3af", outline="")
        self.b_luca = tk.Button(ust, text="Luca girişi", command=self.luca_giris_ac, relief="flat", bd=0, bg="#2d4d78", fg="white",
                                activebackground="#3a5f90", activeforeground="white", font=(YAZI, 9), padx=8, pady=2, cursor="hand2")
        self.luca_yazi = tk.Label(ust, text="", bg=R["lacivert"], fg="white", font=(YAZI, 9))
        self.luca_yazi.pack(side="right", padx=(0, 18))
        self.luca_nokta = tk.Canvas(ust, width=12, height=12, bg=R["lacivert"], highlightthickness=0)
        self.luca_nokta.pack(side="right", padx=(0, 6))
        self.luca_nokta_no = self.luca_nokta.create_oval(1, 1, 11, 11, fill="#9aa3af", outline="")

    def _kisayol_olustur(self):
        """Ayarlar > Masaüstü kısayolu oluştur: kullanıcı sildiyse de yeniden kurar (12.12.2026)."""
        try:
            import kisayol
        except Exception as e:
            messagebox.showerror(PROGRAM_ADI, f"Kısayol modülü yüklenemedi: {e}", parent=self.kok)
            return

        def bitti(ok):                              # iş parçacığından: Tk'ye doğrudan değil olay kuyruğuyla
            self.olaylar.put(("log", "Masaüstüne program kısayolu kondu." if ok else
                              f"Masaüstü kısayolu oluşturulamadı. Ayrıntı: {kisayol.GUNLUK}"))
        self._yaz("Masaüstü kısayolu oluşturuluyor…")
        kisayol.arka_planda_kur(zorla=True, bitince=bitti)

    def _ayar_menusu(self):
        """Üst banttaki 'Ayarlar' düğmesinin menüsü: seyrek değişen ayarlar ve sık açılan yerler."""
        if not hasattr(self, "ayar_menu"):          # tek menü nesnesi: her açılışta içeriği yenilenir (birikmesin)
            self.ayar_menu = tk.Menu(self.kok, tearoff=0, font=(YAZI, 9))
        menu = self.ayar_menu
        menu.delete(0, "end")
        yol = str(self.kok_yolu) if self.kok_yolu is not None else "seçilmedi"
        ofis = emukellef.ADRES.replace("https://", "").removesuffix("." + ayar.EMUKELLEF_ALANI)
        menu.add_command(label=f"Kayıt klasörü: {yol}   —   değiştir…", command=self._kok_penceresi)
        menu.add_command(label=f"E-Mükellef adresi: {ofis}   —   değiştir…", command=self._adres_degistir)
        menu.add_command(label="E-Mükellef Authenticator anahtarı…", command=self._emk_totp)
        menu.add_command(label="Mihsap giriş bilgileri…", command=self._mihsap_bilgi)
        menu.add_command(label="Masaüstü kısayolu oluştur", command=self._kisayol_olustur)
        menu.add_command(label="Mihsap Desktop'u bağlantı portuyla aç / yeniden başlat…", command=self._mihsap_md_baslat)
        if not hasattr(self, "mihsap_md_v"):
            self.mihsap_md_v = tk.BooleanVar()
        self.mihsap_md_v.set(bool(self.ayarlar.get("mihsap_md_yeniden")))
        menu.add_checkbutton(label="Mihsap Desktop portsuz açıksa sormadan kapatıp portla aç", variable=self.mihsap_md_v,
                             command=self._mihsap_md_degistir)
        menu.add_command(label="E-Mükellef oturumunu kapat (çıkış)", command=self._emk_cikis,
                         state="normal" if self.emk is True else "disabled")
        menu.add_checkbutton(label="Luca yazma izni (Claude: fiş girme/düzeltme)", command=self._luca_yazma_degistir,
                             variable=self._luca_yazma_degiskeni())
        if not hasattr(self, "luca_oto_v"):
            self.luca_oto_v = tk.BooleanVar()
        self.luca_oto_v.set(self.ayarlar.get("luca_oto_giris", True) is not False)
        menu.add_checkbutton(label="Luca'ya otomatik giriş (açılışta ve oturum düşünce)", variable=self.luca_oto_v,
                             command=self._luca_oto_degistir)
        menu.add_command(label="Luca ikinci hesap (855'li) girişi…" + ("   —   bağlı" if self.luca2 is True else ""),
                         command=lambda: self.luca_giris_ac(hesap="ikinci"))
        menu.add_command(label="Seçili firmanın Luca eşlemesini değiştir…", command=self._luca_eslesme_degistir,
                         state="normal" if self._secili() and (self.luca_firmalar or self.luca_firmalar2) else "disabled")
        menu.add_command(label="Luca ikinci hesap firma eşleme önerisi…", command=lambda: self._luca2_oneri(elle=True),
                         state="normal" if self.luca_firmalar2 else "disabled")
        alt = tk.Menu(menu, tearoff=0)
        if not hasattr(self, "luca_isci_v"):
            self.luca_isci_v = tk.IntVar()
        self.luca_isci_v.set(luca_havuz.isci_sayisi())
        for n in (0, 1, 2, 3, 4, 6):
            alt.add_radiobutton(label="Kapalı (sırayla, ana oturumda)" if n == 0 else f"{n} oturum", value=n, variable=self.luca_isci_v,
                                command=self._luca_isci_degistir)
        menu.add_cascade(label="Claude'un paralel Luca oturumları", menu=alt)
        menu.add_separator()
        menu.add_command(label="Kayıt klasörünü aç", command=lambda: self._ac(self.kok_yolu),
                         state="normal" if self._kok_var() else "disabled")
        menu.add_command(label="Günlük dosyasını aç", command=lambda: self._ac(GUNLUK))
        try:
            menu.tk_popup(self.b_ayar.winfo_rootx(), self.b_ayar.winfo_rooty() + self.b_ayar.winfo_height() + 2)
        finally:
            menu.grab_release()

    def _emk_cikis(self):
        """E-Mükellef oturumunu kapatır (yalnız çerezler; kayıtlı şifre ve Luca oturumu kalır). Çıkınca giriş penceresi kendiliğinden açılır."""
        def mesgul():
            return bool(self.calisiyor or self.kosu or self.beyan_kosu or self.toplu)
        if mesgul():
            messagebox.showinfo("E-Mükellef çıkışı", "Bir işlem sürerken çıkış yapılamaz; bitince yeniden deneyin.", parent=self.kok)
            return
        if not messagebox.askyesno("E-Mükellef çıkışı", "E-Mükellef oturumu kapatılsın mı?\n\nKayıtlı e-posta/şifre ve Luca oturumu "
                                   "silinmez; yeniden giriş için güvenlik kodu istenir.", default="no", parent=self.kok):
            return
        if mesgul():                                # onay beklenirken iş başlamış olabilir
            return
        self.giris_ertelendi = False
        self.isci.gonder("emk_cikis")

    def _mihsap_bilgi(self):
        """Mihsap kullanıcı adı / şifresi (Windows DPAPI ile bu bilgisayarda saklanır). Program Mihsap sorgularında bununla girer."""
        kul0, sifre0 = mihsap_kasasi.oku()
        p = tk.Toplevel(self.kok)
        p.title("Mihsap giriş bilgileri")
        p.resizable(False, False)
        p.configure(bg=R["kart"])
        p.transient(self.kok)
        ana = tk.Frame(p, bg=R["kart"], padx=18, pady=14)
        ana.pack(fill="both", expand=True)
        tk.Label(ana, text="Mihsap giriş bilgileri", bg=R["kart"], fg=R["lacivert"], font=(YAZI, 13, "bold")).grid(row=0, column=0, columnspan=2, sticky="w")
        tk.Label(ana, text="Şifre bu bilgisayarda Windows şifrelemesiyle saklanır; program Mihsap sorgularında oturum yoksa bununla girer.\n"
                           "Mihsap'ta yalnız listeler okunur ve belgeler indirilir, hiçbir şey değiştirilmez.",
                 bg=R["kart"], fg=R["gri"], font=(YAZI, 9), justify="left", wraplength=420).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 10))
        tk.Label(ana, text="Kullanıcı adı (e-posta)", bg=R["kart"], font=(YAZI, 9)).grid(row=2, column=0, sticky="w")
        e_kul = ttk.Entry(ana, width=34)
        e_kul.grid(row=2, column=1, sticky="w", padx=(8, 0), pady=2)
        e_kul.insert(0, kul0)
        tk.Label(ana, text="Şifre", bg=R["kart"], font=(YAZI, 9)).grid(row=3, column=0, sticky="w")
        e_sifre = ttk.Entry(ana, width=34, show="•")
        e_sifre.grid(row=3, column=1, sticky="w", padx=(8, 0), pady=2)
        mesaj = tk.Label(ana, text=("Kayıtlı bilgi var; değiştirmek için yeni şifreyi yazın." if sifre0 else ""), bg=R["kart"], fg=R["gri"],
                         font=(YAZI, 9))
        mesaj.grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))

        def kaydet():
            kul, sifre = e_kul.get().strip(), e_sifre.get()
            if not kul or not sifre:
                mesaj.configure(text="Kullanıcı adı ve şifreyi yazın.", fg=R["kirmizi"])
                return
            try:
                mihsap_kasasi.kaydet(kul, sifre)
            except Exception as e:
                mesaj.configure(text=f"Kaydedilemedi ({type(e).__name__}).", fg=R["kirmizi"])
                return
            tarayici.MIHSAP_OTO["dur"] = None       # yeni bilgiyle yeniden denenebilir
            self._yaz("Mihsap giriş bilgileri kaydedildi.")
            p.destroy()

        def sil():
            mihsap_kasasi.sil()
            self._yaz("Mihsap giriş bilgileri silindi.")
            p.destroy()
        dugmeler = tk.Frame(ana, bg=R["kart"])
        dugmeler.grid(row=5, column=0, columnspan=2, sticky="e", pady=(12, 0))
        dugme(dugmeler, "Kaydet", kaydet, ana=True).pack(side="right")
        if sifre0:
            dugme(dugmeler, "Kayıtlı bilgiyi sil", sil).pack(side="right", padx=(0, 8))
        e_sifre.bind("<Return>", lambda e: kaydet())
        (e_sifre if kul0 else e_kul).focus_set()

    def _emk_totp(self):
        """Oturum açıkken de (giriş penceresi açılmadan) kayıtlı E-Mükellef hesabının Authenticator anahtarını tanımlar/siler."""
        kul = giris_kasasi.oku()[0]
        if not kul:
            messagebox.showinfo("Authenticator anahtarı", "Kayıtlı E-Mükellef hesabı yok. Anahtarı, giriş penceresindeki "
                                "'Authenticator anahtarı' bağlantısından tanımlayın.", parent=self.kok)
            return
        TotpPenceresi(self.kok, GirisPenceresi._totp_adi(kul), f"E-Mükellef {eposta_maske(kul)}", hizmet="E-Mükellef",
                      aranan=("mükellef", "mukellef"))

    def _luca_yazma_degiskeni(self):
        if not hasattr(self, "luca_yazma_v"):
            self.luca_yazma_v = tk.BooleanVar(value=bool(self.ayarlar.get("luca_yazma")))
        self.luca_yazma_v.set(bool(self.ayarlar.get("luca_yazma")))
        return self.luca_yazma_v

    def _luca_yazma_degistir(self):
        acik = bool(self.luca_yazma_v.get())
        try:
            self.ayarlar = ayar.ayar_yaz(luca_yazma=acik or None)
        except (RuntimeError, OSError) as e:
            self.luca_yazma_v.set(not acik)
            self._yaz(f"UYARI: ayar kaydedilemedi ({e})")
            return
        self._yaz("Luca yazma izni AÇILDI: Claude komut.py ile Luca'da fiş girebilir/düzeltebilir." if acik
                  else "Luca yazma izni kapatıldı: Claude Luca'da yalnız okuyabilir.")

    def _mihsap_md_baslat(self):
        """Mihsap entegratör sorgusu (mihsap_ent) Mihsap Desktop'tan yapılır; uygulama bağlantı portuyla açık olmalı."""
        if not sistem.WINDOWS:
            messagebox.showinfo("Mihsap Desktop", sistem.yalniz_windows("Mihsap Desktop"), parent=self.kok)
            return
        d = mihsap_masaustu.durum()["durum"]
        if d == "kurulu_degil":
            messagebox.showinfo("Mihsap Desktop", "Mihsap Desktop bu bilgisayarda kurulu değil.", parent=self.kok)
            return
        if d == "portlu":
            messagebox.showinfo("Mihsap Desktop", "Mihsap Desktop zaten bağlantı portuyla açık; entegratör sorgusu kullanılabilir.",
                                parent=self.kok)
            return
        if d == "portsuz" and not messagebox.askyesno(
                "Mihsap Desktop", "Mihsap Desktop bağlantı portu olmadan açık.\n\nKapatılıp portla yeniden açılsın mı? Uygulamada süren "
                "bir iş varsa kesilir.\n\nPort yalnız bu bilgisayardan erişilebilir ve uygulama kapanınca kapanır.", parent=self.kok):
            return
        self.isci.gonder("mihsap_md_baslat", yeniden=(d == "portsuz"))

    def _mihsap_md_degistir(self):
        acik = bool(self.mihsap_md_v.get())
        try:
            self.ayarlar = ayar.ayar_yaz(mihsap_md_yeniden=True if acik else None)
        except (RuntimeError, OSError) as e:
            self.mihsap_md_v.set(not acik)
            self._yaz(f"UYARI: ayar kaydedilemedi ({e})")
            return
        self._yaz("Mihsap Desktop portsuz açıksa sorgudan önce program kapatıp portla açacak." if acik else
                  "Mihsap Desktop portsuz açıksa entegratör sorgusu çalıştırılmayacak (Ayarlar menüsünden yeniden başlatın).")

    def _luca_oto_degistir(self):
        acik = bool(self.luca_oto_v.get())
        try:
            self.ayarlar = ayar.ayar_yaz(luca_oto_giris=None if acik else False)
        except (RuntimeError, OSError) as e:
            self.luca_oto_v.set(not acik)
            self._yaz(f"UYARI: ayar kaydedilemedi ({e})")
            return
        if acik and not tarayici.luca_oto_mumkun():
            self._yaz("Luca'ya otomatik giriş açıldı, ancak kayıtlı Luca bilgisi ya da Authenticator anahtarı yok: Luca giriş "
                      "penceresinde bilgileri kaydedip anahtarı tanımlayın.")
        else:
            self._yaz("Luca'ya otomatik giriş " + ("açıldı." if acik else "kapatıldı."))
        if acik:                                    # durdurma nedeni ve 20 dk bekleme korunur (aynı parola hemen yeniden gönderilmesin)
            self.luca_oto_iste = self.luca is not True

    def _luca_isci_degistir(self):
        n = int(self.luca_isci_v.get())
        try:
            self.ayarlar = ayar.ayar_yaz(luca_isci_sayisi=n)
        except (RuntimeError, OSError) as e:
            self.luca_isci_v.set(luca_havuz.isci_sayisi())
            self._yaz(f"UYARI: ayar kaydedilemedi ({e})")
            return
        self._yaz(f"Claude'un Luca işleri: en çok {n} paralel Luca oturumu." if n
                  else "Claude'un Luca işleri: paralel oturum kapalı (program boşalınca ana Luca oturumunda sırayla).")

    def _adres_degistir(self):
        """E-Mükellef adresini (ofisi) değiştirir. Adres çalışırken değişmez: ayar yazılır ve program kapanır.
        Başka ofisin verisi karışmasın diye mükellef listesi önbelleği, kayıtlı giriş ve firma eşlemesi ayrılır."""
        if self.calisiyor or self.kosu or self.beyan_kosu or not self._isci_bos():
            messagebox.showinfo("E-Mükellef adresi", "Bir işlem sürerken adres değiştirilemez; bitince yeniden deneyin.", parent=self.kok)
            return
        eski = emukellef.ADRES
        yeni = adres_sor(self.kok, eski)
        if not yeni or yeni == eski:
            return
        if not messagebox.askyesno("E-Mükellef adresi", f"E-Mükellef adresi değiştirilsin mi?\n\n{eski}\n→ {yeni}\n\nBu, BAŞKA bir ofis "
                                   "hesabına geçmek demektir: kayıtlı E-Mükellef girişi ve mükellef listesi silinir, firma → klasör "
                                   "eşlemeleri ayrı bir dosyaya alınır (eski adrese dönerseniz geri gelir). Program kapanır; yeniden "
                                   "açtığınızda yeni adresle giriş yaparsınız.", default="no", parent=self.kok):
            return
        try:
            self.ayarlar = ayar.ayar_yaz(**{ayar.ADRES_ANAHTARI: yeni, "son_firmalar": None})
        except OSError as e:
            messagebox.showerror("E-Mükellef adresi", f"Ayar kaydedilemedi: {e}", parent=self.kok)
            return
        yol = Path(FIRMALAR_JSON)

        def yedek(adres):
            return yol.with_name(f"firmalar.{adres.replace('https://', '')}.json")
        try:
            MUKELLEF_ONBELLEK.unlink(missing_ok=True)
            giris_kasasi.sil()
            if yol.is_file():
                os.replace(yol, yedek(eski))
            if yedek(yeni).is_file():
                os.replace(yedek(yeni), yol)
        except OSError as e:
            messagebox.showwarning("E-Mükellef adresi", f"Eski ofisin dosyaları tam ayrılamadı: {e}", parent=self.kok)
        messagebox.showinfo("E-Mükellef adresi", "Adres kaydedildi. Program şimdi kapanacak; yeniden açın.", parent=self.kok)
        self._kapat()

    def _durum_goster(self):
        if self.emk is True:
            renk, metin = "#35c46a", "E-Mükellef: bağlı"
        elif self.emk is False:
            renk, metin = "#e8a317", "E-Mükellef: giriş gerekli" + (" — açılan tarayıcıda giriş yapın" if self.gorunur else "")
        else:
            renk, metin = "#9aa3af", "E-Mükellef: bağlanılıyor…"
        self.nokta.itemconfigure(self.nokta_no, fill=renk)
        self.durum_yazi.configure(text=metin)
        self.b_tarayici.configure(text="Tarayıcıyı gizle" if self.gorunur else "Tarayıcıyı göster")
        if self.emk is False and not self.gorunur:
            self.b_giris.pack(side="right", padx=(8, 0), before=self.durum_yazi)
        else:
            self.b_giris.pack_forget()
        self.luca_nokta.itemconfigure(self.luca_nokta_no, fill="#35c46a" if self.luca is True else "#9aa3af")
        self.luca_yazi.configure(text=self._luca_durum_metni())
        if self.luca is True:
            self.b_luca.pack_forget()
        else:
            self.b_luca.pack(side="right", padx=(0, 14), before=self.luca_yazi)

    # ------------------------------------------------------------ sol sütun
    def _sol_sutun(self, sol):
        # 1) firma
        dis, k = kart(sol)
        dis.pack(fill="x")
        ilk_kart = dis
        b = baslik(k, "FİRMA", 1)
        b.pack(fill="x", pady=(0, 7))
        tk.Label(b, text="ünvan veya VKN yazarak arayın", bg=R["kart"], fg=R["acik_gri"], font=(YAZI, 8)).pack(side="right")
        self.ara = ttk.Entry(k)
        self.ara.pack(fill="x")
        self.ara.bind("<KeyRelease>", self._suz)
        self.ara.bind("<Return>", lambda e: self._ilkini_sec())
        self.ara.bind("<Down>", lambda e: (self.liste.focus_set(), self.liste.selection_set(0)) if self.gorunen else None)
        self.sonlar = tk.Frame(k, bg=R["kart"])
        self.sonlar.pack(fill="x", pady=(6, 5))
        self.sik_satir = tk.Frame(k, bg=R["kart"])          # sık kullanılan firmalar + toplu sorgu (kullanıcı isteği 26.11.2026)
        self.sik_satir.pack(fill="x", pady=(0, 5))
        lc = tk.Frame(k, bg=R["cizgi"])
        lc.pack(fill="x")
        self.liste = tk.Listbox(lc, height=5, exportselection=False, activestyle="none", relief="flat", bd=0, highlightthickness=0,
                                font=(YAZI, 9), selectbackground=R["secili_z"], selectforeground=R["yazi"])
        kay = ttk.Scrollbar(lc, orient="vertical", command=self.liste.yview)
        self.liste.config(yscrollcommand=kay.set)
        kay.pack(side="right", fill="y", padx=(0, 1), pady=1)
        self.liste.pack(side="left", fill="x", expand=True, padx=(1, 0), pady=1)
        self.liste.bind("<<ListboxSelect>>", self._listeden_sec)
        self.liste.bind("<Return>", self._listeden_sec)
        self.liste_bilgi = tk.Label(k, text="", bg=R["kart"], fg=R["acik_gri"], font=(YAZI, 8), anchor="w")
        self.liste_bilgi.pack(fill="x")
        sc = tk.Frame(k, bg=R["yesil"])
        sc.pack(fill="x", pady=(5, 0))
        self.secilen_kutu = tk.Frame(sc, bg=R["yesil_z"])
        self.secilen_kutu.pack(fill="x", padx=(3, 0))
        self.secilen_cubuk = sc
        self.secilen_ad = tk.Label(self.secilen_kutu, text="", bg=R["yesil_z"], fg=R["yazi"], font=(YAZI, 9, "bold"), anchor="w",
                                   justify="left", wraplength=320)
        self.secilen_ad.pack(fill="x", padx=8, pady=(5, 0))
        self.secilen_alt = tk.Label(self.secilen_kutu, text="", bg=R["yesil_z"], fg=R["yok"], font=(YAZI, 8), anchor="w",
                                    justify="left", wraplength=320)
        self.secilen_alt.pack(fill="x", padx=8, pady=(0, 5))

        # 2) dönem
        dis, k = kart(sol)
        dis.pack(fill="x", pady=(10, 0))
        baslik(k, "KDV DÖNEMİ", 2).pack(anchor="w", pady=(0, 7))
        d = tk.Frame(k, bg=R["kart"])
        d.pack(fill="x")
        geri = dugme(d, "◀", lambda: self._donem_kaydir(-1), kucuk=True, zemin=R["kart"])
        geri.pack(side="left")
        ileri = dugme(d, "▶", lambda: self._donem_kaydir(1), kucuk=True, zemin=R["kart"])
        ileri.pack(side="right")
        for b in (geri.d, ileri.d):
            b.configure(font=(YAZI, 10), pady=3)
        dc = tk.Frame(d, bg=R["dugme_k"])
        dc.pack(side="left", fill="x", expand=True, padx=8)
        self.donem_yazi = tk.Label(dc, text="", bg=R["kart"], fg=R["yazi"], font=(YAZI, 13, "bold"))
        self.donem_yazi.pack(fill="both", expand=True, padx=1, pady=1)
        self.donem_ipucu = tk.Label(k, text="", bg=R["kart"], fg=R["gri"], font=(YAZI, 8), anchor="w", justify="left", wraplength=340)
        self.donem_ipucu.pack(fill="x", pady=(6, 0))
        # önceki indirme notu (firma seçilince görünür; içerik _onceki_goster)
        self.onceki_cubuk = tk.Frame(k, bg=R["dugme_k"])
        self.onceki_kutu = tk.Frame(self.onceki_cubuk, bg=R["yok_z"])
        self.onceki_kutu.pack(fill="x", padx=(3, 0))
        self.onceki_ust = tk.Frame(self.onceki_kutu, bg=R["yok_z"])
        self.onceki_ust.pack(fill="x", padx=8, pady=(5, 0))
        self.onceki_baslik = tk.Label(self.onceki_ust, text="", bg=R["yok_z"], fg=R["yazi"], font=(YAZI, 9, "bold"), anchor="w")
        self.onceki_baslik.pack(side="left")
        self.onceki_l_klasor = tk.Label(self.onceki_ust, text="Klasör", bg=R["yok_z"], fg=R["mavi"], cursor="hand2", font=(YAZI, 8, "underline"))
        self.onceki_l_klasor.bind("<Button-1>", lambda e: self._ac(self.onceki_yollar.get("klasor")))
        self.onceki_l_ozet = tk.Label(self.onceki_ust, text="Özeti aç", bg=R["yok_z"], fg=R["mavi"], cursor="hand2", font=(YAZI, 8, "underline"))
        self.onceki_l_ozet.bind("<Button-1>", lambda e: self._ac(self.onceki_yollar.get("ozet")))
        self.onceki_yazi = tk.Label(self.onceki_kutu, text="", bg=R["yok_z"], fg=R["yok"], font=(YAZI, 8), anchor="w", justify="left",
                                    wraplength=320)
        self.onceki_alt = tk.Frame(self.onceki_kutu, bg=R["yok_z"], height=5)
        self.onceki_alt.pack(fill="x")

        # (3 numaralı SEÇENEKLER kartı kaldırıldı — 27.11.2026: sol sütun taşıyordu; onay kutuları İNDİRİLECEKLER kartında)
        # alt düğmeler (27.11.2026): Başlat tam genişlikte (yazısı kesiliyordu); üstünde üç eşit ikincil düğme
        alt_dugmeler = tk.Frame(sol, bg=R["zemin"])
        alt_dugmeler.pack(side="bottom", fill="x", before=ilk_kart)          # yer daralırsa kartlar kısalır, düğmeler kaybolmaz
        # çerçeve = kenarlık rengi: Başlat'ta yeşil, Durdur'da kırmızı
        self.basla_cerceve = tk.Frame(alt_dugmeler, bg=R["yesil"])
        self.basla_cerceve.pack(side="bottom", fill="x")
        self.b_basla = tk.Button(self.basla_cerceve, text="", command=self._baslat_durdur, relief="flat", bd=0, cursor="hand2",
                                 font=(YAZI, 13, "bold"), bg=R["yesil"], fg="white", activebackground="#22994a",
                                 activeforeground="white", disabledforeground="#cfe8d6", pady=9)
        self.b_basla.pack(fill="x", padx=2, pady=2)
        ikincil = tk.Frame(alt_dugmeler, bg=R["zemin"])
        ikincil.pack(side="bottom", fill="x", pady=(0, 6))

        def ikincil_dugme(sutun, metin, komut):
            c = tk.Frame(ikincil, bg=R["lacivert"])
            c.grid(row=0, column=sutun, sticky="nsew", padx=(0 if sutun == 0 else 6, 0))
            ikincil.grid_columnconfigure(sutun, weight=1, uniform="ikincil")
            b = tk.Button(c, text=metin, command=komut, relief="flat", bd=0, cursor="hand2", font=(YAZI, 8, "bold"), bg=R["kart"],
                          fg=R["lacivert"], activebackground=R["secili_z"], activeforeground=R["lacivert"],
                          disabledforeground=R["acik_gri"], padx=2, pady=4)
            b.pack(fill="both", expand=True, padx=1, pady=1)
            return c, b
        # KDV ve kâr/zarar raporu (kullanıcı isteği 20.11.2026): Luca mizanları + kebirden ekranda rapor; PDF / Excel kaydedilebilir
        self.rapor_cerceve, self.b_rapor = ikincil_dugme(0, "Kâr / zarar raporu", self._kdvkar_raporu)
        # GİB'den E-Mükellef'e aktarma (kullanıcı isteği 25.11.2026): E-Mükellef masaüstü programı sürülür (emk_masaustu.py)
        self.aktar_cerceve, self.b_aktar = ikincil_dugme(1, "GİB'den aktar", self._gib_aktar)
        # verilen beyannameyi indir (kullanıcı isteği 20.11.2026): seçili firma ve dönem için
        self.beyan_cerceve, self.b_beyan = ikincil_dugme(2, "Beyannameyi indir", self._verilen_indir)

    # ------------------------------------------------------------ sağ sütun
    def _sag_sutun(self, sag):
        dis, k = kart(sag)
        dis.pack(fill="x")
        baslik(k, "İNDİRİLECEKLER").pack(anchor="w", pady=(0, 6))
        h = tk.Frame(k, bg=R["kart"])
        h.pack(fill="x")
        tk.Label(h, text="Hazır seçimler:", bg=R["kart"], fg=R["gri"], font=(YAZI, 8)).pack(side="left", padx=(0, 6))
        for ad, anahtarlar in HAZIR:
            dugme(h, ad, lambda a=anahtarlar: self._hazir_sec(a), kucuk=True).pack(side="left", padx=(0, 5))
        # kullanıcının kendi seçimi (kullanıcı isteği 20.11.2026): kaydedilir, sonraki açılışta kendiliğinden gelir
        h2 = tk.Frame(k, bg=R["kart"])
        h2.pack(fill="x", pady=(5, 0))
        tk.Label(h2, text="Kendi seçimim:", bg=R["kart"], fg=R["gri"], font=(YAZI, 8)).pack(side="left", padx=(0, 6))
        dugme(h2, "Bu seçimi kaydet", self._secim_kaydet, kucuk=True).pack(side="left", padx=(0, 5))
        self.b_kayitli = dugme(h2, "Kayıtlı seçimimi getir", self._secim_getir, kucuk=True)
        self.b_kayitli.pack(side="left", padx=(0, 5))
        self.b_kayit_sil = dugme(h2, "Kaydı sil", self._secim_kaydi_sil, kucuk=True)
        self.b_kayit_sil.pack(side="left", padx=(0, 8))
        self.kayit_yazi = tk.Label(h2, text="", bg=R["kart"], fg=R["acik_gri"], font=(YAZI, 8))
        self.kayit_yazi.pack(side="left")
        # seçenekler (27.11.2026'ya kadar sol sütunda ayrı karttı)
        h3 = tk.Frame(k, bg=R["kart"])
        h3.pack(fill="x", pady=(5, 0))
        tk.Label(h3, text="Seçenekler:", bg=R["kart"], fg=R["gri"], font=(YAZI, 8)).pack(side="left", padx=(0, 6))
        ks = self.kayitli_secim or {}
        self.earsiv_gib = tk.BooleanVar(value=ks.get("earsiv_gib", True))
        self.pdf = tk.BooleanVar(value=ks.get("pdf", False))       # varsayılan: yalnız XML (kullanıcı kararı 18.11.2026)
        for metin, v in (("Önce GİB'den yeniden sorgula (önerilir)", self.earsiv_gib),      # kısa yazı: dar pencerede kırpılmasın
                         ("Fatura PDF'lerini de indir", self.pdf)):
            tk.Checkbutton(h3, text=metin, variable=v, bg=R["kart"], activebackground=R["kart"], font=(YAZI, 9), anchor="w",
                           bd=0, highlightthickness=0).pack(side="left", padx=(0, 14))
        il = tk.Frame(k, bg=R["kart"])
        il.pack(fill="x", pady=(8, 2))
        self.il_sure = tk.Label(il, text="", bg=R["kart"], fg=R["yok"], font=(YAZI, 9))
        self.il_sure.pack(side="right")
        self.il_hata = tk.Label(il, text="", bg=R["kart"], fg=R["kirmizi"], font=(YAZI, 9, "bold"))
        self.il_hata.pack(side="right", padx=(0, 10))
        self.il_yazi = tk.Label(il, text="", bg=R["kart"], fg=R["yazi"], font=(YAZI, 9, "bold"))
        self.il_yazi.pack(side="right", padx=(10, 10))
        self.cubuk = tk.Canvas(il, height=12, bg="#e3e7ed", highlightthickness=1, highlightbackground=R["dugme_k"])
        self.cubuk.pack(side="left", fill="x", expand=True)
        self.cubuk.bind("<Configure>", lambda e: self._ilerleme())

        # Kayıtlı seçim varsa açılışta o gelir; kayıttan sonra programa eklenen sorgular varsayılan değerleriyle gelir.
        self.secim = {k_: tk.BooleanVar(value=v) for k_, v in secim_baslangici(self.kayitli_secim).items()}
        self.grup_var, self.kapsam_yazi, self.durum_yazilari, self.kutular = [], {}, {}, {}
        g = tk.Frame(k, bg=R["kart"])
        g.pack(fill="x", pady=(6, 0))
        adet = 3 if self.uc_sutun else 2
        sutunlar = [tk.Frame(g, bg=R["kart"]) for _ in range(adet)]
        for n, s in enumerate(sutunlar):
            s.pack(side="left", fill="both", expand=True, padx=(0 if n == 0 else 9, 0 if n == adet - 1 else 9), anchor="n")
        for no, (ad, anahtarlar) in enumerate(GRUPLAR):
            if self.uc_sutun:
                s = sutunlar[next((n for n, grup in enumerate(UC_SUTUN) if no in grup), adet - 1)]
            else:
                s = sutunlar[0 if no in SOL_GRUPLAR else 1]
            gv = tk.BooleanVar(value=True)
            self.grup_var.append(gv)
            bas = tk.Frame(s, bg=R["kart"])
            bas.pack(fill="x", pady=(5, 0))
            tk.Checkbutton(bas, text=ad.upper(), variable=gv, command=lambda n=no: self._grup_sec(n), bg=R["kart"], fg=R["lacivert"],
                           activebackground=R["kart"], activeforeground=R["lacivert"], font=(YAZI, 8, "bold"), bd=0,
                           highlightthickness=0, anchor="w").pack(side="left")
            tk.Frame(s, bg=R["cizgi"], height=1).pack(fill="x", pady=(1, 2))
            for a in anahtarlar:
                r = tk.Frame(s, bg=R["kart"])
                r.pack(fill="x")
                kutu = tk.Checkbutton(r, text=KISA_AD.get(a, a), variable=self.secim[a], bg=R["kart"], activebackground=R["kart"],
                                      font=(YAZI, 9), bd=0, highlightthickness=0, anchor="w", pady=0)
                kutu.pack(side="left")
                self.kutular[a] = kutu
                dy = tk.Label(r, text="", bg=R["kart"], font=(YAZI, 8), padx=6, cursor="hand2")
                dy.pack(side="right")                   # sonuç kutusu kapsam yazısından ÖNCE yerleşir: yer daralırsa kapsam kısalır
                dy.bind("<Button-1>", lambda e, a_=a: self._sonuc_ayrinti(a_))
                self.durum_yazilari[a] = dy
                kp = tk.Label(r, text="", bg=R["kart"], fg=R["acik_gri"], font=(YAZI, 8))
                kp.pack(side="left", padx=(2, 0))
                self.kapsam_yazi[a] = kp
        for v in self.secim.values():
            v.trace_add("write", lambda *_: self._secim_degisti())

        # alt panel: günlük / sonuç
        dis, k = kart(sag, ic_pay=(12, 8))
        dis.pack(fill="both", expand=True, pady=(10, 0))
        ab = tk.Frame(k, bg=R["kart"])
        ab.pack(fill="x", pady=(0, 4))
        self.alt_baslik = tk.Label(ab, text="GÜNLÜK", bg=R["kart"], fg=R["lacivert"], font=(YAZI, 9, "bold"))
        self.alt_baslik.pack(side="left")
        self.alt_gecis = tk.Label(ab, text="", bg=R["kart"], fg=R["mavi"], cursor="hand2", font=(YAZI, 9))
        self.alt_gecis.pack(side="right")
        self.alt_gecis.bind("<Button-1>", lambda e: self._alt_goster("gunluk" if self.alt_gorunen == "sonuc" else "sonuc"))
        self.alt_icerik = tk.Frame(k, bg=R["kart"])
        self.alt_icerik.pack(fill="both", expand=True)
        self.gunluk = scrolledtext.ScrolledText(self.alt_icerik, height=4, font=("Consolas", 9), state="disabled", wrap="word",
                                                relief="flat", bd=0, bg="#fbfcfd", fg=R["yazi"])
        self.gunluk.tag_config("hata", foreground=R["kirmizi"])
        self.gunluk.tag_config("uyari", foreground=R["sari"])
        self.gunluk.tag_config("baslik", font=("Consolas", 9, "bold"))
        self.gunluk.tag_config("zaman", foreground=R["acik_gri"])
        self.sonuc = tk.Frame(self.alt_icerik, bg=R["kart"])
        self.alt_gorunen = None
        self._alt_goster("gunluk")
        self._secim_degisti()
        self._kayit_goster()

    # ------------------------------------------------------------ seçimler ve ilerleme
    def _grup_sec(self, no):
        deger = self.grup_var[no].get()
        for a in GRUPLAR[no][1]:
            self.secim[a].set(deger)

    def _hazir_sec(self, anahtarlar):
        for a, v in self.secim.items():
            v.set(a in anahtarlar)

    def _kayit_goster(self):
        """'Kendi seçimim' satırındaki bilgi yazısı ve düğmelerin durumu."""
        ks = self.kayitli_secim
        if ks:
            self.kayit_yazi.configure(text=f"Kayıtlı: {len(ks['secili'])} sorgu" + (f" ({ks['tarih']})" if ks.get("tarih") else "")
                                      + " — program bu seçimle açılır")
        else:
            self.kayit_yazi.configure(text="Kayıt yok — program varsayılan seçimle açılır")
        for b in (self.b_kayitli, self.b_kayit_sil):
            b.d.configure(state="normal" if ks else "disabled")

    def _secim_kaydet(self):
        if self.komut_onceki is not None:           # komut (komut.py) işaretleri geçici olarak değiştirmiştir
            messagebox.showinfo("Seçimi kaydet", "Dışarıdan verilen bir komut çalışıyor; işaretler geçici. Bitince yeniden deneyin.",
                                parent=self.kok)
            return
        secili = [a for a, _ in SORGULAR if self.secim[a].get()]
        if not secili:
            messagebox.showinfo("Seçimi kaydet", "Hiç sorgu seçili değil; önce indirilecekleri işaretleyin.", parent=self.kok)
            return
        kayit = {"secili": secili, "bilinen": [a for a, _ in SORGULAR], "earsiv_gib": bool(self.earsiv_gib.get()),
                 "pdf": bool(self.pdf.get()), "tarih": datetime.now().strftime("%d.%m.%Y"), "surum": SECIM_SURUMU}
        try:
            self.ayarlar = ayar.ayar_yaz(**{SECIM_ANAHTARI: kayit})
        except OSError as e:
            messagebox.showerror("Seçimi kaydet", f"Seçim kaydedilemedi: {e}", parent=self.kok)
            return
        self.kayitli_secim = secim_kaydi_oku(self.ayarlar)
        self._kayit_goster()
        self._yaz(f"İndirilecekler seçimi kaydedildi ({len(secili)} sorgu); program bundan sonra bu seçimle açılır.")

    def _secim_getir(self):
        ks = self.kayitli_secim
        if not ks:
            return
        for a, v in secim_baslangici(ks).items():
            self.secim[a].set(v)
        self.earsiv_gib.set(ks.get("earsiv_gib", True))
        self.pdf.set(ks.get("pdf", False))

    def _secim_kaydi_sil(self):
        if not self.kayitli_secim or not messagebox.askyesno(
                "Kaydı sil", "Kayıtlı seçim silinsin mi?\n\nProgram bundan sonra varsayılan seçimle açılır (şu anki işaretler değişmez).",
                default="no", parent=self.kok):
            return
        try:
            self.ayarlar = ayar.ayar_yaz(**{SECIM_ANAHTARI: None})
        except OSError as e:
            messagebox.showerror("Kaydı sil", f"Kayıt silinemedi: {e}", parent=self.kok)
            return
        self.kayitli_secim = None
        self._kayit_goster()
        self._yaz("Kayıtlı indirilecekler seçimi silindi.")

    def _secim_degisti(self):
        for no, (_, anahtarlar) in enumerate(GRUPLAR):
            hepsi = all(self.secim[a].get() for a in anahtarlar)
            if self.grup_var[no].get() != hepsi:
                self.grup_var[no].set(hepsi)
        self._dugme_guncelle()

    def _dugme_guncelle(self):
        if not hasattr(self, "b_basla") or not hasattr(self, "secim"):
            return
        self.b_beyan.configure(state="disabled" if (self.calisiyor or self.kosu or self.beyan_kosu) else "normal")
        if hasattr(self, "b_aktar"):
            self.b_aktar.configure(state="disabled" if (self.calisiyor or self.kosu or self.beyan_kosu) else "normal")
        if hasattr(self, "b_rapor"):
            self.b_rapor.configure(state="disabled" if (self.calisiyor or self.kosu or self.beyan_kosu) else "normal")
        for b_ in (getattr(self, "b_toplu", None), getattr(self, "b_toplu_beyan", None), getattr(self, "b_giris_cikis", None),
                   getattr(self, "b_gunluk", None)):
            if b_ is not None:
                try:
                    b_.configure(state="disabled" if (self.calisiyor or self.kosu or self.beyan_kosu or self.toplu) else "normal")
                except tk.TclError:
                    pass
        if self.kosu or self.beyan_kosu:
            self.basla_cerceve.configure(bg=R["kirmizi"])
            self.b_basla.configure(text="■  Durdur", bg=R["kart"], fg=R["kirmizi"], activebackground=R["kirmizi_z"],
                                   activeforeground=R["kirmizi"], state="normal")
        else:
            n = sum(v.get() for v in self.secim.values())
            self.basla_cerceve.configure(bg=R["yesil"])
            self.b_basla.configure(text=f"▶  Başlat   ({n} sorgu)", bg=R["yesil"], fg="white", activebackground="#22994a",
                                   activeforeground="white", state="disabled" if self.calisiyor else "normal")
        if hasattr(self, "pano_g"):
            self.pano_g.dugmeler()

    def _durum_yaz(self, a):
        dy = self.durum_yazilari[a]
        durum = self.sorgu_durumu.get(a) if self._canli() else None
        bilgi = self.sorgu_bilgi.get(a, {})
        if durum not in DURUM_STIL:
            o = self._onceki_sonuc(a)
            if o is None:
                dy.configure(text="", bg=R["kart"])
                return
            renk, sembol = ONCEKI_STIL.get(o["durum"], (R["acik_gri"], "–"))     # önceki indirme: tarihli, zeminsiz, eğik
            ek = ""
            if o["durum"] == "veri" and o.get("acil"):
                renk, ek = R["kirmizi"], " · ACİL"
            if o.get("son_deneme"):                 # son denemesi başarısız, eski veri
                renk, sembol = R["sari"], "⚠"
            dy.configure(text=f"{sembol} {o['kisa']}{ek} · {o['gun']}", fg=renk, bg=R["kart"], font=(YAZI, 8, "italic"))
            return
        stil = "acil" if (durum == "veri" and bilgi.get("acil")) else durum
        renk, zemin, sembol = DURUM_STIL[stil]
        yazi = bilgi.get("kisa") or {"bekliyor": "bekliyor", "calisiyor": "sorgulanıyor…"}.get(durum, durum)
        if stil == "acil":
            yazi += " · ACİL"
        dy.configure(text=f"{sembol} {yazi}", fg=renk, bg=zemin, font=(YAZI, 8, "bold" if stil in ("hata", "calisiyor", "acil") else "normal"))

    def _durumlari_ciz(self):
        for a in self.durum_yazilari:
            self._durum_yaz(a)
        self._ilerleme()

    def _canli(self):
        """Sorgu kutularında son Başlat'ın canlı sonuçları mı gösterilir: çalışırken her zaman; sonra yalnız aynı firma/dönem seçiliyse."""
        return bool(self.kosu) or (self.kosu_hedef is not None and self.kosu_hedef == (self.secili_id, self.ay_no, self.yil_no))

    def _onceki_hedefi(self):
        t = self._secili()
        if not t or not t.get("klasor") or not self._kok_var():
            return None
        return (t["id"], t["klasor"], self.ay_no, self.yil_no, str(cikti.FIRMALAR))     # kök de hedefin parçası: değişince eski okuma geçersiz

    def _onceki_sonuc(self, a):
        v = self.onceki
        if not v or v.get("hedef") != self._onceki_hedefi() or not isinstance(v.get("sonuclar"), dict):
            return None
        if self.kosu and self.kosu_hedef != (self.secili_id, self.ay_no, self.yil_no):
            return None                             # başka firma/dönem için çalışma sürüyor: kutular onun canlı sonuçlarındadır
        return v["sonuclar"].get(a)

    def _onceki_yenile(self, gecikme=150):
        """Seçilen firma/dönemin önceki indirmelerini arka planda okutur (dosya okuma arayüzü dondurmasın)."""
        if not hasattr(self, "onceki_cubuk") or not hasattr(self, "cubuk"):
            return                                  # arayüz kurulurken
        hedef = self._onceki_hedefi()
        if self.onceki is not None and self.onceki.get("hedef") != hedef:
            self.onceki = None                      # başka firma/dönem: eski not ve önceki sonuçlar hemen kalkar
        self._onceki_goster()
        self._durumlari_ciz()
        if self.onceki_zamanlayici is not None:
            try:
                self.kok.after_cancel(self.onceki_zamanlayici)
            except tk.TclError:
                pass
            self.onceki_zamanlayici = None
        if hedef is None:
            return
        self.onceki_sira += 1
        sira = self.onceki_sira
        self.onceki_zamanlayici = self.kok.after(gecikme, lambda: self._onceki_baslat(sira, hedef))

    def _onceki_baslat(self, sira, hedef):
        self.onceki_zamanlayici = None
        if sira != self.onceki_sira:
            return
        kuyruk = self.olaylar
        tum_ = list(self.tum)                       # iş parçacığı için anlık kopya

        def calis():
            with _ONCEKI_KILIT:                     # aynı anda tek okuma; sırası gelene kadar eskimiş istek hiç okumaz
                if sira != self.onceki_sira:
                    return
                try:
                    t_ = next((x for x in tum_ if x["id"] == hedef[0]), None)
                    veri = onceki_durumu(hedef[1], hedef[2], hedef[3], kimlik=firma_kimligi(t_, tum_) if t_ else {"emukellef_id": hedef[0]})
                except Exception as e:              # okuma hatası notta görünür; program çalışmayı sürdürür
                    veri = {"okuma_hatasi": f"{type(e).__name__}: {str(e)[:150]}"}
                kuyruk.put(("onceki", {**veri, "sira": sira, "hedef": hedef}))
        threading.Thread(target=calis, name="onceki-indirme", daemon=True).start()

    def _onceki_goster(self):
        """Dönem kartındaki 'önceki indirme' notu."""
        hedef = self._onceki_hedefi()
        if hedef is None:
            self.onceki_cubuk.pack_forget()
            return
        v = self.onceki if (self.onceki and self.onceki.get("hedef") == hedef) else None
        yollar, metin = {}, ""
        s = (v.get("sonuclar") or {}) if v else {}
        basarili = sum(1 for o in s.values() if o["durum"] in ("veri", "kayit_yok"))
        hata = sum(1 for o in s.values() if o["durum"] == "hata")
        if v is None:
            renk, zemin, bas = R["dugme_k"], R["yok_z"], "Önceki indirmelere bakılıyor…"
        elif v.get("okuma_hatasi"):
            renk, zemin, bas, metin = R["sari"], R["sari_z"], "Önceki indirmeler okunamadı", v["okuma_hatasi"]
        elif basarili or hata:                      # en az bir sorgu gerçekten çalışmış (veri / kayıt yok / hata)
            toplam = len(SORGULAR)
            eski = sum(1 for o in s.values() if o.get("son_deneme"))
            acil = sum(1 for o in s.values() if o.get("acil"))
            parca = [f"{basarili}/{toplam} sorgunun sonucu var"]
            if hata:
                parca.append(f"{hata} hata")
            if toplam - basarili - hata:
                parca.append(f"{toplam - basarili - hata} sorgu hiç alınmadı")
            if v.get("fatura"):
                parca.append(f"{v['fatura']} fatura")
            metin = f"En son kayıtlı sorgu {v.get('son') or '—'} · {v.get('kayit', 0)} sonuç kaydı\n" + " · ".join(parca)
            if eski:
                metin += f"\n{eski} sorgunun son denemesi başarısız (eski veri gösteriliyor)"
            if acil:
                metin += f"\nACİL uyarı: {acil} sorguda"
            if not v.get("beyanname"):
                metin += "\nVerilen beyanname henüz indirilmedi."
            renk, zemin = (R["sari"], R["sari_z"]) if (hata or eski or acil) else (R["mavi"], R["mavi_z"])
            bas = "Bu dönem daha önce indirildi"
            yollar = {"ozet": v.get("ozet") or "", "klasor": v.get("donem_klasoru") or ""}
        elif s:                                     # sonuç kaydı var ama hiçbir sorgu çalışmamış (hepsi 'çalıştırılmadı')
            renk, zemin, bas = R["sari"], R["sari_z"], "Önceki çalıştırmalarda veri alınamadı"
            metin = f"{len(s)} sorgu çalıştırılamadı (giriş yoktu ya da durduruldu)."
            if v.get("dosya"):
                metin += f" Dönem klasöründe {v['dosya']} dosya var."
            yollar = {"klasor": v.get("donem_klasoru") or ""}
        elif v.get("dosya"):
            renk, zemin, bas = R["sari"], R["sari_z"], "Dönem klasöründe dosya var"
            metin = f"{v['dosya']} dosya var ama programla indirme kaydı yok (elle konmuş olabilir)."
            yollar = {"klasor": v.get("donem_klasoru") or ""}
        else:
            renk, zemin, bas = R["dugme_k"], R["yok_z"], "Bu dönem için daha önce indirme yok"
        if v and v.get("beyanname"):                # dönemin beyanname PDF'i klasörde (düğmeyle ya da sonraki dönemin sorgusuyla inmiş)
            metin += ("\n" if metin else "") + "Verilen beyanname indirilmiş: " + ", ".join(v["beyanname"])
        self.onceki_yollar = yollar
        self.onceki_cubuk.configure(bg=renk)
        for w in (self.onceki_kutu, self.onceki_ust, self.onceki_baslik, self.onceki_l_klasor, self.onceki_l_ozet, self.onceki_yazi, self.onceki_alt):
            w.configure(bg=zemin)
        self.onceki_baslik.configure(text=bas)
        self.onceki_yazi.configure(text=metin)
        for ad, l in (("klasor", self.onceki_l_klasor), ("ozet", self.onceki_l_ozet)):
            if yollar.get(ad):
                if not l.winfo_manager():
                    l.pack(side="right", padx=(8, 0))
            else:
                l.pack_forget()
        if metin and not self.onceki_yazi.winfo_manager():
            self.onceki_yazi.pack(fill="x", padx=8, pady=(1, 0), before=self.onceki_alt)
        elif not metin:
            self.onceki_yazi.pack_forget()
        if not self.onceki_cubuk.winfo_manager():
            self.onceki_cubuk.pack(fill="x", pady=(8, 0))

    def _durumlari_sifirla(self):
        self.sorgu_durumu.clear()
        self.sorgu_bilgi.clear()
        for a in self.durum_yazilari:
            self._durum_yaz(a)
        self._ilerleme()

    def _ilerleme(self):
        d = list(self.sorgu_durumu.values()) if self._canli() else []
        toplam = len(d)
        c = self.cubuk
        c.delete("all")
        if not toplam:
            self.il_yazi.configure(text="")
            self.il_hata.configure(text="")
            return
        en, boy = max(1, c.winfo_width()), c.winfo_height()
        x = 0
        for renk, adet in ((R["yesil"], sum(v in ("veri", "kayit_yok") for v in d)), (R["kirmizi"], d.count("hata")),
                           ("#9aa3af", d.count("calistirilmadi")), (R["mavi"], d.count("calisiyor"))):
            if adet:
                g = en * adet / toplam
                c.create_rectangle(x, 0, x + g, boy, fill=renk, outline="")
                x += g
        biten = sum(v in BITEN for v in d)
        self.il_yazi.configure(text=f"{biten} / {toplam} tamamlandı")
        self.il_hata.configure(text=f"{d.count('hata')} hata" if d.count("hata") else "")

    def _sonuc_ayrinti(self, a):
        canli = self._canli() and a in self.sorgu_durumu
        bilgi = self.sorgu_bilgi.get(a) if canli else None
        if bilgi and bilgi.get("mesaj"):
            messagebox.showinfo(KISA_AD.get(a, a), (f"Kapsam: {bilgi['kapsam']}\n\n" if bilgi.get("kapsam") else "") + bilgi["mesaj"], parent=self.kok)
            return
        o = None if canli else self._onceki_sonuc(a)
        if o:
            son = o.get("son_deneme") if isinstance(o.get("son_deneme"), dict) else None
            metin = (f"Önceki indirme: {o['zaman'] or '—'} (bu dönemin kayıtlı sonuçlarından)\n"
                     + (f"Kapsam: {o['kapsam']}\n" if o.get("kapsam") else "") + "\n" + (o["mesaj"] or "—"))
            if son:
                metin += (f"\n\nSON DENEME BAŞARISIZ ({son.get('zaman', '')}): {son.get('mesaj', '')}\n"
                          "Yukarıdaki veri bundan önceki başarılı sorgudandır; güncel değilse sorguyu yeniden çalıştırın.")
            messagebox.showinfo(KISA_AD.get(a, a) + " — önceki indirme", metin, parent=self.kok)

    def _saniye(self):
        try:
            self._saniye_isle()
            self.luca_havuz.tik()
            self._komut_bak()
            self._gunluk_cekim_bak()
            self._bekci_bak()
            self._durum_dosyasi_yaz()
        except Exception as e:                      # zamanlayıcı hiçbir hatada durmasın
            try:
                self._yaz(f"UYARI: zamanlayıcı hatası: {type(e).__name__}: {str(e)[:150]}")
            except Exception:
                pass
        finally:
            self.kok.after(1000, self._saniye)

    def _ana_luca_yazmasi(self):
        """Ana Luca oturumunda (--oturum ana) Luca'ya yazma işi sürüyor mu (havuzdakiler: luca_havuz.yazma_suruyor)."""
        k = self.komut or {}
        return k.get("tur") == "luca" and k.get("durum") == "calisiyor" and bool(k.get("yazma"))

    def _bekci_bak(self):
        """Takılma bekçisi (11.12.2026; bir firmada Playwright çağrısı 21 dk günlüksüz takıldı, başka iş parçacığından kesilemiyor).
        Dakikada bir: sorgu koşusu sürüyor, Luca işi / Luca'ya yazma / GİB aktarma / giriş penceresi / soru penceresi YOKKEN günlüğe
        'bekci_dk' (ayar; varsayılan 25, 0 = kapalı) dakikadır yazılmadıysa komutu 'takıldı' diye kapatır ve programı yardımcı süreçle
        (komut.py bekci-yeniden) zorla kapatıp yeniden açtırır. Takılan komut otomatik yeniden çalıştırılmaz."""
        simdi = time.time()
        if self.bekci_tetiklendi or simdi - self.bekci_son_bakis < 60:
            return
        self.bekci_son_bakis = simdi
        try:
            dk = float(self.ayarlar.get("bekci_dk", 25))
        except (TypeError, ValueError):
            dk = 25.0
        if dk <= 0 or not (self.kosu or self.calisiyor):
            return
        if (self.luca_komutlar or self.luca_ana_bekleyen or self.luca_havuz.mesgul_mu() or self.luca_havuz.yazma_suruyor()
                or self._ana_luca_yazmasi()
                or self.aktar_ayar or self.aktar_bekleyen or self.giris_p is not None or self.luca_p is not None or self.luca_elle
                or self.kok.grab_current() is not None):
            return
        sessiz = simdi - self.son_gunluk
        if sessiz < dk * 60:
            return
        self.bekci_tetiklendi = True
        self._yaz(f"HATA: TAKILMA — {int(sessiz // 60)} dakikadır günlüğe yazılmadı; program kapatılıp yeniden açılıyor "
                  "(takılan komut yeniden çalıştırılmaz, yeniden isteyin).")
        if self.komut and self.komut.get("durum") == "calisiyor":
            self._komut_bitir("hata", neden="takıldı, program yeniden başlatıldı — yeniden isteyin")
        self._durum_dosyasi_yaz(zorla=True)
        if sistem.servis_altinda_mi():            # Linux sunucu: systemd servisi yeniden başlatır (cgroup'taki yardımcı da ölür)
            kod, metin = sistem.servisi_yeniden_baslat()
            if kod != 0:
                self._yaz(f"HATA: servis yeniden başlatılamadı: {metin}. 'komut.py yeniden' ile açın.")
            return
        if not sistem.WINDOWS:
            try:
                komut = Path(__file__).with_name("komut.py")
                sistem.ayrik_baslat([sys.executable, "-X", "utf8", str(komut), "bekci-yeniden", "--pid", str(os.getpid())],
                                    cwd=str(komut.parent))
            except OSError as e:
                self._yaz(f"HATA: bekçi yardımcısı başlatılamadı: {e}. Programı elle kapatıp açın.")
            return
        try:
            import subprocess
            komut = Path(__file__).with_name("komut.py")
            py = Path(sys.executable).with_name("pythonw.exe")         # konsolsuz (12.12.2026: geride komut penceresi kalmasın)
            py = str(py) if py.is_file() else sys.executable
            # ara 'cmd /c start' ile: yardımcı programın alt süreci olmasın (taskkill /T onu da öldürmesin)
            subprocess.Popen(["cmd", "/c", "start", "", py, "-X", "utf8", str(komut), "bekci-yeniden",
                              "--pid", str(os.getpid())], cwd=str(komut.parent), creationflags=0x00000008 | 0x00000200)
        except OSError as e:
            self._yaz(f"HATA: bekçi yardımcısı başlatılamadı: {e}. Programı elle kapatıp açın.")

    def _saniye_isle(self):
        if hasattr(self, "pano_g"):
            self.pano_g.tik()
        if self.kosu and self.kosu_baslangic:
            s = int(time.time() - self.kosu_baslangic)
            self.il_sure.configure(text=f"geçen süre {s // 60:02d}:{s % 60:02d}")
        self._luca_oto_bak()
        # arka plan giriş denetimi: 5 dk'da bir (durum göstergesi; oturum da açık kalır). Görünür tarayıcıda elle giriş beklenirken 5 sn.
        # Güvenlik: programda OTURUM_SAAT saattir işlem yapılmadıysa denetim durur; oturum E-Mükellef'in kendi süresiyle kapanır.
        aralik = 5 if (self.gorunur and (self.emk is False or (self.luca_elle and self.luca is not True))) else 300
        etkin = time.time() - self.son_etkinlik < OTURUM_SAAT * 3600
        if (etkin and not self.calisiyor and not self.toplu and self.giris_p is None and self.luca_p is None and not self.kok_soruluyor
                and time.time() - self.son_kontrol >= aralik):
            self.son_kontrol = time.time()
            self.isci.gonder("giris_kontrol", sessiz=True)

    # ------------------------------------------------------------ komut kanalı (komut.py)
    # Claude KDV kontrolünde eksik veri görürse komut.py ile istek bırakır; program isteği KENDİ penceresinde, kullanıcı Başlat'a
    # basmış gibi çalıştırır (aynı oturumlar, aynı kayıt kuralları). Giriş gerekiyorsa istek reddedilir; girişi kullanıcı yapar.
    def _durum_dosyasi_yaz(self, zorla=False):
        if not zorla and time.time() - self.durum_dosya_zamani < 3:
            return
        self.durum_dosya_zamani = time.time()
        pencere = "E-Mükellef girişi" if self.giris_p is not None else ("Luca girişi" if (self.luca_p is not None or self.luca_elle) else None)
        try:
            json_yaz(KOMUT_DURUM, {"zaman": time.time(), "saat": datetime.now().strftime("%d.%m.%Y %H:%M:%S"), "pid": os.getpid(),
                                   "emukellef": self.emk, "luca": self.luca, "luca2": self.luca2, "mihsap": getattr(self, "mihsap", None), "gorunur": self.gorunur,
                                   "calisiyor": self.calisiyor,
                                   "pencere": pencere, "komut": self.komut, "gecmis": {**self.komut_gecmis, **self.luca_gecmis},
                                   "luca_havuz": self.luca_havuz.ozet(), "luca_komutlar": self.luca_komutlar})
        except OSError:
            self.durum_dosya_zamani = 0             # okuyan o an dosyayı tutuyor olabilir: 3 sn beklemeden bir sonraki turda yazılır

    def _komut_bak(self):
        if (self.calisiyor or self.kosu or self.beyan_kosu or self.toplu or self.giris_p is not None or self.luca_p is not None
                or self.luca_elle):
            return
        if self.kok.grab_current() is not None:     # açık bir soru penceresi var
            return
        kuyruk = getattr(self.isci, "gorevler", None)
        if (kuyruk is not None and not kuyruk.empty()) or not self.olaylar.empty():
            return                                  # işçide bekleyen görev / işlenmemiş olay varken başlama
        self.luca_ana_sira = not getattr(self, "luca_ana_sira", False)
        kilitli = {i.get("sirket_id") for _, i in self.luca_havuz.calisan.values()}
        uygun = [x for x in self.luca_ana_bekleyen if self._luca_ham_sirket(x) not in kilitli]
        if uygun and (self.luca_ana_sira or not KOMUT_ISTEK.is_file()):     # istek.json ile dönüşümlü (biri ötekini bekletmesin)
            istek = uygun[0]                        # paralel oturum kullanılamadığı için ana oturuma devredilen Luca isteği
            self.luca_ana_bekleyen.remove(istek)
            kid = str(istek.get("id") or "")
            self.luca_komutlar.pop(kid, None)
            self.luca_ham.pop(kid, None)
            self._komut_calistir(istek)
            return
        try:
            if not KOMUT_ISTEK.is_file():
                return
            ham = KOMUT_ISTEK.read_text(encoding="utf-8")
            KOMUT_ISTEK.unlink()
        except OSError:
            return
        try:
            istek = json.loads(ham)
        except ValueError:
            istek = None
        self._komut_calistir(istek)

    def _komut_calistir(self, istek):
        kid = re.sub(r"[^0-9A-Za-z_-]", "", str(istek.get("id") or ""))[:40] if isinstance(istek, dict) else ""
        simdi = datetime.now().strftime("%d.%m.%Y %H:%M:%S")

        def reddet(neden):
            self.komut = {"id": kid, "durum": "reddedildi", "neden": neden, "bitis_saati": simdi}
            self._komut_gecmise_yaz()
            self._yaz(f"Komut reddedildi: {neden}")
            self._durum_dosyasi_yaz(zorla=True)
        if not isinstance(istek, dict) or not kid:
            return reddet("istek dosyası okunamadı")
        if not self._kok_var():                     # komut kullanıcıya soru soramaz
            return reddet("kayıt klasörü seçilmemiş ya da erişilemiyor; kullanıcı programda 'Kayıt klasörü'nü düzeltmeli")
        if istek.get("tur") not in (None, "calistir"):          # toplu sorgu / toplu beyanname indirme / GİB'den aktar
            return self._komut_toplu(istek, kid, simdi, reddet)
        f = istek.get("firma")
        adaylar = [x for x in self.tum if (isinstance(f, int) and not isinstance(f, bool) and x["id"] == f)
                   or (isinstance(f, str) and f.strip() and (str(x["id"]) == f.strip() or norm(f) in (norm(x.get("ad") or "-"), norm(x.get("klasor") or "-"))))]
        if len(adaylar) != 1:
            return reddet(f"firma bulunamadı ya da birden fazla eşleşti: {str(f)[:60]}")
        firma = adaylar[0]
        if vkn_engeli(firma):
            return reddet(vkn_engeli(firma))
        if not firma.get("klasor"):
            firma = self._klasor_otomatik(firma)
            if firma is None:
                return reddet(getattr(self, "klasor_red_nedeni", "") or
                              "firma klasörü tanımlı değil ve Firmalar altında unvana uyan klasör bulunamadı (kullanıcı programda "
                              "firmayı seçip bir kez Başlat'a basarak tanımlar)")
        ay, yil = istek.get("ay"), istek.get("yil")
        if not (isinstance(ay, int) and isinstance(yil, int) and 1 <= ay <= 12 and 2020 <= yil <= 2100):
            return reddet("dönem geçersiz")
        gecerli = [k for k, _ in SORGULAR]
        sorgular = istek.get("sorgular")
        if not isinstance(sorgular, list) or not sorgular or any(k not in gecerli for k in sorgular):
            return reddet("sorgu listesi boş ya da bilinmeyen sorgu içeriyor (komut.py sorgular)")
        sorgular = [k for k in gecerli if k in sorgular]
        luca_var = any(k in LUCA_SORGULARI for k in sorgular)
        if any(k in EMK_SORGULARI for k in sorgular) and self.emk is not True:
            return reddet("E-Mükellef girişi yok; girişi kullanıcı programda yapmalı")
        if luca_var and firma.get("luca") and luca_hesabi(firma) == "ikinci" and self.luca2 is not True:
            return reddet("bu firma Luca ikinci hesabında ve o hesaba giriş yok; kullanıcı programda ikinci hesaba girmeli "
                          "(Ayarlar > Luca ikinci hesap girişi) ya da isteği Luca sorguları olmadan verin")
        if luca_var and luca_hesabi(firma) != "ikinci" and self.luca is not True:
            return reddet("Luca girişi yok; kullanıcı programda 'Luca girişi' ile tarayıcıdan giriş yapmalı (ya da isteği Luca sorguları olmadan verin)")
        if luca_var and not firma.get("luca"):
            return reddet("bu firma için Luca firması tanımlı değil (kullanıcı programda Luca sorgusuyla bir kez Başlat'a basarak tanımlar)")
        # arayüz, kullanıcı Başlat'a basmış gibi ayarlanır; işaretler koşu bitince eski hâline döner
        self.komut_onceki = {"secim": {k: v.get() for k, v in self.secim.items()}, "gib": self.earsiv_gib.get(), "pdf": self.pdf.get(),
                             "firma": self.secili_id, "donem": (self.ay_no, self.yil_no), "ara": self.ara.get()}
        self.ara.delete(0, "end")
        self._suz()
        self._firma_sec(firma["id"])
        self.ay_no, self.yil_no = ay, yil
        self._donem_guncelle()
        self._hazir_sec(sorgular)
        self.earsiv_gib.set(bool(istek.get("earsiv_gib", True)))
        self.pdf.set(bool(istek.get("pdf", False)))
        self.ae_getir = istek.get("ae_getir", True) is not False      # Luca AE öncesi GİB'den Getir (komut.py --ae-getir-yok)
        self.komut_ayar = {"secim": {k: v.get() for k, v in self.secim.items()}, "gib": self.earsiv_gib.get(), "pdf": self.pdf.get(),
                           "firma": firma["id"], "donem": (ay, yil)}
        self.komut = {"id": kid, "durum": "calisiyor", "firma": firma.get("ad"), "donem": f"{cikti.AYLAR[ay - 1]} {yil}",
                      "istenen": sorgular, "baslangic": simdi}
        self.son_hata = ""
        self._yaz(f"Komut alındı (komut.py): {firma.get('ad')} — {cikti.AYLAR[ay - 1]} {yil} — {len(sorgular)} sorgu: {', '.join(sorgular)}")
        self.komut_sira = None
        self._baslat()
        if not self.kosu:
            self._komut_bitir("hata", "çalıştırma başlatılamadı (program günlüğüne bakın)")
        else:
            self.komut_sira = getattr(self.isci, "sira", None)      # az önce gönderilen 'baslat' görevinin sırası
        self._durum_dosyasi_yaz(zorla=True)

    def _komut_bitir(self, durum, neden=None, bitis=None):
        """Çalışan komutu kapatır: sonuçları durum.json'a yazar, kullanıcının önceki işaretlerini geri yükler."""
        k = self.komut or {}
        sorgular = {}
        for a in k.get("istenen") or []:
            b = self.sorgu_bilgi.get(a) or {}
            sorgular[a] = {"durum": self.sorgu_durumu.get(a) or "calistirilmadi", "kisa": b.get("kisa") or "",
                           "mesaj": str(b.get("mesaj") or "")[:600], "kapsam": b.get("kapsam") or ""}
        k.update({"durum": durum, "bitis_saati": datetime.now().strftime("%d.%m.%Y %H:%M:%S"), "sorgular": sorgular})
        if neden:
            k["neden"] = neden
        if bitis:
            k["bitis"] = {a: bitis.get(a) for a in ("durdu", "sayim", "eksik", "fatura_sayisi", "acil", "hatalar", "ozet", "dokum",
                                                    "donem_klasoru", "tebligat_klasoru")}
        self.komut = k
        self.komut_sira = None
        self.ae_getir = True
        self._komut_gecmise_yaz()
        # kullanıcının komuttan önceki seçimleri geri gelir; koşu sırasında kendisi değiştirdiyse onun değişikliği kalır
        o, c, self.komut_onceki, self.komut_ayar = self.komut_onceki, self.komut_ayar, None, None
        if o and c:
            for a, v in o["secim"].items():
                if a in self.secim and self.secim[a].get() == c["secim"].get(a):
                    self.secim[a].set(v)
            if self.earsiv_gib.get() == c["gib"]:
                self.earsiv_gib.set(o["gib"])
            if self.pdf.get() == c["pdf"]:
                self.pdf.set(o["pdf"])
            if self.secili_id == c["firma"] and (self.ay_no, self.yil_no) == c["donem"] and not self.ara.get():
                self.ay_no, self.yil_no = o["donem"]
                self.ara.insert(0, o["ara"])
                self.secili_id = o["firma"]
                self._suz()
                self._donem_guncelle()              # firma kutusunu da yeniler
        self._yaz(f"Komut tamamlandı ({k.get('id')}): {durum}" + (f" — {neden}" if neden else "")
                  + ". Firma, dönem ve işaretler komuttan önceki hâline döndürüldü.")
        self._durum_dosyasi_yaz(zorla=True)

    def _komut_gecmise_yaz(self):
        k = self.komut or {}
        if k.get("id"):
            self.komut_gecmis[k["id"]] = k
            for eski in list(self.komut_gecmis)[:-5]:   # son 5 komut tutulur
                del self.komut_gecmis[eski]

    # ------------------------------------------------------------ firma listesi
    def _listeyi_kur(self):
        """E-Mükellef önbelleği (tam liste) + firmalar.json (klasör eşlemesi) birleşimi."""
        veri, self.eslesme_hatasi = eslesme_oku()
        eslesme = {}
        for x in veri.get("firmalar", []):
            try:
                if isinstance(x, dict) and x.get("emukellef_id"):
                    eslesme[int(x["emukellef_id"])] = x
            except (TypeError, ValueError):
                continue
        onbellek = json_oku(MUKELLEF_ONBELLEK, {}).get("liste", [])
        kok_var = self._kok_var()

        def klasor(e):
            """(klasör, öneri): eşlemedeki klasör bu bilgisayarın kayıt klasöründe yoksa tanımsız sayılır, adı öneri olur
            (başka bilgisayardan gelen eşleme). Kayıt klasörüne erişilemiyorken eşleme olduğu gibi kalır."""
            k = e.get("klasor")
            if not k or not kok_var:
                return k, None
            try:
                var = (Path(cikti.FIRMALAR) / str(k)).is_dir()
            except OSError:
                var = False
            return (k, None) if var else (None, k)
        tum, gorulen = [], set()
        for m in onbellek:
            e = eslesme.get(int(m["id"]), {})
            k, oneri = klasor(e)
            tum.append({"id": int(m["id"]), "unvan": m["unvan"], "vkn": m.get("vkn", ""), "ad": e.get("ad"), "klasor": k, "klasor_oneri": oneri,
                        "luca": str(e.get("luca_sirket_id") or ""), "luca_hesap": e.get("luca_hesap") or "ana"})
            ev, mv = vkn_sade(e.get("vkn")), vkn_sade(m.get("vkn"))
            if ev and mv and ev != mv:              # aynı E-Mükellef no artık başka VKN: eşleme sessizce kullanılmaz (silinmez de)
                tum[-1]["vkn_uyusmazligi"] = f"kayıtlı eşleme VKN {e.get('vkn')}, mükellef listesinde VKN {m.get('vkn')}"
            gorulen.add(int(m["id"]))
        for mid, e in eslesme.items():
            if mid not in gorulen:
                k, oneri = klasor(e)
                tum.append({"id": mid, "unvan": e.get("unvan") or e.get("ad") or str(mid), "vkn": e.get("vkn", ""), "ad": e.get("ad"), "klasor": k,
                            "klasor_oneri": oneri, "luca": str(e.get("luca_sirket_id") or ""), "luca_hesap": e.get("luca_hesap") or "ana"})
        for t in tum:
            t["goster"] = (unvan_sade(t["unvan"]) + (f"   ({t['vkn']})" if t["vkn"] else "") + ("" if t.get("klasor") else "   — klasör tanımsız")
                           + ("   — VKN UYUŞMAZLIĞI (sorgu engelli)" if t.get("vkn_uyusmazligi") else ""))
            t["anahtar"] = norm(t["unvan"] + " " + t["vkn"] + " " + (t.get("ad") or ""))
        self.tum = sorted(tum, key=lambda t: norm(unvan_sade(t["unvan"])))
        self.onbellek_adet = len(onbellek)

    def _sonlari_ciz(self):
        for w in self.sonlar.winfo_children():
            w.destroy()
        idler = [i for i in self.ayarlar.get("son_firmalar", []) if any(t["id"] == i for t in self.tum)][:6]
        if not idler:
            tk.Label(self.sonlar, text="Son kullanılan firmalar burada görünür.", bg=R["kart"], fg=R["acik_gri"], font=(YAZI, 8)).grid(row=0, column=0, sticky="w")
            return
        tk.Label(self.sonlar, text="Son kullanılanlar:", bg=R["kart"], fg=R["gri"], font=(YAZI, 8)).grid(row=0, column=0, columnspan=3, sticky="w")
        for n, i in enumerate(idler):
            t = next(t for t in self.tum if t["id"] == i)
            secili = i == self.secili_id
            ad = (t.get("ad") or kisa_ad_oner(t["unvan"]))[:16]
            b = tk.Button(self.sonlar, text=ad, command=lambda i_=i: self._firma_sec(i_), relief="flat", bd=0, cursor="hand2", font=(YAZI, 8),
                          bg=R["lacivert"] if secili else R["dugme_z"], fg="white" if secili else R["lacivert"],
                          activebackground=R["secili_z"], padx=6, pady=1)
            b.grid(row=1 + n // 3, column=n % 3, sticky="we", padx=(0, 4), pady=(3, 0))
        for c in range(3):
            self.sonlar.grid_columnconfigure(c, weight=1, uniform="son")

    def _suz(self, event=None):
        if event is not None and event.keysym in ("Down", "Up", "Return"):
            return
        parcalar = norm(self.ara.get().strip()).split()
        self.gorunen = [t for t in self.tum if all(p in t["anahtar"] for p in parcalar)]
        self.liste.delete(0, "end")
        for n, t in enumerate(self.gorunen):
            self.liste.insert("end", t["goster"])
            if t.get("vkn_uyusmazligi"):
                self.liste.itemconfig(n, fg=R["kirmizi"])
            if t["id"] == self.secili_id:
                self.liste.selection_set(n)
        kaynak = "E-Mükellef listesi" if self.onbellek_adet else "kayıtlı firmalar — tam liste giriş yapınca gelir"
        self.liste_bilgi.configure(text=f"{len(self.gorunen)} / {len(self.tum)} firma · {kaynak}")
        self._sonlari_ciz()
        self._sik_ciz()

    def _ilkini_sec(self):
        if self.gorunen:
            self._firma_sec(self.gorunen[0]["id"])

    def _listeden_sec(self, event=None):
        s = self.liste.curselection()
        if s:
            self._firma_sec(self.gorunen[s[0]]["id"], listeyi_elleme=True)

    def _firma_sec(self, mid, listeyi_elleme=False):
        self.secili_id = mid
        if not listeyi_elleme:
            self.liste.selection_clear(0, "end")
            for n, t in enumerate(self.gorunen):
                if t["id"] == mid:
                    self.liste.selection_set(n)
                    self.liste.see(n)
        self._sonlari_ciz()
        self._firma_goster()
        if hasattr(self, "pano_g"):
            self.pano_g.secim_degisti()

    def _secili(self):
        return next((t for t in self.tum if t["id"] == self.secili_id), None)

    def _firma_goster(self):
        t = self._secili()
        if not t:
            renk, zemin = R["dugme_k"], R["yok_z"]
            self.secilen_ad.configure(text="Firma seçilmedi", fg=R["gri"])
            self.secilen_alt.configure(text="Listeden seçin ya da yazarak arayın.")
        else:
            tanimli = bool(t.get("klasor"))
            renk, zemin = (R["yesil"], R["yesil_z"]) if tanimli else (R["sari"], R["sari_z"])
            kok_adi = Path(cikti.FIRMALAR).name or str(cikti.FIRMALAR)
            yer = (f"Kayıt yeri: {kok_adi}\\{t['klasor']}\\KDV\\{self.yil_no}-{self.ay_no:02d}" if tanimli
                   else "Klasör tanımlı değil — Başlat'ta sorulacak.")
            if not self._kok_var():
                yer = "Kayıt klasörü seçilmedi ya da erişilemiyor (üstteki yazıya tıklayın)."
            self.secilen_ad.configure(text=unvan_sade(t["unvan"]), fg=R["yazi"])
            ikinci = t.get("luca_hesap") == "ikinci"
            luca_ad = (next((a for i, a in (self.luca_firmalar2 if ikinci else self.luca_firmalar) if i == t.get("luca")), "")
                       if t.get("luca") else "")
            luca_bilgi = (f" · Luca{' (2. hesap)' if ikinci else ''}: {luca_ad or 'tanımlı'}" if t.get("luca") else " · Luca: tanımsız")
            if t.get("vkn_uyusmazligi"):            # kırmızı uyarı: eşleme başka mükellefe ait olabilir, sorgu engelli
                renk, zemin = R["kirmizi"], R["kirmizi_z"]
                yer = f"VKN UYUŞMAZLIĞI — {t['vkn_uyusmazligi']}. Sorgu yapılmaz; firmalar.json kaydını düzeltin."
            self.secilen_alt.configure(text=f"VKN {t['vkn'] or '—'} · E-Mükellef no {t['id']}{luca_bilgi}\n{yer}")
        self.secilen_cubuk.configure(bg=renk)
        for w in (self.secilen_kutu, self.secilen_ad, self.secilen_alt):
            w.configure(bg=zemin)
        self._onceki_yenile()                       # firma ya da dönem değişti (ya da firma kaydı güncellendi)

    # ------------------------------------------------------------ dönem
    def _donem(self):
        return self.ay_no, self.yil_no

    def _donem_kaydir(self, yon):
        ay, yil = self.ay_no + yon, self.yil_no
        if ay < 1:
            ay, yil = 12, yil - 1
        elif ay > 12:
            ay, yil = 1, yil + 1
        if 2020 <= yil <= 2100:
            self.ay_no, self.yil_no = ay, yil
            self._donem_guncelle()

    def _donem_guncelle(self):
        ay, yil = self._donem()
        o_ay, o_yil = emukellef.odeme_ayi(ay, yil)
        p_ay, p_yil = (12, yil - 1) if ay == 1 else (ay - 1, yil)
        A = cikti.AYLAR
        bu, onc, ode = f"{A[ay - 1]} {yil}", f"{A[p_ay - 1]} {p_yil}", f"{A[o_ay - 1]} {o_yil}"
        self.donem_yazi.configure(text=bu)
        self.donem_ipucu.configure(text=f"Önceki dönem: {onc} · KDV2 ödeme ayı: {ode}")
        kapsam = {"beyan": onc, "muhsgk": f"{A[p_ay - 1]} – {A[ay - 1]}", "sgk6661": f"{yil - 1} – {yil}" if ay == 1 else f"{yil} yılı",
                  "sgk_giris_cikis": f"{A[p_ay - 1]} – {A[ay - 1]}", "efatura_gelen": bu, "efatura_giden": bu, "earsiv": bu,
                  "earsiv_giden": bu, "adina": "çapraz kontrol", "iptal_itiraz": f"{A[ay - 1]} – {A[o_ay - 1]}",
                  "kdv2": f"ödeme ayı {A[o_ay - 1]}", "s109": f"{A[ay - 1]} – {A[o_ay - 1]}", "alindi": f"{A[ay - 1]} – {A[o_ay - 1]}",
                  "tahsilat": f"{A[p_ay - 1]} – {A[o_ay - 1]}", "borc": "bugün", "okc": bu, "pos": bu, "todeb": bu, "ithalat": bu,
                  "arac": "bugün", "arac_gecmis": "bugün", "arac_alim": str(yil), "bildirim": "son 6 ay",
                  "karsit": "son 6 ay", "etebligat": "son 6 ay", "luca_kebir": f"{yil} yılı", "luca_mizan_ay": bu,
                  "luca_mizan_yil": f"Ocak – {A[ay - 1]}", "luca_hesap_plani": f"{yil} yılı", "luca_ae_alis": bu, "luca_ae_satis": bu, "luca_bordro": bu,
                  "luca_utts": f"{A[ay - 1]} + {A[ay % 12]} 1–15", "luca_esmm_alis": f"{A[ay - 1]} + {A[ay % 12]} 1–10",
                  "luca_esmm_satis": f"{A[ay - 1]} + {A[ay % 12]} 1–10"}
        for a, w in self.kapsam_yazi.items():
            w.configure(text=kapsam.get(a, ""))
        self._firma_goster()
        if hasattr(self, "pano_g"):
            self.pano_g.donem_degisti()

    # ------------------------------------------------------------ günlük ve sonuç paneli
    def _yaz(self, metin):
        zaman = datetime.now().strftime("%H:%M:%S")
        etiket = "hata" if "HATA" in metin else ("uyari" if ("UYARI" in metin or "ACİL" in metin) else ("baslik" if metin.startswith("=====") else None))
        if etiket == "hata":
            self.son_hata = metin[:300]
        self.son_gunluk = time.time()
        self.gunluk.config(state="normal")
        self.gunluk.insert("end", zaman + "  ", "zaman")
        self.gunluk.insert("end", metin + "\n", etiket or ())
        self.gunluk.see("end")
        self.gunluk.config(state="disabled")
        if hasattr(self, "pano_g"):
            self.pano_g.son_satir(zaman, metin)
        try:
            with open(GUNLUK, "a", encoding="utf-8") as g:
                g.write(f"{datetime.now():%d.%m.%Y %H:%M:%S} {metin}\n")
        except OSError:
            pass

    # ------------------------------------------------------------ görünüm: Firma panosu / Klasik
    def _gorunum_degistir(self):
        self._gorunum_uygula("klasik" if self.gorunum == "pano" else "pano")

    # ---- canlı önizleme (19.12.2026, kullanıcı isteği): işlem yapılan Luca/E-Mükellef/Mihsap sayfası sağ altta, her zaman üstte
    def _onizleme_degistir(self):
        if self.onizleme_p is not None:
            self._onizleme_kapat()
        else:
            self._onizleme_ac()

    def _onizleme_ac(self, kaydet=True):
        if self.onizleme_p is not None or not onizleme.destek():
            return
        import onizleme_pencere
        boyut = self.ayarlar.get("onizleme_boyut") or "kucuk"
        onizleme.DEPO.ayarla(acik=True, boyut=boyut)
        try:
            self.onizleme_p = onizleme_pencere.OnizlemePenceresi(self.kok, kapat=self._onizleme_kapat, boyut=boyut,
                                                                 boyut_degisti=self._onizleme_boyut)
        except Exception as e:
            onizleme.DEPO.ayarla(acik=False)
            self._yaz(f"Canlı izleme penceresi açılamadı: {type(e).__name__}: {e}")
            return
        if kaydet:
            self.ayarlar = ayar.ayar_yaz(onizleme_acik=True)
        self._onizleme_isciler()
        self.b_onizleme.configure(text="◉  Canlı izleme açık", bg="#2f7d4f", activebackground="#3a9460")

    def _onizleme_kapat(self, kaydet=True):
        p, self.onizleme_p = self.onizleme_p, None
        onizleme.DEPO.ayarla(acik=False)            # işçiler screencast'i durdurur, eski kareler silinir
        if p is not None:
            p.kapat()
        if kaydet:
            self.ayarlar = ayar.ayar_yaz(onizleme_acik=None)
        self._onizleme_isciler()
        if hasattr(self, "b_onizleme"):
            self.b_onizleme.configure(text="◉  Canlı izleme", bg="#2d4d78", activebackground="#3a5f90")

    def _onizleme_boyut(self, boyut):
        onizleme.DEPO.ayarla(boyut=boyut)
        self.ayarlar = ayar.ayar_yaz(onizleme_boyut=None if boyut == "kucuk" else boyut)
        self._onizleme_isciler()

    def _onizleme_isciler(self):
        """Boşta bekleyen işçiler de ayarı hemen uygulasın (meşgul olan, iş sırasında _iptal_mi'de yakalar)."""
        try:
            self.isci.gonder("onizle", sessiz=True)
            self.luca_havuz.onizle()
        except Exception:
            pass

    def _gorunum_uygula(self, g, kaydet=True):
        self.gorunum = g
        self.govde.pack_forget()
        self.pano_g.pack_forget()
        if g == "pano":
            self.pano_g.pack(fill="both", expand=True)
            self.pano_g.yenile(gecikme=50)
            self.pano_g.secim_degisti()
        else:
            self.govde.pack(fill="both", expand=True, padx=12, pady=12)
        self.b_gorunum.configure(text="☰  Klasik" if g == "pano" else "▦  Pano")
        if kaydet:
            try:
                self.ayarlar = ayar.ayar_yaz(gorunum=g)
            except OSError:
                pass

    def _pano_yenile(self, idler=None):
        if hasattr(self, "pano_g"):
            self.pano_g.yenile(idler)

    def _alt_goster(self, hangi):
        if hangi == "sonuc" and self.bitis is None:
            hangi = "gunluk"
        self.gunluk.pack_forget()
        self.sonuc.pack_forget()
        (self.sonuc if hangi == "sonuc" else self.gunluk).pack(fill="both", expand=True)
        self.alt_gorunen = hangi
        self.alt_baslik.configure(text="SONUÇ" if hangi == "sonuc" else "GÜNLÜK")
        self.alt_gecis.configure(text=("Günlüğü göster ▸" if hangi == "sonuc" else ("Sonucu göster ▸" if self.bitis else "")))
        if hangi == "gunluk":
            self.gunluk.see("end")

    def _sonuc_kur(self, b):
        """Çalıştırma bitince: özet satırı, ACİL ve HATA kutuları, dosya düğmeleri."""
        self.bitis = b
        for w in self.sonuc.winfo_children():
            w.destroy()
        s = b.get("sayim", {})
        ust = tk.Frame(self.sonuc, bg=R["kart"])
        ust.pack(fill="x", pady=(0, 5))
        durdu = b.get("durdu")
        tk.Label(ust, text="Bitti" if not durdu else f"Durduruldu ({durdu})", bg=R["kart"], fg=R["yazi"] if not durdu else R["kirmizi"],
                 font=(YAZI, 11, "bold")).pack(side="left")
        parca = [f"{s.get('veri', 0)} sorguda veri var", f"{s.get('kayit_yok', 0)} kayıt yok", f"{s.get('hata', 0)} hata"]
        if s.get("calistirilmadi"):
            parca.append(f"{s['calistirilmadi']} çalıştırılmadı")
        if b.get("fatura_sayisi"):
            parca.append(f"{b['fatura_sayisi']} fatura")
        tk.Label(ust, text=f"{b.get('firma', '')} · {b.get('donem', '')} — " + " · ".join(parca), bg=R["kart"], fg=R["yok"],
                 font=(YAZI, 9)).pack(side="left", padx=(10, 0))

        def kutu(etiket, metin, renk, zemin, dugme_adi=None, komut=None):
            c = tk.Frame(self.sonuc, bg=renk)
            c.pack(fill="x", pady=(0, 5))
            ic = tk.Frame(c, bg=zemin)
            ic.pack(fill="x", padx=(4, 0))
            if dugme_adi:
                dugme(ic, dugme_adi, komut, kucuk=True, zemin=R["kart"]).pack(side="right", padx=8, pady=4)
            tk.Label(ic, text=etiket, bg=zemin, fg=renk, font=(YAZI, 9, "bold")).pack(side="left", padx=(8, 6), pady=4)
            tk.Label(ic, text=metin, bg=zemin, fg=R["yazi"], font=(YAZI, 9), anchor="w", justify="left", wraplength=560).pack(side="left", fill="x", pady=4)

        acil = b.get("acil") or []
        for a in acil[:2]:
            tebligat = "E-Tebligat" in a and b.get("tebligat_klasoru")
            kutu("ACİL", a[:230] + ("…" if len(a) > 230 else ""), R["kirmizi"], R["kirmizi_z"],
                 "Tebligat klasörünü aç" if tebligat else None, (lambda: self._ac(b["tebligat_klasoru"])) if tebligat else None)
        if len(acil) > 2:
            kutu("ACİL", f"{len(acil) - 2} uyarı daha var; günlüğe ve Kontrol Özeti'ne bakın.", R["kirmizi"], R["kirmizi_z"])
        hatalar = b.get("hatalar") or []
        if b.get("eksik"):
            if hatalar:
                ad, mesaj = hatalar[0]
                metin = f"{ad}: {mesaj[:170]}" + ("…" if len(mesaj) > 170 else "") + (f"  (+{len(hatalar) - 1} hata daha)" if len(hatalar) > 1 else "")
            else:
                metin = f"{s.get('calistirilmadi', 0)} sorgu çalıştırılmadı."
            kutu("HATA" if hatalar else "EKSİK", metin, R["sari"], R["sari_z"], "Yalnız hatalıları tekrar dene", self._tekrar)
        alt = tk.Frame(self.sonuc, bg=R["kart"])
        alt.pack(fill="x", pady=(2, 0))
        for ad, yol, ana in (("Kontrol Özetini aç", b.get("ozet"), True), ("Dönem klasörünü aç", b.get("donem_klasoru"), False),
                             ("Fatura dökümü (Excel)", b.get("dokum"), False)):
            d = dugme(alt, ad, lambda y=yol: self._ac(y), ana=ana)
            d.pack(side="left", padx=(0, 8))
            if not yol:
                d.d.configure(state="disabled")
        self._alt_goster("sonuc")

    def _ac(self, yol):
        try:
            if yol and Path(yol).exists():
                if not sistem.dosya_ac(yol):
                    self._yaz(f"Dosya/klasör: {yol}")
            else:
                self._yaz(f"UYARI: açılacak dosya/klasör bulunamadı: {yol}")
        except OSError as e:
            self._yaz(f"UYARI: açılamadı: {e}")

    # ------------------------------------------------------------ görevler
    def _gorev(self, ad, **kw):
        if self.calisiyor:
            self._yaz("Bir işlem sürüyor; bitmesini bekleyin veya Durdur'a basın.")
            return False
        self.isci.gonder(ad, **kw)
        return True

    def tarayici_goster(self, goster, hizmet="emukellef"):
        """Tarayıcıyı görünür/gizli açma görevini gönderir; işçi meşgulse False döner."""
        if not self._gorev("tarayici_ac", gorunur=bool(goster), hizmet_adi=hizmet):
            return False
        self.giris_ertelendi = bool(goster)         # görünür modda giriş tarayıcıdan yapılır
        self.son_kontrol = time.time()
        if not goster:
            self.luca_elle = None
        return True

    def luca_giris_ac(self, sonra=None, lucasiz=None, hesap="ana"):
        if self.calisiyor:
            self._yaz("Bir işlem sürüyor; bitince Luca girişi yapabilirsiniz.")
            return
        if self.luca_p is None and self.giris_p is None:
            self.luca_p = LucaGirisPenceresi(self, sonra=sonra, lucasiz=lucasiz, hesap=hesap)

    def _luca_bagli(self, hesap):
        return (self.luca2 if hesap == "ikinci" else self.luca) is True

    def _luca_eslesme_degistir(self):
        """Ayarlar: seçili firmanın Luca karşılığını (ve hesabını) yeniden seçtirir."""
        t = self._secili()
        if not t or not t.get("klasor"):
            messagebox.showinfo("Luca eşlemesi", "Önce klasörü tanımlı bir firma seçin.", parent=self.kok)
            return
        if self.calisiyor:
            self._yaz("Bir işlem sürüyor; bitince eşlemeyi değiştirebilirsiniz.")
            return
        self._luca_firma_sor(t)

    def _luca2_oneri(self, elle=False):
        """İkinci Luca hesabının listesine ada göre eşleme önerisi: Luca kısa adının her sözcüğü firmanın unvan/kısa ad sözcüklerinden
        biriyle (baştan) tutuyorsa ve tek aday varsa önerilir. Hiçbir eşleme kullanıcı onayı olmadan değişmez; başka bir Luca
        firmasına eşli olanlar listede gösterilir ama işaretsiz gelir."""
        if not self.luca_firmalar2:
            return

        def sozcuk(x):
            return [w for w in re.split(r"[^0-9a-z]+", norm(x)) if w]
        oneriler = []
        for t in self.tum:
            if not t.get("klasor") or (t.get("luca") and t.get("luca_hesap") == "ikinci"):
                continue
            firma_s = sozcuk(t.get("unvan", "")) + sozcuk(t.get("ad") or "")
            adaylar = [(i, a) for i, a in self.luca_firmalar2
                       if sozcuk(a) and all(any(f.startswith(w) or (len(f) >= 3 and w.startswith(f)) for f in firma_s) for w in sozcuk(a))]
            if len(adaylar) == 1:
                oneriler.append((t, adaylar[0]))
        if not oneriler:
            if elle:
                messagebox.showinfo("Luca ikinci hesap", "İkinci hesabın listesinde ada göre eşleşen firma bulunamadı. Eşlemeyi firma "
                                    "seçip Ayarlar > 'Seçili firmanın Luca eşlemesini değiştir' ile yapabilirsiniz.", parent=self.kok)
            return
        p = tk.Toplevel(self.kok)
        p.title("Luca ikinci hesap: eşleme önerisi")
        p.configure(bg=R["kart"])
        ana = tk.Frame(p, bg=R["kart"], padx=16, pady=12)
        ana.pack(fill="both", expand=True)
        tk.Label(ana, text="İkinci Luca hesabının (855'li) listesinde ada göre eşleşen firmalar. İşaretlediklerinizin Luca karşılığı "
                           "ikinci hesaptaki firma olarak kaydedilir. Şu an başka bir Luca firmasına eşli olanlar işaretsiz gelir.",
                 bg=R["kart"], fg=R["gri"], font=(YAZI, 9), wraplength=560, justify="left").pack(anchor="w", pady=(0, 8))
        degiskenler = []
        for t, (sid, ad) in oneriler:
            onceki = ""
            if t.get("luca"):
                onceki = "   (şu an: " + next((a for i, a in self.luca_firmalar if i == t["luca"]), t["luca"]) + ")"
            v = tk.BooleanVar(value=not t.get("luca"))
            tk.Checkbutton(ana, text=f"{unvan_sade(t['unvan'])}  →  {ad}{onceki}", variable=v, bg=R["kart"], activebackground=R["kart"],
                           font=(YAZI, 9), anchor="w").pack(anchor="w")
            degiskenler.append((v, t, sid, ad))

        def kaydet():
            n = 0
            for v, t, sid, ad in degiskenler:
                if not v.get():
                    continue
                try:
                    self._luca_eslesme_kaydet(t, sid, "ikinci")
                    self._yaz(f"Luca firması tanımlandı: {unvan_sade(t['unvan'])} -> {ad} (Luca 2. hesap)")
                    n += 1
                except Exception as e:
                    self._yaz(f"HATA: Luca eşlemesi kaydedilemedi ({unvan_sade(t['unvan'])}: {type(e).__name__}).")
            p.destroy()
            if n:
                secili = self.secili_id
                self._listeyi_kur()
                self.secili_id = secili
                self._suz()
                self._firma_goster()
        alt = tk.Frame(ana, bg=R["kart"])
        alt.pack(fill="x", pady=(10, 0))
        dugme(alt, "İşaretlileri kaydet", kaydet, ana=True).pack(side="left", padx=(0, 6))
        dugme(alt, "Vazgeç", p.destroy).pack(side="left")
        p.transient(self.kok)
        p.grab_set()

    def _luca_eslesme_kaydet(self, t, sirket_id, hesap="ana"):
        """firmalar.json'daki firma kaydına luca_sirket_id (ve ikinci hesapsa luca_hesap) yazar (kayıt, klasör eşlemesiyle önceden açılmıştır)."""
        veri, hata = eslesme_oku()
        if hata:                                    # bozuk dosyanın üzerine yazılmaz
            raise RuntimeError(hata)
        bulundu = False
        for x in veri.get("firmalar", []):
            if int(x.get("emukellef_id") or 0) == t["id"]:
                x["luca_sirket_id"] = int(sirket_id) if str(sirket_id).isdigit() else sirket_id
                if hesap == "ikinci":
                    x["luca_hesap"] = "ikinci"
                else:
                    x.pop("luca_hesap", None)
                bulundu = True
        if not bulundu:
            raise KeyError("firma kaydı yok")
        json_yaz(FIRMALAR_JSON, veri)

    def _luca_firma_sor(self, t):
        """Seçili firmanın Luca karşılığı tanımlı değilse sorar ve kaydeder; güncel firma kaydını (ya da None) döner."""
        if not self.luca_firmalar and not self.luca_firmalar2:
            messagebox.showwarning("Luca firma listesi yok", "Luca firma listesi henüz alınamadı. Luca'ya giriş yapıp yeniden deneyin.", parent=self.kok)
            return None
        p = LucaFirmaPenceresi(self.kok, t, self.luca_firmalar, self.luca_firmalar2)
        self.kok.wait_window(p)
        if not p.sonuc:
            return None
        try:
            self._luca_eslesme_kaydet(t, p.sonuc[0], p.sonuc[2])
        except Exception as e:
            self._yaz(f"HATA: Luca firması kaydedilemedi ({type(e).__name__}).")
            return None
        self._yaz(f"Luca firması tanımlandı: {unvan_sade(t['unvan'])} -> {p.sonuc[1]}" + (" (Luca 2. hesap)" if p.sonuc[2] == "ikinci" else ""))
        secili = t["id"]
        self._listeyi_kur()
        self.secili_id = secili
        self._suz()
        self._firma_goster()
        return self._secili()

    def giris_ac(self):
        self.giris_ertelendi = False
        if self.giris_p is None and self.luca_p is None:
            self.giris_p = GirisPenceresi(self)

    def _eslesme_kaydet(self, t, ad, klasor):
        veri, hata = eslesme_oku()
        if hata:                                    # bozuk dosyanın üzerine yazılmaz
            raise RuntimeError(hata)
        eski = next((x for x in veri.get("firmalar", []) if int(x.get("emukellef_id") or 0) == t["id"]), {})
        firmalar = [x for x in veri.get("firmalar", []) if int(x.get("emukellef_id") or 0) != t["id"]]
        yeni = {"ad": ad, "klasor": klasor, "emukellef_id": t["id"], "vkn": t.get("vkn", ""), "unvan": t["unvan"]}
        if eski.get("luca_sirket_id"):              # önceden tanımlı Luca karşılığı (ve hesabı) korunur
            yeni["luca_sirket_id"] = eski["luca_sirket_id"]
            if eski.get("luca_hesap"):
                yeni["luca_hesap"] = eski["luca_hesap"]
        firmalar.append(yeni)
        veri["firmalar"] = firmalar
        json_yaz(FIRMALAR_JSON, veri)

    def _baslat_durdur(self):
        if self.toplu:                              # toplu sorgu: kalan firmalar da iptal
            self.toplu["iptal"] = True
            self.isci.iptal()
            self._yaz("Durdurma istendi; açık istek bitince durur, kalan firmalar sorgulanmaz.")
            if not (self.calisiyor or self.kosu or self.beyan_kosu):
                self._toplu_bitir()
            return
        if self.kosu or self.beyan_kosu:
            self.isci.iptal()
            self._yaz("Durdurma istendi; açık istek bitince durur.")
        else:
            self._baslat()

    def _baslat(self, ozel=None):
        """ozel: ekrandaki işaretler yerine çalışacak seçim (pano 'hatalıları yeniden sorgula'): {secim, firma, donem}. Ekrandaki
        işaretlere dokunulmaz; Luca girişi araya girer de bu arada firma ya da dönem değişirse iş iptal edilir."""
        if self.toplu:
            self._yaz("Toplu sorgu sürüyor; bitmesini bekleyin ya da Durdur'a basın.")
            return
        if ozel is not None and (self.secili_id, self.ay_no, self.yil_no) != (ozel["firma"], *ozel["donem"]):
            self._yaz("Firma ya da dönem değişti; hatalı sorguların yeniden sorgulanması iptal edildi.")
            return
        if not self._kok_gerekli():                 # kayıt klasörü yoksa önce o (firma listesi değişebilir: seçim sonra okunur)
            return
        t = self._secili()
        if not t:
            messagebox.showwarning("Firma seçin", "Önce listeden firma seçin.", parent=self.kok)
            return
        if vkn_engeli(t):
            self._yaz("HATA: " + vkn_engeli(t) + ".")
            messagebox.showerror("VKN uyuşmazlığı", vkn_engeli(t) + ".", parent=self.kok)
            return
        secim = dict(ozel["secim"]) if ozel is not None else {k: v.get() for k, v in self.secim.items()}
        yeniden = (lambda: self._baslat(ozel)) if ozel is not None else self._baslat
        if not any(secim.values()):          # alt seçenekler tek başına sayılmaz
            messagebox.showwarning("Seçim yok", "En az bir sorgu işaretleyin.", parent=self.kok)
            return
        if self.calisiyor or self.beyan_kosu:
            self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
            return
        luca_secili = any(secim.get(k) for k in LUCA_SORGULARI)
        emk_secili = any(v for k, v in secim.items() if k in EMK_SORGULARI)
        if emk_secili and self.emk is not True and not self.gorunur:
            self._yaz("E-Mükellef girişi gerekli; giriş yaptıktan sonra Başlat'a basın.")
            self.giris_ac()
            return
        if not t.get("klasor"):
            t = self._klasor_tanimla(t)
            if t is None:
                return
        if luca_secili:
            if ozel is not None:
                lucasiz = lambda: self._baslat({**ozel, "secim": {k: v and k not in LUCA_SORGULARI for k, v in ozel["secim"].items()}})  # noqa: E731
            else:
                lucasiz = lambda: (self._hazir_sec([k for k, v in self.secim.items() if v.get() and k not in LUCA_SORGULARI]),  # noqa: E731
                                   self._baslat())
            if not t.get("luca") and self.luca_firmalar2:   # iki hesabın listesi var: önce eşleme (hangi hesaba girileceği ondan çıkar)
                t = self._luca_firma_sor(t)
                if t is None:
                    self._yaz("Luca firması seçilmedi; Luca sorgularının işaretini kaldırıp yeniden Başlat'a basabilirsiniz.")
                    return
            if luca_hesabi(t) == "ikinci" and t.get("luca"):
                if self.luca2 is not True:          # ikinci hesap: Authenticator yok, kodu kullanıcı yazar
                    self._yaz("Bu firma Luca ikinci hesabında; ikinci hesaba giriş gerekli.")
                    self.luca_giris_ac(sonra=yeniden, lucasiz=lucasiz, hesap="ikinci")
                    return
            elif self.luca is not True and self.gorunur and self.luca_elle:     # elle giriş bekleniyor: pencere yeniden açılmaz
                self.luca_elle = yeniden
                self._yaz("Açılan tarayıcı penceresinde Luca'ya giriş yapıp 'LUCA MALİ MÜŞAVİR PAKETİ'ni açın; program algılayınca kendiliğinden başlar.")
                return
            elif self.luca is not True:             # önce Luca girişi; başarılı olunca Başlat kendiliğinden sürer
                self._yaz("Luca sorguları seçili; Luca girişi gerekli.")
                self.luca_giris_ac(sonra=yeniden, lucasiz=lucasiz)
                return
            if not t.get("luca"):
                t = self._luca_firma_sor(t)
                if t is None:
                    self._yaz("Luca firması seçilmedi; Luca sorgularının işaretini kaldırıp yeniden Başlat'a basabilirsiniz.")
                    return
        ay, yil = self._donem()
        self.kosu_hedef = (t["id"], ay, yil)
        if luca_secili and luca_hesabi(t) == "ikinci" and self.luca2 is not True:     # eşleme az önce ikinci hesaba yapıldı
            self._yaz("Bu firma Luca ikinci hesabında; ikinci hesaba giriş gerekli.")
            self.luca_giris_ac(sonra=yeniden, lucasiz=lucasiz, hesap="ikinci")
            return
        firma = {"ad": t["ad"], "klasor": t["klasor"], "emukellef_id": t["id"], "vkn": t.get("vkn", ""), "unvan": t.get("unvan", ""),
                 "luca_sirket_id": t.get("luca") or "", "luca_hesap": luca_hesabi(t)}
        self.son_kosu_firma = t["id"]
        secim.update({"firma": firma, "ay": ay, "yil": yil, "earsiv_gib": self.earsiv_gib.get(), "pdf": self.pdf.get(),
                      "ae_getir": getattr(self, "ae_getir", True)})
        son = [t["id"]] + [i for i in self.ayarlar.get("son_firmalar", []) if i != t["id"]]
        self.ayarlar["son_firmalar"] = son[:6]
        try:
            self.ayarlar = ayar.ayar_yaz(son_firmalar=son[:6])
        except OSError:
            pass
        self._sonlari_ciz()
        self._durumlari_sifirla()                   # yeni çalıştırmada renkler sıfırlanır
        self.bitis = None
        self._alt_goster("gunluk")
        self._kosu_basla()
        self.isci.gonder("baslat", secim=secim)     # işçiye kopya gider; işçi Tkinter'a dokunmaz

    # ------------------------------------------------------------ sık kullanılan firmalar ve toplu sorgu (kullanıcı isteği 26.11.2026)
    # Liste E-Mükellef adresine göre saklanır (başka ofisin aynı numaralı mükellefi karışmaz). Toplu sorgu, seçili sorguları ve dönemi
    # listedeki her firma için SIRAYLA, Başlat'a basılmış gibi çalıştırır; eksik klasör / Luca firması başta bir kez sorulur.
    def _sik_anahtar(self):
        return emukellef.ADRES.replace("https://", "").strip("/")

    def _sik_idler(self):
        d = self.ayarlar.get("sik_firmalar")
        liste = d.get(self._sik_anahtar(), []) if isinstance(d, dict) else []
        cikis = []
        for i in liste if isinstance(liste, list) else []:
            try:
                i = int(i)
            except (TypeError, ValueError):
                continue
            if i not in cikis:
                cikis.append(i)
        return cikis

    def _sik_ciz(self):
        if not hasattr(self, "sik_satir"):
            return
        for w in self.sik_satir.winfo_children():
            w.destroy()
        n = sum(1 for i in self._sik_idler() if any(t["id"] == i for t in self.tum))
        # 'Son kullanılanlar' düğmeleriyle aynı düzen: başlık satırı + üç eşit genişlikte düğme (dar pencerede üst üste binmez)
        tk.Label(self.sik_satir, text=f"Sık kullanılanlar ({n} firma):", bg=R["kart"], fg=R["gri"], font=(YAZI, 8)).grid(
            row=0, column=0, columnspan=3, sticky="w")

        def yap(metin, komut, sutun):
            b = tk.Button(self.sik_satir, text=metin, command=komut, relief="flat", bd=0, cursor="hand2", font=(YAZI, 8, "bold"),
                          bg=R["dugme_z"], fg=R["lacivert"], activebackground=R["secili_z"], disabledforeground=R["acik_gri"], padx=4, pady=2)
            b.grid(row=1, column=sutun, sticky="we", padx=(0, 4 if sutun < 2 else 0), pady=(3, 0))
            return b
        self.b_sik_duzenle = yap("Listeyi düzenle", self._sik_duzenle, 0)
        self.b_toplu = yap("Toplu sorgula" if not self.toplu else "Sürüyor…", self._toplu_baslat, 1)
        self.b_toplu_beyan = yap("Beyanname indir", self._toplu_beyan_baslat, 2)
        self.b_giris_cikis = tk.Button(self.sik_satir, text="SGK işe giriş / çıkış indir (tüm mükellefler)", command=self._giris_cikis_toplu_baslat,
                                       relief="flat", bd=0, cursor="hand2", font=(YAZI, 8, "bold"), bg=R["dugme_z"], fg=R["lacivert"],
                                       activebackground=R["secili_z"], disabledforeground=R["acik_gri"], padx=4, pady=2)
        self.b_giris_cikis.grid(row=2, column=0, columnspan=3, sticky="we", pady=(3, 0))
        self._gunluk_satiri_ciz()
        for c in range(3):
            self.sik_satir.grid_columnconfigure(c, weight=1, uniform="sik")
        self._dugme_guncelle()

    # ---- günlük artımlı fatura çekme (kullanıcı isteği 25.12.2026; mantık: gunluk_cekim.py, görev: tarayici.Isci._g_gunluk_cek)
    # Sık kullanılan firmaların faturaları her gün seçilen saatte, son çekilen günden bugüne çekilir (E-Mükellef + Luca GİB'den
    # Getir). Program o saatte kapalıysa / giriş yoksa / başka iş sürüyorsa, uygun olduğu ilk anda (aynı gün) başlar. Otomatik
    # koşu pencere açmaz; sonuç günlüğe ve bu satırdaki etikete yazılır.
    def _gunluk_satiri_ciz(self):
        if not hasattr(self, "gunluk_acik"):
            s, d = gunluk_cekim.saat_coz(self.ayarlar.get("gunluk_cekim_saat"))
            self.gunluk_acik = tk.BooleanVar(value=bool(self.ayarlar.get("gunluk_cekim")))
            self.gunluk_saat, self.gunluk_dakika = tk.StringVar(value=f"{s:02d}"), tk.StringVar(value=f"{d:02d}")
        g = tk.Frame(self.sik_satir, bg=R["kart"])
        g.grid(row=3, column=0, columnspan=3, sticky="we", pady=(5, 0))
        tk.Checkbutton(g, text="Faturaları her gün çek, saat", variable=self.gunluk_acik, command=self._gunluk_ayar_kaydet,
                       bg=R["kart"], activebackground=R["kart"], font=(YAZI, 8), anchor="w", bd=0, highlightthickness=0).pack(side="left")
        for degisken, degerler in ((self.gunluk_saat, [f"{i:02d}" for i in range(24)]),
                                   (self.gunluk_dakika, [f"{i:02d}" for i in range(0, 60, 5)])):
            if degisken is self.gunluk_dakika:
                tk.Label(g, text=":", bg=R["kart"], font=(YAZI, 8)).pack(side="left")
            c = ttk.Combobox(g, width=3, state="readonly", values=degerler, textvariable=degisken, font=(YAZI, 8))
            c.pack(side="left")
            c.bind("<<ComboboxSelected>>", lambda e: self._gunluk_ayar_kaydet())
        self.b_gunluk = tk.Button(g, text="Şimdi çek" if not (self.toplu and self.toplu["tur"] == "gunluk") else "Sürüyor…",
                                  command=self._gunluk_cekim_baslat, relief="flat", bd=0, cursor="hand2", font=(YAZI, 8, "bold"),
                                  bg=R["dugme_z"], fg=R["lacivert"], activebackground=R["secili_z"], disabledforeground=R["acik_gri"],
                                  padx=6, pady=2)
        self.b_gunluk.pack(side="right")
        self.gunluk_etiket = tk.Label(self.sik_satir, text=self._gunluk_etiket_metni(), bg=R["kart"], fg=R["gri"], font=(YAZI, 8),
                                      anchor="w", justify="left")
        self.gunluk_etiket.grid(row=4, column=0, columnspan=3, sticky="we")

    def _gunluk_etiket_metni(self):
        return "Son çekim: " + str(self.ayarlar.get("gunluk_cekim_ozet") or "henüz yapılmadı")

    def _gunluk_ayar_kaydet(self):
        saat = f"{self.gunluk_saat.get()}:{self.gunluk_dakika.get()}"
        try:
            self.ayarlar = ayar.ayar_yaz(gunluk_cekim=bool(self.gunluk_acik.get()), gunluk_cekim_saat=saat)
        except OSError as e:
            messagebox.showerror("Günlük fatura çekme", f"Ayar kaydedilemedi: {e}", parent=self.kok)
            return
        self._yaz("Günlük fatura çekme: " + (f"açık, her gün {saat} (sık kullanılan firmalar)." if self.gunluk_acik.get() else "kapalı."))

    def _gunluk_cekim_bak(self):
        """Saniyelik zamanlayıcıdan (30 sn'de bir): otomatik günlük çekimin zamanı geldiyse ve program boştaysa başlatır."""
        simdi = time.time()
        if simdi - getattr(self, "gunluk_son_bakis", 0) < 30:
            return
        self.gunluk_son_bakis = simdi
        if not gunluk_cekim.zamani_geldi(self.ayarlar):
            return
        if (self._toplu_mesgul() or self.giris_p is not None or self.luca_p is not None or self.luca_elle or self.kok_soruluyor
                or (self.komut and self.komut.get("durum") == "calisiyor") or self.luca_komutlar or self.luca_ana_bekleyen
                or self.luca_havuz.mesgul_mu() or self.aktar_ayar or self.aktar_bekleyen or self.kok.grab_current() is not None):
            return                                  # başka iş / pencere var: boşalınca (aynı gün) başlar
        if not self.tum or not self._kok_var():
            return
        if self.emk is not True:
            bugun = date.today().isoformat()
            if getattr(self, "gunluk_giris_notu", None) != bugun:
                self.gunluk_giris_notu = bugun
                self._yaz("Günlük fatura çekme: E-Mükellef girişi yok; giriş yapılınca kendiliğinden başlayacak.")
            return
        self._gunluk_cekim_baslat(otomatik=True)

    def _gunluk_cekim_baslat(self, otomatik=False, komut=False, idler=None):
        """Günlük artımlı fatura çekmeyi başlatır: 'Şimdi çek' düğmesi, otomatik zamanlayıcı ya da komut (komut.py fatura-cek).
        idler: yalnız bu firmalar (komut); verilmezse sık kullanılan firmalar. Başlayamazsa nedenini döner (komut için)."""
        if self.toplu:
            return "toplu iş sürüyor"
        if not otomatik and not komut:
            if not self._kok_gerekli():
                return None
            if self._toplu_mesgul():
                self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
                return None
            if self.emk is not True and not self.gorunur:
                self._yaz("E-Mükellef girişi gerekli; giriş yaptıktan sonra 'Şimdi çek'e yeniden basın.")
                self.giris_ac()
                return None
        tam_liste = idler is None
        plan, atlanan = [], []
        for mid in (self._sik_idler() if tam_liste else idler):
            t = self._firma_kaydi(mid)
            if t is None:
                if not tam_liste:
                    atlanan.append((str(mid), "firma listesinde yok"))
                continue
            ad = t.get("ad") or kisa_ad_oner(t["unvan"])
            if vkn_engeli(t):
                atlanan.append((ad, "VKN uyuşmazlığı: " + t["vkn_uyusmazligi"]))
                continue
            if not t.get("klasor"):
                t = self._klasor_otomatik(t)
                if t is None:
                    atlanan.append((ad, getattr(self, "klasor_red_nedeni", "") or "klasör tanımlı değil"))
                    continue
                ad = t.get("ad") or ad
            plan.append({"id": t["id"], "ad": ad})
        if not plan:
            neden = "çekilecek firma yok" + (" (önce 'Listeyi düzenle' ile sık kullanılan firmaları seçin)" if not atlanan else
                                             ": " + "; ".join(f"{a} ({n})" for a, n in atlanan)[:300])
            if otomatik:                            # bugün yeniden denenmez (liste boş); liste dolunca ertesi gün başlar
                self._yaz("Günlük fatura çekme: " + neden + ".")
                self._gunluk_ayar_yaz(gunluk_cekim_son=date.today().isoformat())
            elif not komut:
                messagebox.showinfo("Günlük fatura çekme", neden[0].upper() + neden[1:] + ".", parent=self.kok)
            return neden
        if tam_liste:                               # tek firmalık komut otomatik çekimin zamanını etkilemez
            self._gunluk_ayar_yaz(gunluk_cekim_deneme=datetime.now().isoformat(timespec="seconds"))
        if not otomatik:
            self._alt_goster("gunluk")
        self._toplu_calistir("gunluk", plan, atlanan, baslik="Günlük fatura çekme" + (" (otomatik)" if otomatik else ""), komut=komut,
                             sessiz=otomatik, tam_liste=tam_liste)
        return None

    def _gunluk_ayar_yaz(self, **degisiklik):
        try:
            self.ayarlar = ayar.ayar_yaz(**degisiklik)
        except OSError as e:
            self._yaz(f"UYARI: günlük çekim ayarı yazılamadı: {e}")

    def _gunluk_bitti(self, tp, kalan, eksik):
        """Günlük çekim koşusu bitti: bugünün tamamlandığını (liste sonuna gelindi ya da kullanıcı durdurdu) ve özetini kaydeder.
        Oturum düştüğü için yarıda kaldıysa deneme anı silinir: giriş yapılınca hemen yeniden başlar."""
        s = int(time.time() - tp["baslangic"])
        ozet = (f"{datetime.now():%d.%m.%Y %H:%M} — {len(tp['sonuclar'])} firma, {s // 60} dk"
                + (f", {eksik} firmada sorun/eksik" if eksik else ", sorun yok")
                + (f" — YARIDA KALDI ({tp['durdu'] or 'durduruldu'})" if (kalan or tp["durdu"]) else ""))
        d = {"gunluk_cekim_ozet": ozet}
        if tp.get("tam_liste"):
            if (not kalan and not tp["durdu"]) or tp["iptal"]:
                d["gunluk_cekim_son"] = tp["gun"]       # koşunun BAŞLADIĞI gün (gece yarısını aşan koşu ertesi günü kapatmasın)
            elif tp["durdu"]:
                d["gunluk_cekim_deneme"] = None
        self._gunluk_ayar_yaz(**d)
        try:
            self.gunluk_etiket.configure(text=self._gunluk_etiket_metni())
        except (AttributeError, tk.TclError):
            pass

    def _sik_duzenle(self):
        if self.toplu:
            return
        p = SikFirmaPenceresi(self.kok, self.tum, self._sik_idler())
        self.kok.wait_window(p)
        if p.sonuc is None:
            return
        d = self.ayarlar.get("sik_firmalar")
        d = dict(d) if isinstance(d, dict) else {}
        d[self._sik_anahtar()] = list(p.sonuc)
        try:
            self.ayarlar = ayar.ayar_yaz(sik_firmalar=d)
        except OSError as e:
            messagebox.showerror("Sık kullanılan firmalar", f"Liste kaydedilemedi: {e}", parent=self.kok)
            return
        self._yaz(f"Sık kullanılan firmalar kaydedildi: {len(p.sonuc)} firma.")
        self._sik_ciz()
        self._pano_yenile()

    def _toplu_mesgul(self):
        return bool(self.calisiyor or self.kosu or self.beyan_kosu or self.toplu or not self._isci_bos())

    def _firma_kaydi(self, mid):
        return next((x for x in self.tum if x["id"] == mid), None)

    @staticmethod
    def _toplu_onay_metni(bas, satirlar, atlanan):
        return (bas + "\n\n" + "\n".join(f"• {s}" for s in satirlar[:30]) + (f"\n… ve {len(satirlar) - 30} firma daha" if len(satirlar) > 30 else "")
                + ("\n\nAtlanacak:\n" + "\n".join(f"• {a}: {n}" for a, n in atlanan) if atlanan else "")
                + "\n\nSürerken 'Durdur' kalan firmaları da iptal eder. Başlasın mı?")

    def _toplu_baslat(self):
        """'Toplu sorgula': seçili sorgular + dönem, sık kullanılan firmalar için sırayla (her biri Başlat'a basılmış gibi)."""
        if self.toplu:
            return
        if not self._kok_gerekli():
            return
        if self._toplu_mesgul():
            self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
            return
        idler = [i for i in self._sik_idler() if self._firma_kaydi(i)]
        if not idler:
            messagebox.showinfo("Toplu sorgula", "Önce 'Düzenle' ile sık kullanılan firmaları seçip kaydedin.", parent=self.kok)
            return
        secim = {k: v.get() for k, v in self.secim.items()}
        if not any(secim.values()):
            messagebox.showwarning("Seçim yok", "En az bir sorgu işaretleyin.", parent=self.kok)
            return
        luca_secili = any(secim.get(k) for k in LUCA_SORGULARI)
        emk_secili = any(v for k, v in secim.items() if k in EMK_SORGULARI)
        if emk_secili and self.emk is not True and not self.gorunur:
            self._yaz("E-Mükellef girişi gerekli; giriş yaptıktan sonra 'Toplu sorgula'ya yeniden basın.")
            self.giris_ac()
            return
        if luca_secili:
            if self.luca is not True and self.gorunur and self.luca_elle:
                self.luca_elle = self._toplu_baslat
                self._yaz("Açılan tarayıcı penceresinde Luca'ya giriş yapıp 'LUCA MALİ MÜŞAVİR PAKETİ'ni açın; toplu sorgu kendiliğinden başlar.")
                return
            if self.luca is not True:
                self._yaz("Luca sorguları seçili; Luca girişi gerekli.")
                self.luca_giris_ac(sonra=self._toplu_baslat)
                return
        ay, yil = self._donem()
        ayarlar_ = {"earsiv_gib": self.earsiv_gib.get(), "pdf": self.pdf.get(), "ae_getir": True}      # onaydaki değerler sabitlenir
        plan, atlanan = self._toplu_plan_sorgu(idler, secim, sor=True)
        if not plan:
            messagebox.showwarning("Toplu sorgula", "Sorgulanacak firma kalmadı.\n\n" + "\n".join(f"• {a}: {n}" for a, n in atlanan), parent=self.kok)
            return
        metin = self._toplu_onay_metni(f"{cikti.AYLAR[ay - 1]} {yil} dönemi için {len(plan)} firma sırayla sorgulanacak:",
                                       [f"{p_['ad']} ({p_['n']} sorgu)" + (f" — {p_['not']}" if p_["not"] else "") for p_ in plan], atlanan)
        if not messagebox.askyesno("Toplu sorgula", metin, parent=self.kok):
            return
        if self._toplu_mesgul():                    # soru açıkken başka iş başlamış olabilir
            self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
            return
        self._toplu_calistir("sorgu", plan, atlanan, ay, yil, ayarlar_)

    def _toplu_beyan_baslat(self):
        """'Beyanname indir': seçili dönemin verilen KDV1/KDV2/MUHSGK beyanname + tahakkuklarını sık kullanılan firmalar için indirir."""
        if self.toplu:
            return
        if not self._kok_gerekli():
            return
        if self._toplu_mesgul():
            self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
            return
        idler = [i for i in self._sik_idler() if self._firma_kaydi(i)]
        if not idler:
            messagebox.showinfo("Beyanname indir", "Önce 'Düzenle' ile sık kullanılan firmaları seçip kaydedin.", parent=self.kok)
            return
        if self.emk is not True and not self.gorunur:
            self._yaz("E-Mükellef girişi gerekli; giriş yaptıktan sonra 'Beyanname indir'e yeniden basın.")
            self.giris_ac()
            return
        ay, yil = self._donem()
        plan, atlanan = self._toplu_plan_beyan([(i, ay, yil) for i in idler], sor=True)
        if not plan:
            messagebox.showwarning("Beyanname indir", "İndirilecek firma kalmadı.\n\n" + "\n".join(f"• {a}: {n}" for a, n in atlanan), parent=self.kok)
            return
        metin = self._toplu_onay_metni(f"{cikti.AYLAR[ay - 1]} {yil} döneminin verilen KDV1 / KDV2 / MUHSGK beyanname ve tahakkukları "
                                       f"{len(plan)} firma için indirilecek (Beyanname Takip paneli de güncellenir):",
                                       [p_["ad"] for p_ in plan], atlanan)
        if not messagebox.askyesno("Beyanname indir", metin, parent=self.kok):
            return
        if self._toplu_mesgul():
            self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
            return
        self._toplu_calistir("beyan", plan, atlanan, ay, yil)

    # ---- SGK işe giriş / işten çıkış bildirgeleri, toplu (kullanıcı isteği 17.12.2026): tek liste isteği, tüm mükellefler
    def _giris_cikis_firmalari(self):
        """Toplu indirmenin mükellefleri: programdaki TÜM mükellefler (VKN uyuşmazlığı olanlar hariç). Klasörü olmayanın kaydı yalnız
        toplu Excel'e yazılır (kullanıcı kararı 17.12.2026). Döner: (firmalar, atlanan)."""
        firmalar, atlanan = [], []
        for t in self.tum:
            if vkn_engeli(t):
                atlanan.append((t.get("ad") or t["unvan"], vkn_engeli(t)))
                continue
            firmalar.append({"id": t["id"], "ad": t.get("ad") or unvan_sade(t["unvan"]), "klasor": t.get("klasor"), "vkn": t.get("vkn", ""),
                             "unvan": t["unvan"]})
        return firmalar, atlanan

    def _giris_cikis_toplu_baslat(self, komut=False, ay=None, yil=None):
        """'SGK işe giriş / çıkış indir': seçili dönemin bildirgeleri tüm mükellefler için (PDF + Excel firma klasörüne, toplu Excel _Genel'e)."""
        if not komut:
            if not self._kok_gerekli():
                return
            if self._toplu_mesgul():
                self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
                return
            if self.emk is not True and not self.gorunur:
                self._yaz("E-Mükellef girişi gerekli; giriş yaptıktan sonra yeniden basın.")
                self.giris_ac()
                return
            ay, yil = self._donem()
        firmalar, atlanan = self._giris_cikis_firmalari()
        if not firmalar:
            return "mükellef listesi boş"
        if not komut:
            klasorlu = sum(1 for x in firmalar if x["klasor"])
            genel = "\\".join(cikti.GIRIS_CIKIS_GENEL)
            metin = (f"{cikti.AYLAR[ay - 1]} {yil} döneminde (giriş/ayrılış tarihine göre) E-Mükellef'in işe giriş / işten çıkış listesi "
                     f"{len(firmalar)} mükellef için alınacak.\n\n• Klasörü tanımlı {klasorlu} firma: PDF'ler + aylık Excel → "
                     f"<Firma>\\Beyannameler\\MUHSGK\\<dönem>\\{cikti.GIRIS_CIKIS_KLASORU}\n• Tüm mükellefler: toplu Excel → "
                     f"{genel}\n\nSGK'ya yeni sorgu YAPILMAZ (E-Mükellef'in haftalık sorgusu kullanılır)."
                     + ("\n\nAtlanacak (VKN uyuşmazlığı): " + ", ".join(a for a, _ in atlanan[:10]) if atlanan else "") + "\n\nBaşlasın mı?")
            if not messagebox.askyesno("SGK işe giriş / çıkış", metin, parent=self.kok):
                return
            if self._toplu_mesgul():
                return
        self._alt_goster("gunluk")
        self.giris_cikis_atlanan = [f"{a} ({n})" for a, n in atlanan]
        self.isci.gonder("giris_cikis_toplu", firmalar=firmalar, ay=ay, yil=yil)
        self.beyan_kosu = True                      # ortak tek-görev kilidi (Durdur açık)
        self.beyan_sira = getattr(self.isci, "sira", None)
        self._dugme_guncelle()
        return None

    def _giris_cikis_sonucu(self, b):
        baslik_ = f"SGK işe giriş / çıkış — {b.get('donem', '')}"
        satirlar = [f"  • {x['ad']}: {x['giris']} giriş, {x['cikis']} çıkış (PDF {x.get('yeni', 0)} yeni, {x.get('ayni', 0)} vardı"
                    + (f", {x['indirilemedi']} İNDİRİLEMEDİ" if x.get("indirilemedi") else "") + ")" for x in b.get("firmalar") or []]
        metin = (b.get("mesaj") or "") + ("\n\n" + "\n".join(satirlar[:25]) + (f"\n  … ve {len(satirlar) - 25} firma daha" if len(satirlar) > 25 else "")
                                         if satirlar else "")
        if b.get("klasorsuz"):
            metin += "\n\nKlasörü tanımsız (yalnız toplu Excel'de): " + ", ".join(b["klasorsuz"][:15]) + (" …" if len(b["klasorsuz"]) > 15 else "")
        if b.get("durum") in ("veri", "kayit_yok"):
            if b.get("toplu_excel") and messagebox.askyesno(baslik_, metin + "\n\nToplu Excel açılsın mı?", parent=self.kok):
                self._ac(b["toplu_excel"])
            elif not b.get("toplu_excel"):
                messagebox.showinfo(baslik_, metin, parent=self.kok)
        else:
            messagebox.showwarning(baslik_, "Sorun var ya da eksik:\n" + metin, parent=self.kok)

    def _toplu_plan_sorgu(self, idler, secim, sor):
        """Toplu sorgu planı -> (plan, atlanan). sor=True: eksik klasör / Luca firması kullanıcıya sorulur (kalıcı kaydedilir);
        sor=False (komut): pencere açılmaz, klasörü olmayan firma atlanır, Luca firması olmayanda Luca sorguları çıkarılır."""
        luca_secili = any(secim.get(k) for k in LUCA_SORGULARI)
        onceki_secili = self.secili_id
        plan, atlanan, uyarildi = [], [], False
        for mid in idler:
            t = self._firma_kaydi(mid)
            if t is None:
                atlanan.append((str(mid), "firma listesinde yok"))
                continue
            ad = t.get("ad") or kisa_ad_oner(t["unvan"])
            if vkn_engeli(t):                       # yalnız bu firma durur; diğerleri sürer
                atlanan.append((ad, "VKN uyuşmazlığı: " + t["vkn_uyusmazligi"]))
                continue
            if not t.get("klasor"):
                t = self._klasor_tanimla(t) if sor else self._klasor_otomatik(t)
                if t is None:
                    atlanan.append((ad, (not sor and getattr(self, "klasor_red_nedeni", "")) or "klasör tanımlı değil"))
                    continue
                ad = t.get("ad") or ad
            s, notu = dict(secim), ""
            if luca_secili and not t.get("luca"):
                t2 = None
                if sor and self.luca_firmalar:
                    t2 = self._luca_firma_sor(t)
                elif sor and not uyarildi:
                    uyarildi = True
                    self._yaz("UYARI: Luca firma listesi alınamadı; Luca firması tanımsız firmalarda Luca sorguları çalıştırılmayacak.")
                if t2 is not None and t2.get("luca"):
                    t = t2
                else:
                    for k in LUCA_SORGULARI:
                        if k in s:
                            s[k] = False
                    notu = "Luca firması tanımsız: Luca sorguları yok"
            if luca_secili and not notu and luca_hesabi(t) == "ikinci" and self.luca2 is not True:
                for k in LUCA_SORGULARI:
                    if k in s:
                        s[k] = False
                notu = "Luca ikinci hesabına giriş yok: Luca sorguları yok"
            n = sum(1 for v in s.values() if v)
            if not n:
                atlanan.append((ad, "çalışacak sorgu kalmadı (" + (notu or "seçim yok") + ")"))
                continue
            plan.append({"id": t["id"], "ad": ad, "secim": s, "not": notu, "n": n, "luca": "" if notu else (t.get("luca") or ""),
                         "luca_hesap": luca_hesabi(t)})
        if sor and onceki_secili is not None and self._firma_kaydi(onceki_secili):
            self._firma_sec(onceki_secili)          # sorular seçimi değiştirmiş olabilir: eski seçime dön
        return plan, atlanan

    def _toplu_plan_beyan(self, hedefler, sor):
        """Toplu beyanname indirme planı; hedefler: [(E-Mükellef no, ay, yıl)] -> (plan, atlanan)."""
        onceki_secili = self.secili_id
        tek_donem = len({(a, y) for _, a, y in hedefler}) <= 1
        plan, atlanan = [], []
        for mid, ay, yil in hedefler:
            t = self._firma_kaydi(mid)
            if t is None:
                atlanan.append((str(mid), "firma listesinde yok"))
                continue
            ad = t.get("ad") or kisa_ad_oner(t["unvan"])
            if vkn_engeli(t):                       # yalnız bu firma durur; diğerleri sürer
                atlanan.append((ad, "VKN uyuşmazlığı: " + t["vkn_uyusmazligi"]))
                continue
            if not t.get("klasor"):
                t = self._klasor_tanimla(t) if sor else self._klasor_otomatik(t)
                if t is None:
                    atlanan.append((ad, (not sor and getattr(self, "klasor_red_nedeni", "")) or "klasör tanımlı değil"))
                    continue
                ad = t.get("ad") or ad
            plan.append({"id": t["id"], "ad": ad if tek_donem else f"{ad} ({cikti.AYLAR[ay - 1]} {yil})", "ay": ay, "yil": yil})
        if sor and onceki_secili is not None and self._firma_kaydi(onceki_secili):
            self._firma_sec(onceki_secili)
        return plan, atlanan

    def _toplu_calistir(self, tur, plan, atlanan, ay=None, yil=None, ayarlar_=None, baslik=None, komut=False, onsoz="", sessiz=False,
                        tam_liste=False):
        """tur: 'sorgu' | 'beyan' | 'gunluk' (günlük artımlı fatura çekme). sessiz: sonda pencere açılmaz (otomatik günlük çekim)."""
        baslik = baslik or {"sorgu": "Toplu sorgu", "beyan": "Toplu beyanname indirme", "gunluk": "Günlük fatura çekme"}[tur]
        self.toplu = {"tur": tur, "plan": plan, "i": 0, "ay": ay, "yil": yil, "ayar": ayarlar_ or {}, "sonuclar": [], "atlanan": list(atlanan),
                      "gorev_sira": None, "gorev_bitti": False, "bitis": None, "iptal": False, "durdu": "", "baslangic": time.time(),
                      "baslik": baslik, "komut": bool(komut), "onsoz": onsoz, "sessiz": bool(sessiz), "tam_liste": bool(tam_liste),
                      "gun": date.today().isoformat()}
        self._yaz(f"===== {baslik} başladı: {len(plan)} firma" + (f" · {cikti.AYLAR[ay - 1]} {yil}" if ay else "") + " =====")
        self._sik_ciz()
        self._toplu_sonraki()

    def _toplu_sonraki(self):
        tp = self.toplu
        if tp is None:
            return
        tp["gorev_bitti"], tp["gorev_sira"], tp["bitis"] = False, None, None
        if tp["iptal"] or tp["i"] >= len(tp["plan"]):
            self._toplu_bitir()
            return
        p = tp["plan"][tp["i"]]
        if tp["tur"] == "sorgu":
            emk_gerek = any(v for k, v in p["secim"].items() if k in EMK_SORGULARI)
            luca_gerek = any(p["secim"].get(k) for k in LUCA_SORGULARI)
        else:
            emk_gerek, luca_gerek = True, False
        if emk_gerek and self.emk is not True and not self.gorunur:
            tp["durdu"] = "E-Mükellef oturumu kapandı"
        elif luca_gerek and not self._luca_bagli(p.get("luca_hesap") or "ana"):
            tp["durdu"] = "Luca oturumu kapandı" + (" (ikinci hesap)" if p.get("luca_hesap") == "ikinci" else "")
        if tp["durdu"]:
            self._toplu_bitir()
            return
        t = self._firma_kaydi(p["id"])
        if t is None or not t.get("klasor"):
            tp["sonuclar"].append((p["ad"], "atlandı: firma kaydı ya da klasörü bulunamadı", None))
            tp["i"] += 1
            self._toplu_sonraki()
            return
        if tp["tur"] == "gunluk":                   # ekrandaki firma seçimi / sekme değişmez (kullanıcı başka firmada çalışıyor olabilir)
            self._yaz(f"----- {tp['baslik']} {tp['i'] + 1}/{len(tp['plan'])}: {p['ad']} -----")
            firma = {"ad": t["ad"], "klasor": t["klasor"], "emukellef_id": t["id"], "vkn": t.get("vkn", ""), "unvan": t.get("unvan", ""),
                     "luca_sirket_id": t.get("luca") or "", "luca_hesap": luca_hesabi(t)}
            self.isci.gonder("gunluk_cek", firma=firma)
            self.beyan_kosu = True                  # ortak tek-görev kilidi (Durdur açık)
            self.beyan_sira = getattr(self.isci, "sira", None)
            tp["gorev_sira"] = self.beyan_sira
            self._dugme_guncelle()
            return
        self._firma_sec(t["id"])                    # sonuçlar ekranda bu firmanın kutularında görünsün
        self._alt_goster("gunluk")
        self._yaz(f"----- {tp['baslik']} {tp['i'] + 1}/{len(tp['plan'])}: {p['ad']} -----")
        if tp["tur"] == "beyan":
            firma = {"ad": t["ad"], "klasor": t["klasor"], "emukellef_id": t["id"], "vkn": t.get("vkn", ""), "unvan": t.get("unvan", "")}
            self.isci.gonder("verilen_beyanname", firma=firma, ay=p["ay"], yil=p["yil"])
            self.beyan_kosu = True                  # ortak tek-görev kilidi (Durdur açık)
            self.beyan_sira = getattr(self.isci, "sira", None)
            tp["gorev_sira"] = self.beyan_sira
            self._dugme_guncelle()
            return
        ay, yil = tp["ay"], tp["yil"]
        firma = {"ad": t["ad"], "klasor": t["klasor"], "emukellef_id": t["id"], "vkn": t.get("vkn", ""), "unvan": t.get("unvan", ""),
                 "luca_sirket_id": t.get("luca") or p.get("luca") or "", "luca_hesap": luca_hesabi(t)}
        secim = dict(p["secim"])
        secim.update({"firma": firma, "ay": ay, "yil": yil, **tp["ayar"]})
        self.kosu_hedef = (t["id"], ay, yil)
        self.son_kosu_firma = t["id"]
        self._durumlari_sifirla()
        self.bitis = None
        self._kosu_basla()
        self.isci.gonder("baslat", secim=secim)
        tp["gorev_sira"] = getattr(self.isci, "sira", None)

    def _toplu_kaydet(self):
        tp = self.toplu
        if tp is None or tp["i"] >= len(tp["plan"]):
            return
        p, b = tp["plan"][tp["i"]], tp["bitis"]
        if not b:
            durum = "durduruldu" if tp["iptal"] else "sonuç üretmeden bitti (günlüğe bakın)"
        elif tp["tur"] == "beyan":
            if b.get("durum") == "veri":
                durum = f"{b.get('yeni', 0)} yeni kaydedildi, {b.get('ayni', 0)} zaten vardı"
            elif b.get("durum") == "kayit_yok":
                durum = "verilmiş beyanname yok"
            else:
                durum = "HATA: " + str(b.get("mesaj") or "bilinmeyen hata")[:150]
        elif tp["tur"] == "gunluk":
            durum = str(b.get("ozet") or ("tamam" if b.get("durum") == "tamam" else "HATA"))
        else:
            s = b.get("sayim") or {}
            durum = f"{s.get('veri', 0)} veri, {s.get('kayit_yok', 0)} kayıt yok"
            if s.get("hata"):
                durum += f", {s['hata']} HATA"
            if s.get("calistirilmadi"):
                durum += f", {s['calistirilmadi']} çalıştırılmadı"
            if b.get("acil"):
                durum += f", ACİL {len(b['acil'])}"
        if p.get("not"):                            # istenip plandan çıkarılan sorgular (Luca firması/girişi yok): sonuçta da görünsün
            durum += f" — EKSİK: {p['not']}"
        tp["sonuclar"].append((p["ad"], durum, b))
        tp["i"] += 1
        tp["gorev_bitti"] = True

    def _toplu_bitir(self):
        tp, self.toplu = self.toplu, None
        if tp is None:
            return
        self._sik_ciz()
        self._dugme_guncelle()
        self._pano_yenile()
        if tp["tur"] in ("beyan", "gunluk"):
            self._onceki_yenile(gecikme=300)        # inen beyannameler / faturalar dönem notuna yansısın

        def sorunlu_mu(b):
            if b is None:
                return True
            if tp["tur"] == "gunluk":
                return b.get("durum") != "tamam"
            return b.get("durum") == "hata" if tp["tur"] == "beyan" else bool(b.get("eksik") or b.get("acil"))
        kalan = tp["plan"][tp["i"]:]
        neden = (tp["durdu"] or ("durduruldu" if tp["iptal"] else "çalıştırılmadı")) if kalan else ""
        s = int(time.time() - tp["baslangic"])
        satirlar = [f"• {ad}: {durum}" for ad, durum, _ in tp["sonuclar"]]
        if kalan:
            satirlar.append(f"\nYapılmayan {len(kalan)} firma ({neden}): " + ", ".join(p_["ad"] for p_ in kalan))
        if tp["atlanan"]:
            satirlar.append("\nAtlanan: " + ", ".join(f"{a} ({n})" for a, n in tp["atlanan"]))
        # atlanan firma (klasör/eşleme yok vb.) da eksiktir: komut çıkış kodu başarılı dönmesin (liste ayrıca "Atlanan"da yazılır)
        # istenen Luca sorguları plandan çıkarılmış firma ("not") da eksiktir
        eksik = (sum(1 for (_, _, b), p_ in zip(tp["sonuclar"], tp["plan"]) if sorunlu_mu(b) or p_.get("not"))
                 + len(kalan) + len(tp["atlanan"]))
        donem = f" — {cikti.AYLAR[tp['ay'] - 1]} {tp['yil']}" if tp["ay"] else ""
        baslik_ = f"{tp['baslik']}{donem} ({len(tp['sonuclar'])} firma, {s // 60:02d}:{s % 60:02d})"
        self._yaz(f"===== {baslik_} =====")
        for x in satirlar:
            self._yaz(x.strip())
        if tp["tur"] == "gunluk":
            self._gunluk_bitti(tp, kalan, eksik)
        if tp["komut"]:
            self._komut_kapat("bitti", toplu={"baslik": tp["baslik"], "firmalar": [{"ad": a, "durum": d} for a, d, _ in tp["sonuclar"]],
                                              "kalan": [p_["ad"] for p_ in kalan], "atlanan": [f"{a} ({n})" for a, n in tp["atlanan"]]},
                              bitis={"durdu": neden or None, "eksik": eksik})
            return
        if tp.get("sessiz"):                        # otomatik günlük çekim: pencere açılmaz (sonuç günlükte ve etikette)
            return
        metin = ((tp["onsoz"].strip() + "\n\n") if tp["onsoz"] else "") + "\n".join(satirlar)
        metin += "\n\nAyrıntı günlükte" + (" ve her firmanın kendi Kontrol Özeti'nde." if tp["tur"] == "sorgu" else ".")
        if tp["durdu"]:
            metin += f"\n\n{tp['durdu']}: giriş yapıp yeniden deneyin (tamamlanan firmaların sonuçları korunur)."
        self.kok.after(60, lambda: (messagebox.showwarning if eksik else messagebox.showinfo)(baslik_, metin, parent=self.kok))

    # ---- komut kanalından toplu işler (komut.py toplu / indir / aktar): pencere açılmaz, sonuç durum.json'a yazılır
    def _komut_kapat(self, durum, neden=None, **ek):
        k = self.komut or {}
        k.update({"durum": durum, "bitis_saati": datetime.now().strftime("%d.%m.%Y %H:%M:%S")}, **ek)
        if neden:
            k["neden"] = neden
        self.komut = k
        self.komut_sira = None
        self._komut_gecmise_yaz()
        self._yaz(f"Komut tamamlandı ({k.get('id')}): {durum}" + (f" — {neden}" if neden else ""))
        self._durum_dosyasi_yaz(zorla=True)

    def _komut_toplu(self, istek, kid, simdi, reddet):
        tur = istek.get("tur")
        if tur in ("toplu", "indir"):
            ay, yil = istek.get("ay"), istek.get("yil")
            if not (isinstance(ay, int) and isinstance(yil, int) and 1 <= ay <= 12 and 2020 <= yil <= 2100):
                return reddet("dönem geçersiz")
            f = istek.get("firmalar")
            if f in (None, "sik"):
                idler, kaynak = self._sik_idler(), "sık kullanılan firmalar"
            elif isinstance(f, list) and f and all(isinstance(i, int) and not isinstance(i, bool) for i in f):
                idler, kaynak = list(dict.fromkeys(f)), "verilen firmalar"
            else:
                return reddet("firma listesi geçersiz")
            if not idler:
                return reddet("sık kullanılan firma listesi boş (kullanıcı programda 'Sık kullanılanlar > Düzenle' ile kaydeder)")
            donem = f"{cikti.AYLAR[ay - 1]} {yil}"
            if tur == "toplu":
                gecerli = [k for k, _ in SORGULAR]
                sorgular = istek.get("sorgular")
                if not isinstance(sorgular, list) or not sorgular or any(k not in gecerli for k in sorgular):
                    return reddet("sorgu listesi boş ya da bilinmeyen sorgu içeriyor (komut.py sorgular)")
                if any(k in EMK_SORGULARI for k in sorgular) and self.emk is not True:
                    return reddet("E-Mükellef girişi yok; girişi kullanıcı programda yapmalı")
                if any(k in LUCA_SORGULARI for k in sorgular) and self.luca is not True:
                    return reddet("Luca girişi yok; kullanıcı programda 'Luca girişi' ile tarayıcıdan giriş yapmalı (ya da Luca sorgularını çıkarın)")
                plan, atlanan = self._toplu_plan_sorgu(idler, {k: k in sorgular for k in self.secim}, sor=False)
                if not plan:
                    return reddet("sorgulanacak firma kalmadı: " + "; ".join(f"{a} ({n})" for a, n in atlanan)[:300])
                self.komut = {"id": kid, "durum": "calisiyor", "tur": "toplu", "firma": f"{len(plan)} firma ({kaynak})", "donem": donem,
                              "istenen": [k for k in gecerli if k in sorgular], "baslangic": simdi}
                self._yaz(f"Komut alındı (komut.py): toplu sorgu — {len(plan)} firma — {donem} — {', '.join(self.komut['istenen'])}")
                self._toplu_calistir("sorgu", plan, atlanan, ay, yil, {"earsiv_gib": istek.get("earsiv_gib", True) is not False,
                                                                       "pdf": istek.get("pdf") is True,
                                                                       "ae_getir": istek.get("ae_getir", True) is not False}, komut=True)
            else:
                if self.emk is not True:
                    return reddet("E-Mükellef girişi yok; girişi kullanıcı programda yapmalı")
                plan, atlanan = self._toplu_plan_beyan([(i, ay, yil) for i in idler], sor=False)
                if not plan:
                    return reddet("indirilecek firma kalmadı: " + "; ".join(f"{a} ({n})" for a, n in atlanan)[:300])
                self.komut = {"id": kid, "durum": "calisiyor", "tur": "indir", "firma": f"{len(plan)} firma ({kaynak})", "donem": donem,
                              "baslangic": simdi}
                self._yaz(f"Komut alındı (komut.py): toplu beyanname indirme — {len(plan)} firma — {donem}")
                self._toplu_calistir("beyan", plan, atlanan, ay, yil, komut=True)
        elif tur == "aktar":
            try:
                bas, bit = (datetime.strptime(str(istek.get(a) or ""), "%d.%m.%Y").date() for a in ("tarih_bas", "tarih_bit"))
            except ValueError:
                return reddet("tarih geçersiz (gg.aa.yyyy)")
            if bas > bit or bit > date.today() or (bit - bas).days > 92:
                return reddet("tarih aralığı geçersiz (en çok 3 ay; bitiş bugünden ileri olamaz)")
            yukle = istek.get("yukle") is True                  # varsayılan: yalnız listeleme (yükleme açıkça istenmeli)
            indir = yukle and istek.get("indir", True) is not False
            if indir and self.emk is not True:
                return reddet("E-Mükellef girişi yok: aktarılan beyannameler indirilemez (kullanıcı giriş yapmalı ya da --indir-yok ile verin)")
            aralik = f"{bas:%d.%m.%Y} – {bit:%d.%m.%Y}"
            self.komut = {"id": kid, "durum": "calisiyor", "tur": "aktar", "firma": "tüm firmalar (E-Mükellef masaüstü programı)",
                          "donem": aralik, "yukle": yukle, "baslangic": simdi}
            self._yaz(f"Komut alındı (komut.py): GİB'den E-Mükellef'e aktarma — {aralik} — " + ("YÜKLEME" if yukle else "yalnız listeleme")
                      + (" + aktarılanları indir" if indir else ""))
            self._aktar_gonder({"tarih_bas": f"{bas:%d.%m.%Y}", "tarih_bit": f"{bit:%d.%m.%Y}", "sgk": istek.get("sgk", True) is not False,
                                "yalniz_listele": not yukle}, indir=indir, komut=True)
        elif tur == "fatura_cek":                   # Claude: günlük artımlı fatura çekme (komut.py fatura-cek)
            f = istek.get("firmalar")
            if f in (None, "sik"):
                idler, kaynak = None, "sık kullanılan firmalar"
            elif isinstance(f, list) and f and all(isinstance(i, int) and not isinstance(i, bool) for i in f):
                idler, kaynak = list(dict.fromkeys(f)), f"{len(set(f))} firma"
            else:
                return reddet("firma listesi geçersiz")
            if self.emk is not True:
                return reddet("E-Mükellef girişi yok; girişi kullanıcı programda yapmalı")
            self.komut = {"id": kid, "durum": "calisiyor", "tur": "fatura_cek", "firma": kaynak, "donem": "son çekilen günden bugüne",
                          "baslangic": simdi}
            self._yaz(f"Komut alındı (komut.py): günlük artımlı fatura çekme — {kaynak}")
            neden = self._gunluk_cekim_baslat(komut=True, idler=idler)
            if neden:
                self.komut = None
                return reddet(neden)
        elif tur == "giris_cikis":                  # Claude: SGK işe giriş / çıkış bildirgeleri, tüm mükellefler (komut.py giris-cikis)
            ay, yil = istek.get("ay"), istek.get("yil")
            if not (isinstance(ay, int) and isinstance(yil, int) and 1 <= ay <= 12 and 2020 <= yil <= 2100):
                return reddet("dönem geçersiz")
            if self.emk is not True:
                return reddet("E-Mükellef girişi yok; girişi kullanıcı programda yapmalı")
            donem = f"{cikti.AYLAR[ay - 1]} {yil}"
            self.komut = {"id": kid, "durum": "calisiyor", "tur": "giris_cikis", "firma": "tüm mükellefler", "donem": donem, "baslangic": simdi}
            self._yaz(f"Komut alındı (komut.py): SGK işe giriş / çıkış indirme — tüm mükellefler — {donem}")
            neden = self._giris_cikis_toplu_baslat(komut=True, ay=ay, yil=yil)
            if neden:
                self.komut = None
                return reddet(neden)
        elif tur == "luca_iptal":                   # Claude: bekleyen/çalışan Luca işlerini iptal (hedef yoksa hepsi)
            hedef = istek.get("hedef") or None
            silinen = []
            for k_, i_ in list(self.luca_havuz.bekleyen):
                if hedef in (None, k_):
                    self.luca_havuz.bekleyen.remove((k_, i_))
                    self.luca_komutlar.pop(k_, None)
                    silinen.append(k_)
            for x_ in list(self.luca_ana_bekleyen):
                k_ = str(x_.get("id") or "")
                if hedef in (None, k_):
                    self.luca_ana_bekleyen.remove(x_)
                    self.luca_komutlar.pop(k_, None)
                    silinen.append(k_)
            durdurulan = [k_ for k_ in self.luca_havuz.calisan if hedef in (None, k_)]
            self.luca_havuz.iptal(hedef)
            neden = f"bekleyen silindi: {', '.join(silinen) or '-'}; durdurma istendi: {', '.join(durdurulan) or '-'}"
            self.komut = {"id": kid, "durum": "bitti", "tur": "luca_iptal", "firma": "—", "donem": "—", "baslangic": simdi,
                          "bitis_saati": simdi, "neden": neden}
            self._komut_gecmise_yaz()
            self._yaz(f"Komut alındı (komut.py): Luca işleri iptal — {neden}")
            self._durum_dosyasi_yaz(zorla=True)
        elif tur == "yeniden":                      # Claude: programı kapatıp açtırma (komut.py yeniden açar; girişler otomatik)
            mesgul = []
            if self._toplu_mesgul():
                mesgul.append("bir sorgu/indirme sürüyor")
            if self.luca_komutlar or self.luca_ana_bekleyen:
                mesgul.append(f"{len(self.luca_komutlar) + len(self.luca_ana_bekleyen)} Luca işi çalışıyor/bekliyor")
            if self.luca_havuz.yazma_suruyor():
                mesgul.append("Luca'ya yazma sürüyor")
            if mesgul:
                return reddet("program meşgul, yeniden başlatılmadı: " + "; ".join(mesgul))
            self.komut = {"id": kid, "durum": "bitti", "tur": "yeniden", "firma": "—", "donem": "—", "baslangic": simdi, "bitis_saati": simdi}
            self._komut_gecmise_yaz()
            self._yaz("Komut alındı (komut.py): program yeniden başlatılıyor (kapanıyor; komut.py yeniden açacak).")
            self._durum_dosyasi_yaz(zorla=True)
            self.kok.after(1500, self._kapat)
        elif tur == "luca":                         # Claude'un Luca işi (luca_islem.py): programın (ana) Luca oturumunda
            d_ = self._luca_istek_dogrula(istek, kid)
            if isinstance(d_, str):
                return reddet(d_)
            is_, etiket, donem = d_
            if not self._luca_bagli(is_.get("hesap") or "ana"):
                return reddet("Luca ikinci hesabına giriş yok; kullanıcı programda ikinci hesaba girmeli (Ayarlar > Luca ikinci hesap girişi)"
                              if is_.get("hesap") == "ikinci" else "Luca girişi yok; kullanıcı programda 'Luca girişi' ile giriş yapmalı")
            islem = is_["islem"]
            self.komut = {"id": kid, "durum": "calisiyor", "tur": "luca", "firma": etiket, "donem": donem, "islem": islem,
                          "yazma": is_["yazma"], "baslangic": simdi, "sirket_id": is_.get("sirket_id")}
            self._yaz(f"Komut alındı (komut.py): Luca {islem}{' (YAZMA)' if is_['yazma'] else ''} — {etiket} {donem}"
                      + (f" — {str(istek.get('aciklama'))[:120]}" if istek.get("aciklama") else ""))
            self.isci.gonder("luca_islem", istek=is_)
            self.komut_sira = getattr(self.isci, "sira", None)
        else:
            return reddet(f"bilinmeyen komut türü: {str(tur)[:30]}")
        self._durum_dosyasi_yaz(zorla=True)

    # ---- Claude'un Luca işleri: istek doğrulama (ana oturum ve paralel havuz ortak) ve paralel kanal (luca_havuz.py)
    def _luca_istek_dogrula(self, istek, kid):
        """-> (luca_islem isteği, firma etiketi, dönem metni) ya da red nedeni (str)."""
        islem = istek.get("islem")
        if islem not in luca_islem.ISLEMLER:
            return "bilinmeyen Luca işlemi"
        if islem == "gcb" and (istek.get("yazma") is True or istek.get("robot")):
            return "gcb (GİB ihracat beyannamesi sorgusu) yalnız okuma kipinde, robotsuz çalışır"
        if istek.get("yazma") is True and not ayar.ayarlari_oku().get("luca_yazma"):
            return "Luca yazma izni kapalı (programda Ayarlar > 'Luca yazma izni (Claude)')"
        if istek.get("robot") not in (None, "sgk", "gib530"):
            return ("robot yalnız 'sgk' ya da 'gib530' (e-Arşiv faturası görüntüle/indir) olabilir "
                    "(Luca'nın diğer GİB robot işleri kullanılmaz; kullanıcı kararları 11.12.2026, 21.12.2026)")
        if istek.get("robot") and not sistem.WINDOWS:
            return sistem.yalniz_windows("LucaProxy robotu")
        if istek.get("robot") == "sgk" and istek.get("yazma") is not True:
            return "robot (LucaProxy) SGK işi yalnız yazma kipinde"
        if istek.get("robot") == "gib530" and (istek.get("yazma") is True or islem not in ("js", "ekran")):
            return "gib530 robotu yalnız okuma kipinde js/ekran işinde (e-Arşiv faturası görüntüle/indir)"
        is_ = {k: istek.get(k) for k in ("id", "islem", "cerceve", "ac", "kod", "dosya", "param", "sayfa", "ekran", "bekle", "ad",
                                         "diyalog", "aciklama", "robot")}
        is_["id"], is_["yazma"] = kid, istek.get("yazma") is True
        is_["hesap"] = "ikinci" if istek.get("hesap") == "ikinci" else "ana"      # durum işi için; firma işinde firmadan alınır
        etiket, donem = "Luca'da açık firma", ""
        if islem != "durum":
            f = istek.get("firma")
            adaylar = [x for x in self.tum if isinstance(f, int) and not isinstance(f, bool) and x["id"] == f]
            if len(adaylar) != 1:
                return "firma bulunamadı"
            firma = adaylar[0]
            if vkn_engeli(firma):
                return vkn_engeli(firma)
            if not firma.get("luca"):
                return "bu firma için Luca firması tanımlı değil (kullanıcı programda Luca sorgusuyla bir kez Başlat'a basarak tanımlar)"
            ay, yil = istek.get("ay"), istek.get("yil")
            if not (isinstance(ay, int) and isinstance(yil, int) and 1 <= ay <= 12 and 2020 <= yil <= 2100):
                return "dönem geçersiz"
            is_.update({"sirket_id": str(firma["luca"]), "ay": ay, "yil": yil, "hesap": luca_hesabi(firma)})
            if islem == "gcb":                      # GİB girişi: doğru firmanın bilgisiyle (VKN karşılaştırması) ve pencere başlığı
                is_.update({"firma_ad": firma.get("ad") or "", "vkn": vkn_sade(firma.get("vkn")),
                            "yalniz_bilgi": istek.get("yalniz_bilgi") is True})
            etiket, donem = firma.get("ad") or str(f), f"{cikti.AYLAR[ay - 1]} {yil}"
        if is_["hesap"] == "ikinci" and is_.get("robot"):        # yazma/js/betik açık (kullanıcı kararı 18.12.2026); robot kapalı
            return "ikinci Luca hesabında robot (LucaProxy) kapalı"
        if is_["hesap"] == "ikinci":
            etiket += " (Luca 2. hesap)"
        return is_, etiket, donem

    def _luca_komut_bak(self):
        """komut.py luca isteklerini (KOMUT_LUCA_KLASORU/<kid>.json) program meşgulken de alır; dosya yeniden adlandırılarak sahiplenilir
        (istemcinin geri çekmesiyle yarışmasın)."""
        try:
            for p in sorted(KOMUT_LUCA_KLASORU.glob("*.json"), key=self._luca_dosya_sirasi)[:10]:      # geliş sırasıyla
                alinan = p.with_suffix(".alindi")
                try:
                    sistem.guvenli_tasi(p, alinan)
                except OSError:
                    continue
                try:
                    istek = json.loads(alinan.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    istek = None
                finally:
                    try:
                        alinan.unlink()
                    except OSError:
                        pass
                self._luca_istek_al(istek)
        except Exception as e:
            try:
                self._yaz(f"UYARI: Luca komutu alınamadı: {type(e).__name__}: {str(e)[:150]}")
            except Exception:
                pass
        finally:
            self.kok.after(300, self._luca_komut_bak)

    @staticmethod
    def _luca_dosya_sirasi(p):
        try:
            return p.stat().st_mtime_ns, p.name
        except OSError:
            return 0, p.name

    def _luca_istek_al(self, istek):
        kid = re.sub(r"[^0-9A-Za-z_-]", "", str(istek.get("id") or ""))[:40] if isinstance(istek, dict) else ""
        if not kid:
            self._yaz("Luca komutu reddedildi: istek dosyası okunamadı")
            return
        istek["id"] = kid
        if kid in self.luca_komutlar or kid in self.luca_gecmis or kid in self.komut_gecmis or (self.komut or {}).get("id") == kid                 or any(x.get("id") == kid for x in self.luca_ana_bekleyen):
            self._yaz(f"Luca komutu yok sayıldı: {kid} zaten alınmış (aynı istek ikinci kez çalıştırılmaz)")
            return
        simdi = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        self.luca_ham[kid] = istek
        self.luca_komutlar[kid] = {"id": kid, "durum": "bekliyor", "tur": "luca", "islem": istek.get("islem"),
                                   "yazma": istek.get("yazma") is True, "baslangic": simdi, "kanal": "paralel"}
        if istek.get("tur") != "luca":
            return self._luca_komut_geri(kid, "reddedildi", neden="bu kanal yalnız Luca işleri içindir")
        if istek.get("islem") == "durum" or istek.get("oturum") == "ana":
            return self._luca_ana_kuyruga(kid, None, "ana oturum istendi" if istek.get("oturum") == "ana" else "durum ana oturuma bakar")
        d_ = self._luca_istek_dogrula(istek, kid)
        if isinstance(d_, str):
            return self._luca_komut_geri(kid, "reddedildi", neden=d_)
        is_, etiket, donem = d_
        self.luca_komutlar[kid].update({"firma": etiket, "donem": donem})
        if is_.get("hesap") == "ikinci":            # havuz yalnız ana hesapta (otomatik giriş); ikinci hesap ana işçinin yan oturumunda
            return self._luca_ana_kuyruga(kid, None, "ikinci Luca hesabı ana işçide çalışır")
        self._yaz(f"Komut alındı (komut.py, paralel): Luca {is_['islem']}{' (YAZMA)' if is_['yazma'] else ''} — {etiket} {donem}"
                  + (f" — {str(istek.get('aciklama'))[:120]}" if istek.get("aciklama") else ""))
        red = self.luca_havuz.ekle(kid, is_)
        if red:
            self._luca_komut_geri(kid, "reddedildi", neden=red)

    def _luca_komut_geri(self, kid, durum, neden=None, **ek):
        """Havuzdan gelen durum: kaydı günceller, bitince geçmişe alır; durum.json hemen yazılır."""
        k = self.luca_komutlar.get(kid) or self.luca_gecmis.get(kid) or {"id": kid, "tur": "luca", "kanal": "paralel"}
        k.update({"durum": durum}, **ek)
        k.pop("neden", None)                        # eski ara not ("sırada" gibi) sonuçta kalmasın
        if neden:
            k["neden"] = neden
        if durum in ("bitti", "hata", "reddedildi"):
            k["bitis_saati"] = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
            self.luca_komutlar.pop(kid, None)
            self.luca_ham.pop(kid, None)
            self.luca_gecmis[kid] = k
            for eski in list(self.luca_gecmis)[:-30]:
                del self.luca_gecmis[eski]
            self._yaz(f"Luca komutu tamamlandı ({kid}" + (f", oturum {k['isci']}" if k.get("isci") else "") + f"): {durum}"
                      + (f" — {str(neden)[:200]}" if neden else ""))
        else:
            self.luca_komutlar[kid] = k
        self._durum_goster_luca()
        self._durum_dosyasi_yaz(zorla=True)

    def _luca_ana_kuyruga(self, kid, _is, neden):
        """Paralel oturumda başlamamış isteği eski yola devreder: program boşalınca ana Luca oturumunda çalışır."""
        ham = self.luca_ham.get(kid)
        if ham is None:
            return self._luca_komut_geri(kid, "reddedildi", neden="istek kaydı bulunamadı")
        self.luca_ana_bekleyen.append(ham)
        self._luca_komut_geri(kid, "bekliyor", neden=f"ana Luca oturumunda, program boşalınca ({neden})")

    def _luca_ham_sirket(self, istek):
        t = next((x for x in self.tum if x["id"] == istek.get("firma")), None)
        return str(t["luca"]) if t and t.get("luca") else None

    def _ana_luca_sirketleri(self):
        """Havuzun o an iş vermeyeceği Luca şirketleri: ana işçinin çalıştığı firma, ana oturumda süren Luca komutunun firması ve
        ana oturuma devredilip sırada bekleyen işlerin firmaları (aynı firmanın sonraki işi öne geçmesin)."""
        s = {self._luca_ham_sirket(x) for x in self.luca_ana_bekleyen}
        k = self.komut or {}
        if k.get("tur") == "luca" and k.get("durum") == "calisiyor" and k.get("sirket_id"):
            s.add(str(k["sirket_id"]))
        if self.calisiyor and (self.kosu or self.toplu) and self.son_kosu_firma:
            t = next((x for x in self.tum if x["id"] == self.son_kosu_firma), None)
            if t and t.get("luca"):
                s.add(str(t["luca"]))
        s.discard(None)
        return s

    def _luca_havuz_yazisi(self):
        h = getattr(self, "luca_havuz", None)
        if h is None:
            return ""
        calisan, bekleyen = len(h.calisan), len(h.bekleyen) + len(self.luca_ana_bekleyen)
        if not (calisan or bekleyen):
            return ""
        return f"  ·  Claude: {calisan} çalışıyor" + (f", {bekleyen} bekliyor" if bekleyen else "")

    def _luca_durum_metni(self):
        metin = ("Luca: bağlı" if self.luca is True else "Luca: giriş yapılmadı")
        if self.luca2 is True:
            metin += "  ·  2. hesap: bağlı"
        elif self.luca_firmalar2 or luca_kasasi.tanimli("ikinci") or any(t.get("luca_hesap") == "ikinci" for t in getattr(self, "tum", [])):
            metin += "  ·  2. hesap: giriş yok"
        return metin + self._luca_havuz_yazisi()

    def _durum_goster_luca(self):
        try:
            self.luca_yazi.configure(text=self._luca_durum_metni())
        except (AttributeError, tk.TclError):
            pass

    def _klasor_tanimla(self, t):
        """Firma klasörü tanımlı değilse sorar ve kaydeder; güncel firma kaydını (vazgeçilirse None) döner."""
        p = KlasorPenceresi(self.kok, t)
        self.kok.wait_window(p)
        if not p.sonuc:
            return None
        try:
            neden = klasor_cakismasi(t, p.sonuc["klasor"], eslesme_oku()[0].get("firmalar", []), [], [])
            if neden:                               # elle seçim kullanıcının kararıdır: engellenmez, günlüğe uyarı düşer
                self._yaz(f"UYARI: {neden}. Aynı klasörde iki firmanın sonuçları ayrı tutulur (E-Mükellef no / VKN ile).")
            self._eslesme_kaydet(t, p.sonuc["ad"], p.sonuc["klasor"])
        except (RuntimeError, OSError) as e:
            self._yaz(f"HATA: firma klasörü eşlemesi kaydedilemedi: {e}")
            messagebox.showerror("Firma klasörü", f"Eşleme kaydedilemedi:\n{e}", parent=self.kok)
            return None
        self._yaz(f"Firma klasörü tanımlandı: {t['unvan']} -> {p.sonuc['klasor']} (kısa ad: {p.sonuc['ad']})")
        secili = t["id"]
        self._listeyi_kur()
        self.secili_id = secili
        self._suz()
        self._firma_goster()
        return self._secili()

    def _klasor_otomatik(self, t):
        """Komut (pencere açılamaz): klasörü tanımsız firmayı Firmalar altındaki MEVCUT klasörle unvandan eşler ve kaydeder.
        Yeni klasör açmaz; uyan klasör yoksa ya da kayıt klasörüne erişilemiyorsa None.
        Çakışmada (klasör başka VKN'li firmaya tanımlı / aynı klasöre birden çok eşlenmemiş aday; bkz. klasor_cakismasi) atama
        yapılmaz: yalnız bu firma durur, neden self.klasor_red_nedeni'nde kalır (çağıran komut yanıtına / atlanan listesine yazar)."""
        self.klasor_red_nedeni = ""
        if t.get("klasor"):
            return t
        if not self._kok_var():
            return None
        if vkn_engeli(t):
            self.klasor_red_nedeni = vkn_engeli(t)
            return None
        klasorler = mevcut_klasorler()
        k = otomatik_klasor(t, klasorler)
        if not k:
            return None
        kayitlar, hata = eslesme_oku()
        neden = "" if hata else klasor_cakismasi(t, k, kayitlar.get("firmalar", []), getattr(self, "tum", None) or [], klasorler)
        if neden:
            self.klasor_red_nedeni = ("otomatik klasör eşlemesi yapılmadı: " + neden
                                      + "; kullanıcı programda firmayı seçip klasörünü bir kez elle tanımlamalı")
            self._yaz(f"UYARI: {unvan_sade(t['unvan'])} — {self.klasor_red_nedeni}.")
            return None
        ad = t.get("ad") or kisa_ad_oner(t["unvan"])
        try:
            self._eslesme_kaydet(t, ad, k)
        except (RuntimeError, OSError) as e:
            self._yaz(f"HATA: firma klasörü eşlemesi kaydedilemedi: {e}")
            return None
        self._yaz(f"Firma klasörü otomatik tanımlandı (komut): {t['unvan']} -> {k} (kısa ad: {ad})")
        secili = self.secili_id
        self._listeyi_kur()
        self.secili_id = secili
        self._suz()
        yeni = self._firma_kaydi(t["id"])
        return yeni if yeni and yeni.get("klasor") else None

    def _verilen_indir(self):
        """Seçili firma + dönemin VERİLMİŞ beyannamelerini (KDV1, KDV2, MUHSGK; beyanname + tahakkuk) indirir. Başka sorgu çalışmaz."""
        if not self._kok_gerekli():
            return
        t = self._secili()
        if not t:
            messagebox.showwarning("Firma seçin", "Önce listeden firma seçin.", parent=self.kok)
            return
        if self.calisiyor or self.kosu or self.beyan_kosu:
            self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
            return
        if vkn_engeli(t):
            self._yaz("HATA: " + vkn_engeli(t) + ".")
            messagebox.showerror("VKN uyuşmazlığı", vkn_engeli(t) + ".", parent=self.kok)
            return
        if self.emk is not True and not self.gorunur:
            self._yaz("E-Mükellef girişi gerekli; giriş yaptıktan sonra 'Verilen beyannameyi indir'e yeniden basın.")
            self.giris_ac()
            return
        if not t.get("klasor"):
            t = self._klasor_tanimla(t)
            if t is None:
                return
        ay, yil = self._donem()
        firma = {"ad": t["ad"], "klasor": t["klasor"], "emukellef_id": t["id"], "vkn": t.get("vkn", ""), "unvan": t.get("unvan", "")}
        self._alt_goster("gunluk")
        self.isci.gonder("verilen_beyanname", firma=firma, ay=ay, yil=yil)
        self.beyan_kosu = True                      # hemen kilitle: işçinin 'calisiyor' olayı gelene kadar Başlat'a basılamasın
        self.beyan_sira = getattr(self.isci, "sira", None)
        self._dugme_guncelle()                      # Başlat -> Durdur (indirme durdurulabilir)

    def _firma_bilgi_guncelle(self):
        """Pano: seçili firmanın bilgilerini E-Mükellef'te GİB'den sorgulatıp firma klasörüne (Kimlik\\Firma Bilgileri.md) yazar."""
        if not self._kok_gerekli():
            return
        t = self._secili()
        if not t:
            return
        if self.calisiyor or self.kosu or self.beyan_kosu or self.toplu:
            self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
            return
        if vkn_engeli(t):                           # eşleme başka mükellefe ait olabilir: eski firmanın klasörüne yazılmaz
            self._yaz("HATA: " + vkn_engeli(t) + ".")
            messagebox.showerror("VKN uyuşmazlığı", vkn_engeli(t) + ".", parent=self.kok)
            return
        if self.emk is not True and not self.gorunur:
            self._yaz("E-Mükellef girişi gerekli; giriş yaptıktan sonra yeniden deneyin.")
            self.giris_ac()
            return
        if not t.get("klasor"):
            t = self._klasor_tanimla(t)
            if t is None:
                return
        firma = {"ad": t["ad"], "klasor": t["klasor"], "emukellef_id": t["id"], "vkn": t.get("vkn", ""), "unvan": t.get("unvan", "")}
        self.isci.gonder("firma_bilgi", firma=firma)
        self.beyan_kosu = True                      # görev bitene kadar başka işlem başlamasın (Durdur yalnız sırayı keser)
        self.beyan_sira = getattr(self.isci, "sira", None)
        self._dugme_guncelle()

    def _gib_aktar(self):
        """GİB'de verilmiş, E-Mükellef sitesine henüz yüklenmemiş beyanname / tahakkukları E-Mükellef masaüstü programıyla aktarır.
        Firma seçimine bağlı değildir: aralıktaki TÜM firmaların yüklenmemiş evrakları (programın kendi işaretlediği) aktarılır.
        İsteğe bağlı (varsayılan açık): yüklendiği doğrulanan KDV1/KDV2/MUHSGK beyannameleri sonra firma klasörlerine indirilir
        ve Beyanname Takip paneli güncellenir (kullanıcı isteği 26.11.2026)."""
        if self._toplu_mesgul():
            self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
            return
        p = AktarPenceresi(self.kok)
        self.kok.wait_window(p)
        if not p.sonuc:
            return
        if self._toplu_mesgul():                    # pencere açıkken başka iş başlamış olabilir
            self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
            return
        prm = dict(p.sonuc)
        indir = prm.pop("indir", False) and not prm.get("yalniz_listele")
        self._aktar_gonder(prm, indir=indir, komut=False)

    def _aktar_gonder(self, parametre, indir, komut):
        self._alt_goster("gunluk")
        self.isci.gonder("emk_aktar", **parametre)
        self.beyan_kosu = True                      # ortak tek-görev kilidi (Başlat kilitli, Durdur açık)
        self.beyan_sira = getattr(self.isci, "sira", None)
        self.aktar_ayar = {"indir": bool(indir), "komut": bool(komut), "sira": self.beyan_sira}
        self.aktar_bekleyen = None
        self._dugme_guncelle()

    def _aktar_hedefleri(self, b):
        """Yüklendiği programın ekranında doğrulanan KDV1/KDV2/MUHSGK evrakları -> ([(E-Mükellef no, ay, yıl)], [(evrak, neden)]).
        Firma yalnız tekil VKN/TCKN eşleşmesiyle bulunur (ünvanla tahmin edilmez); dönemin son ayı alınır."""
        vkn_firma = {}
        for t in self.tum:
            v = re.sub(r"\D", "", str(t.get("vkn") or ""))
            if len(v) in (10, 11):
                vkn_firma.setdefault(v, []).append(t)
        yuklenen = []
        for m in b.get("yuklenen") or []:
            if "Beyanname Bilgisayara İndi ve Web Sitesine Yüklendi" in m:
                p_ = [x.strip() for x in m.split("—")]
                if len(p_) >= 3:
                    yuklenen.append((norm(p_[0]), p_[1], p_[2]))
        hedef, atlanan = [], []
        for e in b.get("evrak_ayrinti") or []:
            tur = str(e.get("tur") or "").strip()
            if not re.fullmatch(r"KDV ?[12]|MUHSGK", tur.upper()):
                continue
            donem = str(e.get("donem") or "").strip()
            etiket = f"{str(e.get('unvan') or '')[:32]} {tur} {donem}"
            u = norm(str(e.get("unvan") or "").rstrip("…").rstrip(".").strip())
            if not (u and donem and any(t_ == tur and d_.startswith(donem) and un.startswith(u) for un, t_, d_ in yuklenen)):
                atlanan.append((etiket, "yüklendiği doğrulanamadı"))
                continue
            m = re.search(r"(\d{1,2})/(\d{4})$", donem)
            if not m or not 1 <= int(m.group(1)) <= 12:
                atlanan.append((etiket, "dönem okunamadı"))
                continue
            f = vkn_firma.get(re.sub(r"\D", "", str(e.get("vkn") or "")), [])
            if len(f) != 1:
                atlanan.append((etiket, "programın firma listesinde bulunamadı" if not f else "aynı VKN'li birden çok firma"))
                continue
            k = (f[0]["id"], int(m.group(1)), int(m.group(2)))
            if k not in hedef:
                hedef.append(k)
        return hedef, atlanan

    def _aktar_sonucu(self, b, a=None):
        """Aktarma görevi tamamen kapandıktan sonra çağrılır: sonucu gösterir ya da indirme zincirini başlatır."""
        a = a or {}
        komut = bool(a.get("komut") and self.komut and self.komut.get("durum") == "calisiyor")
        if komut:
            self.komut["aktar"] = {k: b.get(k) for k in ("durum", "mesaj", "bulunan", "isaretli", "evraklar", "yuklenen")}
        ek, indirilemeyen = "", 0                   # indirilemeyen: istenen indirme adımlarından yapılamayan / doğrulanamayan sayısı
        if b.get("durum") == "yuklendi" and a.get("indir"):
            hedefler, atlanan = self._aktar_hedefleri(b)
            if hedefler and (self.emk is True or self.gorunur):
                plan, atl2 = self._toplu_plan_beyan(hedefler, sor=not komut)
                atlanan += atl2
                if plan:
                    self._toplu_calistir("beyan", plan, atlanan, baslik="Aktarılan beyannamelerin indirilmesi", komut=komut,
                                         onsoz=f"Aktarma: {b.get('mesaj', '')}")
                    return
                ek = "İndirilecek firma kalmadı."
            elif hedefler:
                ek = "E-Mükellef girişi olmadığı için aktarılan beyannameler indirilemedi; giriş yapıp 'Beyanname indir'i kullanın."
                indirilemeyen += len(hedefler)
            else:
                ek = "Firma klasörüne indirilecek, yüklendiği doğrulanmış KDV1 / KDV2 / MUHSGK beyannamesi yok."
            if atlanan:
                ek += "\nİndirilmeyen: " + "; ".join(f"{x} ({n})" for x, n in atlanan[:15])
            indirilemeyen += len(atlanan)           # atlanan (VKN uyuşmazlığı, klasör yok, doğrulanamayan…) tamamlandı sayılmaz
        if komut:
            hata = b.get("durum") in ("hata", "iptal")
            # aktarım başarılı olsa da istenen indirmelerden biri yapılamadıysa komut eksiksiz bitmiş sayılmaz (çıkış kodu 1)
            self._komut_kapat("hata" if hata else "bitti", (b.get("mesaj") or "")[:300] if hata else None, aktar_not=ek,
                              bitis={"eksik": 1 if hata else indirilemeyen, "durdu": None})
            return
        self.kok.after(60, lambda: self._aktar_penceresi(b, ek))

    def _aktar_penceresi(self, b, ek=""):
        baslik_ = "GİB'den E-Mükellef'e aktarma"
        if b.get("durum") == "yuklendi":
            messagebox.showinfo(baslik_, f"{b.get('mesaj', '')}\n\n" + "\n".join(f"  • {x[:110]}" for x in (b.get("yuklenen") or [])[:14])
                                + "\n\nMükelleflere gönderim yapılmadı. "
                                + (ek or "Belgeleri klasöre almak için 'Verilen beyannameyi indir'i kullanın."), parent=self.kok)
        elif b.get("durum") == "liste":
            messagebox.showinfo(baslik_, f"{b.get('mesaj', '')}\n\n" + "\n".join(f"  • {x[:110]}" for x in (b.get("evraklar") or [])[:18]), parent=self.kok)
        elif b.get("durum") in ("kayit_yok", "iptal"):
            messagebox.showinfo(baslik_, b.get("mesaj") or "Yüklenecek evrak yok.", parent=self.kok)
        else:
            messagebox.showwarning(baslik_, "Aktarma tamamlanamadı:\n" + (b.get("mesaj") or "bilinmeyen hata"), parent=self.kok)

    def _kdvkar_raporu(self):
        """Seçili firma + dönem için KDV ve kâr/zarar durumu raporu: Luca'dan ayın mizanı, dönem başından mizan ve kebir indirilir."""
        if not self._kok_gerekli():
            return
        t = self._secili()
        if not t:
            messagebox.showwarning("Firma seçin", "Önce listeden firma seçin.", parent=self.kok)
            return
        if self.calisiyor or self.kosu or self.beyan_kosu or not self._isci_bos():
            self._yaz("Bir işlem sürüyor; bitmesini bekleyin.")
            return
        if vkn_engeli(t):
            self._yaz("HATA: " + vkn_engeli(t) + ".")
            messagebox.showerror("VKN uyuşmazlığı", vkn_engeli(t) + ".", parent=self.kok)
            return
        if not t.get("klasor"):
            t = self._klasor_tanimla(t)
            if t is None:
                return
        if not t.get("luca") and self.luca_firmalar2:   # iki hesabın listesi var: önce eşleme
            t = self._luca_firma_sor(t)
            if t is None:
                self._yaz("Luca firması seçilmedi; rapor düzenlenmedi.")
                return
        if luca_hesabi(t) == "ikinci" and t.get("luca"):
            if self.luca2 is not True:
                self._yaz("Bu firma Luca ikinci hesabında; ikinci hesaba giriş gerekli.")
                self.luca_giris_ac(sonra=self._kdvkar_raporu, hesap="ikinci")
                return
        elif self.luca is not True and self.gorunur and self.luca_elle:     # elle giriş bekleniyor: pencere yeniden açılmaz
            self.luca_elle = self._kdvkar_raporu
            self._yaz("Açılan tarayıcı penceresinde Luca'ya giriş yapıp 'LUCA MALİ MÜŞAVİR PAKETİ'ni açın; rapor kendiliğinden başlar.")
            return
        elif self.luca is not True:                 # rapor Luca kayıtlarından düzenlenir: önce Luca girişi
            self._yaz("KDV ve kâr/zarar raporu Luca kayıtlarından düzenlenir; Luca girişi gerekli.")
            self.luca_giris_ac(sonra=self._kdvkar_raporu)
            return
        if not t.get("luca"):
            t = self._luca_firma_sor(t)
            if t is None:
                self._yaz("Luca firması seçilmedi; rapor düzenlenmedi.")
                return
        ay, yil = self._donem()
        if luca_hesabi(t) == "ikinci" and self.luca2 is not True:     # eşleme az önce ikinci hesaba yapıldı
            self.luca_giris_ac(sonra=self._kdvkar_raporu, hesap="ikinci")
            return
        firma = {"ad": t["ad"], "klasor": t["klasor"], "emukellef_id": t["id"], "vkn": t.get("vkn", ""), "unvan": t.get("unvan", ""),
                 "luca_sirket_id": t.get("luca") or "", "luca_hesap": luca_hesabi(t)}
        self._alt_goster("gunluk")
        self.isci.gonder("kdv_kar_raporu", firma=firma, ay=ay, yil=yil)
        self.beyan_kosu = True                      # ortak tek-görev kilidi (Başlat kilitli, Durdur açık)
        self.beyan_sira = getattr(self.isci, "sira", None)
        self._dugme_guncelle()

    def _kdvkar_sonucu(self, b):
        if b.get("durum") == "veri" and b.get("rapor"):
            RaporPenceresi(self, b)
        elif b.get("durum") == "kayit_yok":
            messagebox.showinfo(f"KDV ve kâr/zarar — {b.get('firma', '')} · {b.get('donem', '')}", b.get("mesaj") or "Kayıt yok.", parent=self.kok)
        else:
            messagebox.showwarning(f"KDV ve kâr/zarar — {b.get('firma', '')} · {b.get('donem', '')}",
                                   "Rapor düzenlenemedi:\n" + (b.get("mesaj") or "bilinmeyen hata"), parent=self.kok)

    def rapor_kaydet(self, b, tur, ust=None):
        """Rapor penceresindeki 'PDF' / 'Excel' düğmeleri: dosya dönemin 02_Raporlar klasörüne yazılır ve açılır."""
        if self.calisiyor or self.kosu or self.beyan_kosu or not self._isci_bos():
            messagebox.showinfo("Rapor", "Bir işlem sürüyor; bitince yeniden deneyin.", parent=ust or self.kok)
            return
        self.isci.gonder("rapor_kaydet", rapor=b["rapor"], firma=b["firma"], klasor=b["klasor"], yil=b["yil"], ay=b["ay"], tur=tur)
        self.beyan_kosu = True
        self.beyan_sira = getattr(self.isci, "sira", None)
        self._dugme_guncelle()

    def _beyan_bitti(self):
        if self.beyan_kosu:
            self.beyan_kosu, self.beyan_sira = False, None
            self._dugme_guncelle()

    def _beyanname_sonucu(self, b):
        """'Verilen beyannameyi indir' bitti: sonucu gösterir, klasörü açmayı önerir, dönem notunu yeniler."""
        self._onceki_yenile(gecikme=200)
        baslik_ = f"Verilen beyanname — {b.get('firma', '')} · {b.get('donem', '')}"
        if b.get("durum") == "veri":
            klasorler = b.get("klasorler") or []
            if not b.get("yeni"):
                bas = f"Yeni belge yok; {b.get('ayni', 0)} belgenin hepsi zaten kayıtlıydı (yeniden kaydedilmedi):\n"
            else:
                bas = f"{len(b.get('belgeler') or [])} belge bulundu ({b.get('yeni', 0)} yeni kaydedildi, {b.get('ayni', 0)} zaten vardı):\n"
            metin = (bas
                     + "\n".join(f"  • {x}" for x in (b.get("belgeler") or [])[:12])
                     + "\n\nKlasör:\n" + "\n".join(f"  {k}" for k in klasorler))
            if klasorler and messagebox.askyesno(baslik_, metin + "\n\nKlasör açılsın mı?", parent=self.kok):
                for k in klasorler:
                    self._ac(k)
        elif b.get("durum") == "kayit_yok":
            messagebox.showinfo(baslik_, b.get("mesaj") or "Bu dönem için verilmiş beyanname bulunamadı.", parent=self.kok)
        else:
            kismi = (f"\n\nİndirilebilenler ({len(b['belgeler'])}): " + ", ".join(b["belgeler"][:12])) if b.get("belgeler") else ""
            messagebox.showwarning(baslik_, "Beyanname indirilemedi ya da eksik indi:\n" + (b.get("mesaj") or "bilinmeyen hata") + kismi, parent=self.kok)

    def _tekrar(self):
        if self.calisiyor or self.toplu:
            return
        hedef = [a for a, dr in self.sorgu_durumu.items() if dr in ("hata", "calistirilmadi")]
        if any(a in EMK_SORGULARI for a in hedef) and self.emk is not True and not self.gorunur:
            self.giris_ac()
            return
        firma_ek = None
        if any(a in LUCA_SORGULARI for a in hedef):
            hesap = luca_hesabi(next((x for x in self.tum if x["id"] == self.son_kosu_firma), None))
            if not self._luca_bagli(hesap):
                self.luca_giris_ac(sonra=self._tekrar, hesap=hesap)
                return
            t = self._secili()
            if t and t["id"] == self.son_kosu_firma:    # çalıştırmadan sonra tanımlanan Luca firması eski seçime aktarılır
                if not t.get("luca"):
                    t = self._luca_firma_sor(t)
                if t and t.get("luca"):
                    firma_ek = {"luca_sirket_id": t["luca"], "luca_hesap": luca_hesabi(t)}
        self._alt_goster("gunluk")
        self._kosu_basla()
        self.isci.gonder("tekrar", firma_ek=firma_ek)

    def _kosu_basla(self):
        self.kosu = True
        self.kosu_baslangic = time.time()
        self._durumlari_ciz()                       # 'tekrar' başka firma seçiliyken başlarsa o firmanın önceki sonuçları kalmasın
        self.il_sure.configure(text="geçen süre 00:00")
        self._dugme_guncelle()

    # ------------------------------------------------------------ işçi olayları
    def _olaylari_isle(self):
        try:
            for _ in range(200):                    # bir turda en çok 200 olay; arayüz donmasın
                try:
                    tur, veri = self.olaylar.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._olay_isle(tur, veri)
                except Exception as e:              # tek olaydaki hata döngüyü durdurmasın
                    try:
                        self._yaz(f"UYARI: arayüz olayı işlenemedi ({tur}): {type(e).__name__}: {str(e)[:150]}")
                    except Exception:
                        pass
            for _ in range(100):                    # Luca işçi havuzu (ayrı kuyruk)
                try:
                    tur, veri = self.luca_olaylar.get_nowait()
                except queue.Empty:
                    break
                try:
                    if tur == "luca_havuz":
                        self.luca_havuz.olay(veri)
                        self._durum_goster_luca()
                    elif tur in ("log", "ayrinti"):
                        self._olay_isle(tur, veri)
                except Exception as e:
                    try:
                        self._yaz(f"UYARI: Luca havuzu olayı işlenemedi ({tur}): {type(e).__name__}: {str(e)[:150]}")
                    except Exception:
                        pass
        finally:
            self.kok.after(150, self._olaylari_isle)

    def _olay_isle(self, tur, veri):
        if tur == "log":
            self._yaz(veri)
        elif tur == "ayrinti":
            try:
                with open(GUNLUK, "a", encoding="utf-8") as g:
                    g.write(veri + "\n")
            except OSError:
                pass
        elif tur == "durum":
            self._durum_olayi(veri)
        elif tur == "sorgu_durum" and veri.get("anahtar") in self.durum_yazilari:
            a = veri["anahtar"]
            self.sorgu_durumu[a] = veri["durum"]
            if "kisa" in veri:
                self.sorgu_bilgi[a] = veri
            elif veri["durum"] in ("bekliyor", "calisiyor"):
                self.sorgu_bilgi.pop(a, None)
            self._durum_yaz(a)
            self._ilerleme()
        elif tur == "mukellefler" and veri:
            try:
                json_yaz(MUKELLEF_ONBELLEK, {"guncelleme": datetime.now().strftime("%d.%m.%Y %H:%M"), "liste": veri})
            except OSError as e:
                self._yaz(f"UYARI: firma listesi önbelleğe yazılamadı ({e}); liste bu oturumda güncel değil.")
            secili = self.secili_id
            self._listeyi_kur()
            self.secili_id = secili
            self._suz()
            self._firma_goster()
            self._durum_goster()
            self._pano_yenile()
        elif tur == "calisiyor":
            self.calisiyor = bool(veri)
            if not self.calisiyor and self.kosu:
                self.kosu = False
                s = int(time.time() - (self.kosu_baslangic or time.time()))
                self.il_sure.configure(text=f"süre {s // 60:02d}:{s % 60:02d}")
                self._durumlari_ciz()               # koşu sırasında başka firma seçildiyse kutular onun önceki sonuçlarına döner
            self._dugme_guncelle()
            if not self.calisiyor:
                self._luca_elle_surdur()            # işçi meşgulken algılanan elle Luca girişi: bekleyen işlem şimdi sürer
            if not self.calisiyor and getattr(self, "firma_bilgi_yenile", False):
                self.firma_bilgi_yenile = False     # firma bilgisi bağlantıları işlem sürerken pasif çizilmişti
                try:
                    self.pano_g._cekmece()
                except Exception:
                    pass
            if not self.calisiyor and self.toplu and self.toplu.get("gorev_bitti"):
                self._toplu_sonraki()               # toplu sorgu: sıradaki firma (aynı turda; arada boşta kalınmaz)
            if not self.calisiyor and self.aktar_bekleyen:
                v, a = self.aktar_bekleyen          # aktarma görevi tamamen kapandı: sonuç / indirme zinciri şimdi
                self.aktar_bekleyen = None
                self._aktar_sonucu(v, a)
        elif tur == "pano_veri":
            self.pano_g.veri_geldi(veri)
        elif tur == "bitti":
            self._sonuc_kur(veri)
            self._pano_yenile([self.kosu_hedef[0]] if self.kosu_hedef else None)
            if self.toplu and self.toplu.get("gorev_sira") is not None and not self.toplu.get("gorev_bitti"):
                self.toplu["bitis"] = veri          # toplu sorgudaki o anki firmanın sonucu
            if self.komut and self.komut.get("durum") == "calisiyor" and not self.toplu:     # toplu komut kendi sonunda kapanır
                self._komut_bitir("bitti", bitis=veri)
            self._onceki_yenile(gecikme=400)        # yeni sonuç dosyaları nota ve kutulara yansısın
        elif tur == "beyanname_bitti":              # pencere ayrı turda açılır: olay döngüsü ('calisiyor' vb.) beklemesin
            tp = self.toplu
            self._pano_yenile([tp["plan"][tp["i"]]["id"]] if (tp and tp["i"] < len(tp["plan"])) else
                              ([self.secili_id] if self.secili_id is not None else None))
            self._beyan_bitti()
            if (self.toplu and self.toplu["tur"] == "beyan" and self.toplu.get("gorev_sira") is not None
                    and not self.toplu.get("gorev_bitti")):
                self.toplu["bitis"] = veri          # toplu indirmede firma başına pencere açılmaz; özet sonda
            else:
                self.kok.after(60, lambda v=veri: self._beyanname_sonucu(v))
        elif tur == "gunluk_cek_bitti":             # günlük artımlı fatura çekmede bir firmanın sonucu (özet sonda)
            tp = self.toplu
            if tp and tp["tur"] == "gunluk" and tp.get("gorev_sira") is not None and not tp.get("gorev_bitti"):
                tp["bitis"] = veri
                if veri.get("durdu") and veri["durdu"] != "İptal edildi":
                    tp["durdu"] = veri["durdu"]     # E-Mükellef oturumu kapalı: kalan firmalar denenmez
        elif tur == "giris_cikis_bitti":
            self._beyan_bitti()
            if self.komut and self.komut.get("durum") == "calisiyor" and self.komut.get("tur") == "giris_cikis":
                atl = list(getattr(self, "giris_cikis_atlanan", None) or [])     # VKN uyuşmazlığı: sorgulanmadı, eksik sayılır
                self._komut_kapat("bitti" if veri.get("durum") != "hata" else "hata", sonuc={**{a: veri.get(a) for a in (
                    "durum", "mesaj", "bildirge", "firmalar", "klasorsuz", "toplu_excel")}, "atlanan": atl}, bitis={"eksik": len(atl)})
            else:
                self.kok.after(60, lambda v=veri: self._giris_cikis_sonucu(v))
        elif tur == "firma_bilgi_bitti":
            if not veri.get("otomatik"):
                self._beyan_bitti()
                if veri.get("durum") != "tamam":
                    self.kok.after(60, lambda v=veri: messagebox.showerror("Firma bilgileri", v.get("mesaj") or "bilinmeyen hata",
                                                                           parent=self.kok))
                elif veri.get("mesaj"):
                    self.kok.after(60, lambda v=veri: messagebox.showwarning("Firma bilgileri", "Bilgiler kaydedildi ama " + v["mesaj"],
                                                                             parent=self.kok))
            self.firma_bilgi_yenile = True          # çekmece, işçi boşa çıkınca ('calisiyor' False) yeniden çizilir
            try:
                self.pano_g._cekmece()
            except Exception:
                pass
        elif tur == "aktar_bitti":
            self._beyan_bitti()
            self.aktar_bekleyen, self.aktar_ayar = (veri, self.aktar_ayar or {}), None
        elif tur == "kdvkar_bitti":
            self._beyan_bitti()
            self._pano_yenile([self.secili_id] if self.secili_id is not None else None)
            self._onceki_yenile(gecikme=300)        # inen mizan / kebir dosyaları nota yansısın
            self.kok.after(60, lambda v=veri: self._kdvkar_sonucu(v))
        elif tur == "rapor_kaydedildi":
            self._beyan_bitti()
            if veri.get("yol"):
                self._ac(veri["yol"])
            else:
                self.kok.after(60, lambda v=veri: messagebox.showerror("Rapor", "Rapor kaydedilemedi:\n" + (v.get("hata") or "bilinmeyen hata"),
                                                                       parent=self.kok))
        elif tur == "onceki":                       # arka planda okunan önceki indirmeler (yalnız en son istek, hâlâ seçiliyse)
            if veri.get("sira") == self.onceki_sira and veri.get("hedef") == self._onceki_hedefi():
                self.onceki = veri
                self._onceki_goster()
                self._durumlari_ciz()
        elif tur == "luca_islem_sonuc":
            if self.komut and self.komut.get("id") == veri.get("id") and self.komut.get("durum") == "calisiyor":
                o = veri.get("ozet") or {}
                self._komut_kapat("bitti" if o.get("durum") == "bitti" else "hata", o.get("hata"), luca=o)
        elif tur == "gorev_bitti" and self.toplu and veri.get("sira") == self.toplu.get("gorev_sira"):
            if self.beyan_kosu:
                self._beyan_bitti()
            self._toplu_kaydet()                    # toplu işteki firmanın görevi bitti; sıradaki 'calisiyor' False'ta başlar
        elif tur == "gorev_bitti" and self.aktar_ayar and veri.get("sira") == self.aktar_ayar.get("sira"):
            a, self.aktar_ayar = self.aktar_ayar, None              # aktarma sonuç olayı üretmeden bitti (ör. başlamadan durduruldu)
            self._beyan_bitti()
            if a.get("komut") and self.komut and self.komut.get("durum") == "calisiyor":
                self._komut_kapat("hata", "aktarma sonuç üretmeden bitti (başlamadan durdurulmuş olabilir)")
        elif tur == "gorev_bitti" and self.beyan_kosu and veri.get("sira") == self.beyan_sira:
            self._beyan_bitti()                     # beyanname görevi sonuç olayı üretmeden bitti (ör. başlamadan durduruldu)
            if self.komut and self.komut.get("durum") == "calisiyor" and self.komut.get("tur") == "giris_cikis":
                self._komut_kapat("hata", "işe giriş/çıkış indirme sonuç üretmeden bitti (başlamadan durdurulmuş olabilir)")
        elif tur == "gorev_bitti":                  # işçide bir görev bitti: komutun KENDİ görevi 'bitti' olayı üretmeden bittiyse hata
            if (self.komut and self.komut.get("durum") == "calisiyor" and self.komut_sira is not None
                    and veri.get("sira") == self.komut_sira):
                self._komut_bitir("hata", self.son_hata or "çalıştırma sonuç üretmeden bitti")
        elif tur == "giris_formu" and self.giris_p is not None:
            self.giris_p.captcha_goster(veri["captcha"], veri.get("mesaj", ""))
        elif tur == "giris_kod" and self.giris_p is not None:
            self.giris_p.kod_adimi(veri.get("mesaj", ""), tekrar=bool(veri.get("tekrar")))
        elif tur == "luca_oto_sonuc":
            self.luca_oto_kuyrukta = False
            self.luca_oto_son = time.time()
        elif tur == "giris_sonuc" and self.giris_p is not None:
            self.giris_p.sonuc(veri)
        elif tur == "luca_giris_sonuc":
            hesap = veri.get("hesap") or "ana"
            if veri.get("durum") == "tamam" and hesap == "ana":     # elle başarılı giriş (pencere önceki durum olayıyla kapanmış olabilir)
                tarayici.luca_oto_sifirla()
            if self.luca_p is not None and self.luca_p.hesap == hesap:
                self.luca_p.sonuc(veri)
        elif tur == "luca_giris_dogrulama" and self.luca_p is not None and self.luca_p.hesap == (veri.get("hesap") or "ana"):
            self.luca_p.dogrulama_goster(veri["resim"], veri.get("mesaj", ""), bool(veri.get("iki_asamali")))
        elif tur == "luca_firmalar_ikinci" and veri:
            ilk = not self.luca_firmalar2
            self.luca_firmalar2 = [(str(i), str(a)) for i, a in veri]
            try:
                json_yaz(LUCA_FIRMA_ONBELLEK2, {"guncelleme": datetime.now().strftime("%d.%m.%Y %H:%M"),
                                                "liste": [list(x) for x in self.luca_firmalar2]})
            except OSError:
                pass
            self._yaz(f"Luca ikinci hesap firma listesi alındı: {len(self.luca_firmalar2)} firma.")
            self._firma_goster()
            if ilk:                                 # ilk listede: ada göre eşleme önerisi (kullanıcı onaylar)
                self.kok.after(500, self._luca2_oneri)
        elif tur == "luca_firmalar" and veri:
            self.luca_firmalar = [(str(i), str(a)) for i, a in veri]
            try:
                json_yaz(LUCA_FIRMA_ONBELLEK, {"guncelleme": datetime.now().strftime("%d.%m.%Y %H:%M"), "liste": [list(x) for x in self.luca_firmalar]})
            except OSError:
                pass
            self._firma_goster()

    def _luca_elle_surdur(self):
        """Elle Luca girişi algılandıysa bekleyen işlemi (Başlat/tekrar) sürdürür; işçi meşgulse boşalınca yeniden denenir."""
        if self.luca is not True or not self.luca_elle or self.luca_p is not None:
            return
        if self.calisiyor:
            return                                  # 'calisiyor' False olayında yeniden çağrılır; bekleyen işlem korunur
        sonra, self.luca_elle = self.luca_elle, None
        if callable(sonra):
            self.kok.after(300, sonra)

    def _durum_olayi(self, veri):
        onceki_luca = self.luca
        self.emk, self.gorunur = veri.get("emukellef"), bool(veri.get("gorunur"))
        self.luca = veri.get("luca")
        self.luca2 = veri.get("luca2")
        self.mihsap = veri.get("mihsap")
        if onceki_luca is True and self.luca is False:          # Luca oturumu düştü: uygun anda otomatik yeniden giriş
            self.luca_oto_iste = True
        self.son_kontrol = time.time()
        self._durum_goster()
        if self.luca is True:
            if self.luca_p is not None and self.luca_p.hesap == "ana":     # elle girişle bağlandıysa pencere kapanır
                self.luca_p.sonuc({"durum": "tamam"})
            elif self.luca_p is None:               # görünür tarayıcıda elle giriş algılandı: bekleyen işlem sürer
                self._luca_elle_surdur()
        if self.emk is True:
            self.giris_ertelendi = False
            if self.giris_p is not None:
                self.giris_p.sonuc({"durum": "tamam"})
        elif (self.emk is False and not self.gorunur and self.giris_p is None and self.luca_p is None and not self.giris_ertelendi
              and not self.kok_soruluyor):
            self.giris_ac()

    def _kapat(self):
        if self.calisiyor and self.kosu and not messagebox.askyesno("Çıkış", "İşlem sürüyor. Yine de kapatılsın mı?", parent=self.kok):
            return
        if (self.luca_havuz.yazma_suruyor() or self._ana_luca_yazmasi()) and not messagebox.askyesno(
                "Çıkış", "Claude'un Luca'ya yazma işi sürüyor; kapatılırsa kayıt yarım kalabilir. Yine de kapatılsın mı?", parent=self.kok):
            return
        if self.onizleme_p is not None:             # ayar korunur: sonraki açılışta yeniden açılır
            p, self.onizleme_p = self.onizleme_p, None
            p.kapat()
        onizleme.DEPO.ayarla(acik=False)
        self.isci.kapat()
        self.luca_havuz.kapat_hepsi()
        son = time.time() + 8
        self.isci.thread.join(timeout=8)
        for t in self.luca_havuz.is_parcaciklari():     # toplam bekleme sınırlı (iş parçacıkları daemon; sürücü kapanınca Chrome'lar kapanır)
            t.join(timeout=max(0.1, min(3, son + 4 - time.time())))
        try:
            KOMUT_DURUM.unlink()
        except OSError:
            pass
        self.kok.destroy()


def main(kilit=None, acilis_bilgisi="", acilis_uyarisi=""):
    """kilit: başlatıcının (baslat.pyw) aldığı tek kopya kilidi; verilmezse burada alınır (geliştirme bilgisayarı)."""
    try:                                            # ikon + görev çubuğu kimliği (ilk pencereden önce; 12.12.2026)
        import kisayol
        kisayol.kimlik_ayarla()
        ikon = kisayol.ikon_yolu()
    except Exception:
        kisayol = ikon = None
    if kilit is None:
        kilit = tek_kopya_kilidi()
        if kilit is None:
            k_ = tk.Tk()
            k_.withdraw()
            if ikon:
                try:
                    k_.iconbitmap(default=str(ikon))
                except tk.TclError:
                    pass
            messagebox.showinfo(PROGRAM_ADI, "Program zaten açık.")
            return
    kok = tk.Tk()
    if ikon:
        try:
            kok.iconbitmap(default=str(ikon))      # tüm pencereler (Toplevel dahil)
        except tk.TclError:
            pass
    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    # E-Mükellef adresi ofise özeldir: tarayıcı işçisi başlamadan önce belli olmalı (ilk açılışta sorulur)
    adres = ayar.emukellef_adresi()
    if not adres:
        kok.withdraw()
        guncelle.onayla()                           # pencere açılabildi: yeni sürüm çalışıyor
        adres = adres_sor(kok)
        if not adres:
            kok.destroy()
            return
        try:
            ayar.ayar_yaz(**{ayar.ADRES_ANAHTARI: adres})
        except OSError as e:
            messagebox.showerror(PROGRAM_ADI, f"Adres kaydedilemedi: {e}")
            kok.destroy()
            return
        kok.deiconify()
    emukellef.adres_ayarla(adres)
    Uygulama(kok, acilis_bilgisi=acilis_bilgisi)
    guncelle.onayla()                               # program açıldı: güncelleme (varsa) kalıcı
    if kisayol is not None:                         # masaüstü kısayolu (ilk kurulumda; ayrı süreçte, hatası programı etkilemez)
        kok.after(2000, kisayol.arka_planda_kur)
    if acilis_uyarisi:
        kok.after(800, lambda: messagebox.showwarning(PROGRAM_ADI, acilis_uyarisi, parent=kok))
    kok.mainloop()


if __name__ == "__main__":
    main()

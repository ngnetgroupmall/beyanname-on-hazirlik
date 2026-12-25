# -*- coding: utf-8 -*-
"""gib.py: Luca'dan GİB bilgisi okuma, Dijital VD girişi, İnternet VD'ye geçiş ve GÇB listesi — gizlilik ve 'şifre hatasında yeniden
deneme yok' kuralları."""
import json
import re
from datetime import date

import pytest

import gib
import luca

KUL, SIFRE = "71234567", "918273"


class _Cerceve:
    def __init__(self, ad, yanit):
        self.name, self.yanit, self.url, self.cagri = ad, yanit, "https://auygs.luca.com.tr/Luca/musteriBilgileri.do", []

    def evaluate(self, kod, p=None):
        self.cagri.append(p)
        return self.yanit(p) if callable(self.yanit) else self.yanit


class _LucaSayfa:
    def __init__(self, yanit):
        self.f3 = _Cerceve("frm3", yanit)

    def frame(self, name=None):
        return self.f3 if name == "frm3" else None


@pytest.fixture(autouse=True)
def _luca_adres(monkeypatch):
    monkeypatch.setattr(luca, "_taban", lambda pg: "https://auygs.luca.com.tr/Luca/")
    monkeypatch.setattr(luca, "_musteri_id", lambda pg: "42")
    monkeypatch.setattr(gib.time, "sleep", lambda s: None)


def test_luca_bilgisi_yalniz_istenen_firma_ve_gunlukte_deger_yok():
    pg = _LucaSayfa({"durum": "tamam", "vergino": "1234567890", "tckn": "", "kullanici": KUL, "sifre": SIFRE})
    notlar = []
    b = gib.luca_gib_bilgisi(pg, 4242421, "1234567890", notlar.append)
    assert b == {"kullanici": KUL, "sifre": SIFRE}
    assert pg.f3.cagri[0]["sid"] == "4242421" and "editGibSirketGirisAction.do?b=topluBeyan&c_musteri_id=42" in pg.f3.cagri[0]["adres"]
    assert not any(KUL in n or SIFRE in n for n in notlar)


def test_luca_bilgisi_vkn_uyusmazsa_giris_yok():
    pg = _LucaSayfa({"durum": "tamam", "vergino": "1111111111", "tckn": "", "kullanici": KUL, "sifre": SIFRE})
    with pytest.raises(gib.GibHatasi) as e:
        gib.luca_gib_bilgisi(pg, 1, "1234567890")
    assert KUL not in str(e.value) and SIFRE not in str(e.value)


@pytest.mark.parametrize("yanit,parca", [
    ({"durum": "satir_yok", "satir": 438}, "bu firma yok"),
    ({"durum": "http", "kod": 500}, "HTTP 500"),
    ({"durum": "tamam", "vergino": "", "tckn": "", "kullanici": KUL, "sifre": ""}, "Şifre alanı boş"),
])
def test_luca_bilgisi_eksikse_aciklayici_hata(yanit, parca):
    with pytest.raises(gib.GibHatasi) as e:
        gib.luca_gib_bilgisi(_LucaSayfa(yanit), 1, None)
    assert parca in str(e.value) and KUL not in str(e.value)


# ---------------------------------------------------------------- giriş
class _Konum:
    def __init__(self, pg, secici):
        self.pg, self.secici, self.first = pg, secici, self

    def click(self, timeout=None):
        self.pg.tiklanan.append(self.secici)
        if "Giriş Yap" in self.secici:
            self.pg.gonder()

    def wait_for(self, **k):
        pass

    def screenshot(self):
        return b"PNG"


class _GibSayfa:
    def __init__(self, yanitlar):
        self.url, self.alan, self.tiklanan, self.yanitlar, self.uyari, self.kapali = gib.GIRIS, {}, [], list(yanitlar), "", False

    def goto(self, u, timeout=None):
        self.url = u

    def wait_for_selector(self, *a, **k):
        pass

    def locator(self, s):
        return _Konum(self, s)

    def fill(self, s, v):
        self.alan[s] = v

    def gonder(self):
        y = self.yanitlar.pop(0)
        if y == "tamam":
            self.url = "https://dijital.gib.gov.tr/portal/"
        else:
            self.uyari = y

    def evaluate(self, kod, *a):
        return self.uyari

    def is_closed(self):
        return self.kapali

    def close(self):
        self.kapali = True


class _Ctx:
    def __init__(self, pg):
        self.pg, self.pages, self.silindi = pg, [pg], False

    def new_page(self):
        return self.pg

    def clear_cookies(self, **k):
        self.silindi = True


def _gir(yanitlar, kodlar):
    pg = _GibSayfa(yanitlar)
    ctx, notlar, sorulan = _Ctx(pg), [], []

    def sor(png, etiket, iptal):
        sorulan.append(etiket)
        return kodlar.pop(0)
    return pg, ctx, notlar, sorulan, lambda: gib.giris(ctx, {"kullanici": KUL, "sifre": SIFRE}, "Firma X", notlar.append, sor=sor)


def test_giris_kodu_kullanici_yazar_ve_gunlukte_bilgi_yok():
    pg, ctx, notlar, sorulan, calis = _gir(["tamam"], ["ab12cd"])
    assert calis() is pg
    assert pg.alan == {"#userid": KUL, "#sifre": SIFRE, "#dk": "ab12cd"} and len(sorulan) == 1
    assert not any(KUL in n or SIFRE in n for n in notlar)


def test_giris_sifre_hatasinda_yeniden_denemez():
    pg, ctx, notlar, sorulan, calis = _gir(["Kullanıcı kodu veya şifre hatalı", "tamam"], ["ab12cd", "ef34gh"])
    with pytest.raises(gib.GibHatasi) as e:
        calis()
    assert len(sorulan) == 1 and pg.yanitlar == ["tamam"]            # ikinci gönderim YOK (hesap kilitlenmesin)
    assert "yeniden denemedi" in str(e.value) and SIFRE not in str(e.value) and KUL not in str(e.value)
    assert pg.kapali and ctx.silindi                                  # başarısız girişte sekme kapanır, çerez silinir


def test_giris_kod_hatasinda_yeniden_sorar():
    pg, ctx, notlar, sorulan, calis = _gir(["Doğrulama kodu hatalı", "tamam"], ["yanlis", "dogru1"])
    assert calis() is pg and len(sorulan) == 2 and pg.alan["#dk"] == "dogru1"


def test_giris_kullanici_yoksa_gondermez():
    pg, ctx, notlar, sorulan, calis = _gir(["tamam"], [None])
    with pytest.raises(gib.GibHatasi, match="doğrulama kodu girilmedi"):
        calis()
    assert "#dk" not in pg.alan and not any("Giriş Yap" in t for t in pg.tiklanan)


def test_giris_resmi_yenile():
    pg, ctx, notlar, sorulan, calis = _gir(["tamam"], ["", "ab12cd"])
    assert calis() is pg and any("refreshCaptchabtn" in t for t in pg.tiklanan)


def test_tanimsiz_yanit_sifre_hatasi_gibi_durur():
    pg, ctx, notlar, sorulan, calis = _gir(["Hesabınız kilitlenmiştir", "tamam"], ["ab12cd", "x"])
    with pytest.raises(gib.GibHatasi):
        calis()
    assert len(sorulan) == 1


def test_modulde_kod_cozme_yok():
    """Program doğrulama kodunu çözmez: modülde OCR / çözücü kitaplığı kullanılmaz."""
    kaynak = open(gib.__file__, encoding="utf-8").read().lower()
    for yasak in ("pytesseract", "easyocr", "tesseract", "2captcha", "anticaptcha", "cv2", "ocr("):
        assert yasak not in kaynak


# ---------------------------------------------------------------- İnternet Vergi Dairesi'ne geçiş
class _Dugme:
    def __init__(self, pg, ad):
        self.pg, self.ad, self.first = pg, ad, self

    def nth(self, n):
        return _Dugme(self.pg, f"{self.ad}#{n}")

    def wait_for(self, **k):
        pass

    def click(self, timeout=None):
        if "aria-label" in self.ad or self.ad == "Hepsini gör":
            raise RuntimeError("yok")
        self.pg.tiklanan.append(self.ad)
        if "ONAYLA" in self.ad:
            self.pg.ctx.gecis()


class _Portal:
    def __init__(self, ctx, gorunen=1):
        self.ctx, self.url, self.tiklanan, self.gorunen = ctx, "https://dijital.gib.gov.tr/portal", [], gorunen

    def locator(self, css):
        return _Dugme(self, css)

    def get_by_text(self, metin, exact=False):
        return _Dugme(self, metin)

    def evaluate(self, kod, arg=None):
        return {"adet": 3, "gorunen": self.gorunen}

    def is_closed(self):
        return False

    def wait_for_load_state(self, *a, **k):
        pass

    def wait_for_timeout(self, ms):
        self.ctx.olay_islendi += 1                       # yeni sekme ancak Playwright olayları işlenince görünür
        if self.ctx.bekleyen and self.ctx.olay_islendi >= 2:
            self.ctx.pages.append(self.ctx.bekleyen)
            self.ctx.bekleyen = None

    def goto(self, adres, timeout=None):
        self.url = adres


class _Baglam:
    def __init__(self, gorunen=1, acilir=True, yeni_sekme=False):
        self.acilir, self.yeni_sekme, self.bekleyen, self.olay_islendi = acilir, yeni_sekme, None, 0
        self.pages = [_Portal(self, gorunen)]

    def gecis(self):
        adres = "https://intvrg.gib.gov.tr/intvrg_side/main.jsp?token=GIZLI-ANAHTAR&appName=tdvd"
        if self.acilir and self.yeni_sekme:              # İnternet VD yeni sekmede açılır (ilk geçişte görülen)
            self.bekleyen = _Portal(self)
            self.bekleyen.url = adres
        elif self.acilir:                                # ya da portal aynı sekmeyi götürür
            self.pages[0].url = adres


def test_intvrg_gecis_gorunen_kisayola_tiklar_ve_onaylar():
    ctx, notlar = _Baglam(gorunen=1), []
    ivd = gib.intvrg_ac(ctx, ctx.pages[0], notlar.append)
    assert ivd is ctx.pages[0] and ivd.url.startswith("https://intvrg.gib.gov.tr/")
    tik = ctx.pages[0].tiklanan
    assert tik[0] == 'img[alt="İnternet Vergi Dairesi"]#1'       # ekran dışındaki ilk kopya (#0) değil
    assert len(tik) == 2 and "ONAYLA" in tik[1]                 # geçiş yalnız BİR kez yapılır
    assert "GIZLI-ANAHTAR" not in " ".join(notlar)


def test_intvrg_yeni_sekmede_acilirsa_gorur():
    """Yeni sekme yalnız Playwright olayları işlenirken listeye girer: bekleme time.sleep ile değil sayfa beklemesiyle yapılır."""
    ctx = _Baglam(yeni_sekme=True)
    ivd = gib.intvrg_ac(ctx, ctx.pages[0], lambda m: None)
    assert ivd is ctx.pages[1] and ctx.olay_islendi >= 2 and ctx.pages[0].url.startswith("https://dijital.gib.gov.tr/")


def test_intvrg_kisayol_yoksa_ve_acilmazsa_hata(monkeypatch):
    ctx = _Baglam(gorunen=-1)
    with pytest.raises(gib.GibHatasi, match="kısayolu bulunamadı"):
        gib.intvrg_ac(ctx, ctx.pages[0], lambda m: None)
    assert ctx.pages[0].tiklanan == []
    monkeypatch.setattr(gib, "INTVRG_BEKLEME_SN", 0)
    ctx = _Baglam(acilir=False)
    with pytest.raises(gib.GibHatasi, match="açılmadı"):
        gib.intvrg_ac(ctx, ctx.pages[0], lambda m: None)


# ---------------------------------------------------------------- GÇB listesi
class _Ivd:
    def __init__(self, yanit):
        self.yanit, self.arg = yanit, None

    def evaluate(self, kod, arg=None):
        self.arg = arg
        assert "gumrukIslemleri_gumrukSorgulaSorgu" in kod and "/intvrg_server/dispatch" in kod
        if isinstance(self.yanit, Exception):
            raise self.yanit
        return self.yanit


def _veri(*satir):
    return {"durum": "tamam", "veri": {"data": [{"tescilNo": t, "gumruk": g, "kapanisTarihi": k} for t, g, k in satir], "metadata": {}}}


def test_gcb_listesi_ay_araligi_ve_sira():
    ivd = _Ivd(_veri(("26000000EX00000002", "İSTANBUL HAVALIMANI GÜMRÜK MÜDÜRLÜĞÜ", "24.11.2026"),
                     ("26000000EX00000001", "GEMLİK GÜMRÜK MÜD.", "17.11.2026")))
    s = gib.gcb_listesi(ivd, "1234567890", date(2026, 11, 1), date(2026, 11, 30))
    assert ivd.arg == {"vkn": "1234567890", "bas": "20261101", "bit": "20261130"}
    assert [x["tescil_no"] for x in s] == ["26000000EX00000001", "26000000EX00000002"]        # kapanış tarihi sırası
    assert s[0] == {"tescil_no": "26000000EX00000001", "gumruk": "GEMLİK GÜMRÜK MÜD.", "kapanis_tarihi": "17.11.2026"}
    assert gib.gcb_listesi(_Ivd(_veri()), "1234567890", date(2026, 1, 1), date(2026, 1, 31)) == []


@pytest.mark.parametrize("yanit, parca", [
    ({"durum": "tamam", "veri": {"error": "1", "messages": [{"text": "Lütfen geçerli bir sorgu başlangıç dönemi giriniz.", "type": "1"}]}},
     "geçerli bir sorgu başlangıç"),
    ({"durum": "json_degil"}, "oturum düşmüş"),
    ({"durum": "anahtar_yok"}, "oturumu bulunamadı"),
    ({"durum": "http", "kod": 500}, "HTTP 500"),
    (RuntimeError("token=GIZLI"), "gönderilemedi"),
    (None, "yanıt alınamadı"),
])
def test_gcb_listesi_hata_aciklayici_ve_gizli(yanit, parca):
    with pytest.raises(gib.GibHatasi) as e:
        gib.gcb_listesi(_Ivd(yanit), "1234567890", date(2026, 11, 1), date(2026, 11, 30))
    assert parca in str(e.value) and "GIZLI" not in str(e.value)


def test_gcb_listesi_vkn_yoksa_sorgu_gitmez():
    ivd = _Ivd(_veri())
    with pytest.raises(gib.GibHatasi, match="kimlik numarası"):
        gib.gcb_listesi(ivd, None, date(2026, 11, 1), date(2026, 11, 30))
    assert ivd.arg is None


def test_gcb_sorgusu_yalniz_okur():
    """İnternet VD'ye yalnız liste sorgusu gider; başka dispatch komutu / form gönderimi yoktur."""
    assert gib._GCB_JS.count("cmd:") == 1 and "gumrukSorgulaSorgu" in gib._GCB_JS
    kaynak = open(gib.__file__, encoding="utf-8").read()
    assert kaynak.count("/intvrg_server/dispatch") == 2      # GÇB sorgusu + Mükellef Dosyası sorguları (yalnız DOSYA_KOMUTLARI)


# ---------------------------------------------------------------- firma klasörüne kayıt
@pytest.fixture
def firma_kok(tmp_path, monkeypatch):
    import ayar
    import cikti
    (tmp_path / "Firmalar" / "Ornek Ltd").mkdir(parents=True)
    fj = tmp_path / "firmalar.json"
    fj.write_text(json.dumps({"firmalar": [{"ad": "Örnek", "klasor": "Ornek Ltd", "emukellef_id": 7, "luca_sirket_id": 4242421},
                                           {"ad": "Başka", "klasor": "Yok", "emukellef_id": 8, "luca_sirket_id": 5}]}), encoding="utf-8")
    monkeypatch.setattr(ayar, "firmalar_json", lambda: fj)
    monkeypatch.setattr(cikti, "FIRMALAR", tmp_path / "Firmalar")
    return tmp_path / "Firmalar" / "Ornek Ltd"


SATIR = [{"tescil_no": "26000000EX00000001", "gumruk": "GEMLİK GÜMRÜK MÜD.", "kapanis_tarihi": "17.11.2026"}]


def test_gcb_kaydet_donem_klasorune_yazar_ve_ayni_icerigi_yinelemez(firma_kok):
    from openpyxl import load_workbook
    notlar = []
    yol = gib.gcb_kaydet(4242421, 2026, 11, date(2026, 11, 1), date(2026, 11, 30), SATIR, notlar.append)
    hedef = firma_kok / "KDV" / "2026-11" / "01_Kaynaklar" / "GIB"
    assert yol and yol.startswith(str(hedef)) and "Örnek Kasım 2026 Gumruk Cikis Beyannameleri (sorgu " in yol
    ws = load_workbook(yol).active
    assert [c.value for c in ws[5]] == ["Sıra", "Tescil No", "Gümrük Müdürlüğü", "Kapanış Tarihi"]
    assert [c.value for c in ws[6]] == [1, "26000000EX00000001", "GEMLİK GÜMRÜK MÜD.", "17.11.2026"]
    j = json.loads(next(hedef.glob("*.json")).read_text(encoding="utf-8"))
    assert j["satirlar"] == SATIR and j["kapanis_araligi"] == "01.11.2026–30.11.2026"
    assert gib.gcb_kaydet(4242421, 2026, 11, date(2026, 11, 1), date(2026, 11, 30), SATIR, notlar.append) == yol
    assert len(list(hedef.glob("*.xlsx"))) == 1 and any("yeniden yazılmadı" in n for n in notlar)
    gib.gcb_kaydet(4242421, 2026, 11, date(2026, 11, 1), date(2026, 11, 30), [], notlar.append)       # içerik değişti: yeni adla
    assert len(list(hedef.glob("*.xlsx"))) == 2


def test_gcb_kaydet_firma_tanimsizsa_yazmaz(firma_kok):
    notlar = []
    assert gib.gcb_kaydet(999, 2026, 11, date(2026, 11, 1), date(2026, 11, 30), SATIR, notlar.append) is None
    assert not (firma_kok / "KDV").exists() and "bulunamadı" in notlar[0]
    with pytest.raises(FileNotFoundError):              # klasörü olmayan firmaya yeni klasör AÇILMAZ
        gib.gcb_kaydet(5, 2026, 11, date(2026, 11, 1), date(2026, 11, 30), SATIR, notlar.append)


# ---------------------------------------------------------------- gcb(): uçtan uca (sahte tarayıcı)
class _B:
    sirket_id, klasor = 4242421, "."

    def __init__(self, ctx):
        self.ctx, self.pg, self.notlar = ctx, object(), []
        self.gunluk = self.notlar.append


def test_gcb_oturum_hazir_degilse_sorguyu_yineler_girisi_degil(monkeypatch, firma_kok):
    ctx, girisler, yanitlar = _Baglam(), [], [
        {"durum": "tamam", "veri": {"error": "1", "messages": [{"text": "Oturum zamanaşımına uğradı, yeni oturum açınız."}]}},
        _veri(("26000000EX00000001", "GEMLİK GÜMRÜK MÜD.", "17.11.2026"))]
    ctx.pages[0].evaluate = lambda kod, arg=None: ({"adet": 3, "gorunen": 1} if "img[alt]" in kod else yanitlar.pop(0))
    monkeypatch.setattr(gib, "luca_gib_bilgisi", lambda *a: {"kullanici": KUL, "sifre": SIFRE})
    monkeypatch.setattr(gib, "giris", lambda c, bilgi, *a, **k: girisler.append(1) or c.pages[0])
    monkeypatch.setattr(gib, "cikis", lambda c, g: g("çıkış"))
    b = _B(ctx)
    r = gib.gcb(b, {"ay": 11, "yil": 2026, "vkn": "1234567890", "firma_ad": "Örnek"})
    assert r["durum"] == "veri" and r["adet"] == 1 and r["donem"] == "01.11.2026–30.11.2026"
    assert r["satirlar"] == [["26000000EX00000001", "GEMLİK GÜMRÜK MÜD.", "17.11.2026"]] and r["dosya"].endswith(".xlsx")
    assert girisler == [1] and yanitlar == [] and b.notlar[-1] == "çıkış"          # tek giriş; iş bitince GİB oturumu kapanır
    assert KUL not in json.dumps(r, ensure_ascii=False) + " ".join(b.notlar) and SIFRE not in " ".join(b.notlar)


def test_gcb_kalici_hatada_yinelemez_ve_cikis_yapar(monkeypatch, firma_kok):
    ctx, sayac = _Baglam(), []
    hata = {"durum": "tamam", "veri": {"error": "1", "messages": [{"text": "Yetkiniz yok."}]}}
    ctx.pages[0].evaluate = lambda kod, arg=None: ({"adet": 3, "gorunen": 1} if "img[alt]" in kod else
                                                   (sayac.append(1) or hata) if "gumrukSorgulaSorgu" in kod else ["Mükellef İşlemleri"])
    monkeypatch.setattr(gib, "luca_gib_bilgisi", lambda *a: {"kullanici": KUL, "sifre": SIFRE})
    monkeypatch.setattr(gib, "giris", lambda c, bilgi, *a, **k: c.pages[0])
    monkeypatch.setattr(gib, "cikis", lambda c, g: g("çıkış"))
    b = _B(ctx)
    with pytest.raises(gib.GibHatasi, match="Yetkiniz yok"):
        gib.gcb(b, {"ay": 11, "yil": 2026, "vkn": "1234567890"})
    assert sayac == [1] and b.notlar[-1] == "çıkış" and "GİB: İnternet VD sayfası: Mükellef İşlemleri" in b.notlar


# ---------------------------------------------------------------- Mükellef Dosyası: Beyannameler, Tahsilat, Ekstre
class _Dosya:
    """cmd -> yanıt ("data" içeriği ya da hata sözlüğü); gönderilen her isteği kaydeder."""
    def __init__(self, yanitlar):
        self.yanitlar, self.istekler = yanitlar, []

    def evaluate(self, kod, arg=None):
        assert "/intvrg_server/dispatch" in kod and "p.cmd" in kod
        self.istekler.append(arg)
        y = self.yanitlar.get(arg["cmd"], [])
        y = y(arg["jp"]) if callable(y) else y
        return {"durum": "tamam", "veri": y if isinstance(y, dict) and ("error" in y) else {"data": y, "metadata": {}}}


def _dosya_yanitlari():
    return {
        "sicilIslemleri_loadBagliVD": [{"vdKodu": "099001", "faalKodu": 2}, {"vdKodu": "099002", "faalKodu": 1}],
        "sicilIslemleri_loadVergiMukellefiyetleri": [{"vergiAdi": "Hepsi", "vergiKodu": "hepsi"}, {"vergiAdi": "KDV GERCEK", "vergiKodu": "0015"}],
        "beyannameIslemleri_beyannameSorgulaSorgu": {"beyanname": {"beyanname": [
            {"kaynak": "internet", "aciklama": "", "beyanname_turu": "MUHSGK_22", "beyoid": "gizli-oid-1", "donem": "202611202611"},
            {"kaynak": "internet", "aciklama": "", "beyanname_turu": "KDV1_45", "beyoid": "gizli-oid-2", "donem": "202610202610"}]},
            "donem": "202609202611"},
        "tahsilatIslemleri_thsSorgula": {"tahsilatlar": [
            {"odemetarihi": "18.12.2026", "vergidonem": "10/2026-10/2026", "tahsilatoid": "oid-b", "thsfisno": "F2", "thkfisno": "T2",
             "vergikodu": "0015 - KDV GERCEK"}, {"ths": "d 0015 - KDV GERCEK"},
            {"odemetarihi": "17.11.2026", "vergidonem": "10/2026-10/2026", "tahsilatoid": "oid-a", "thsfisno": "F1", "thkfisno": "T1",
             "vergikodu": "0003 - G.STOPAJ"}, {"ths": "d 0003 - G.STOPAJ"}]},
        "tahsilatIslemleri_thsSatirSorgula": lambda jp: {"ths": [
            {"taksitno": "1", "thsodenen": "791.00", "detayvergikodu": "1048 - 5035SKDAMGAV", "thsgzammi": "16.88", "thskesinlesengz": "0.00"},
            {"toplamgzammi": "16.88", "toplamodenen": "791.00", "toplamkesinlesengz": "0.00"}]} if jp["tahsilatOid"] == "oid-b" else
            {"error": "1", "messages": [{"text": "Sistem hatası"}]},
        "ekstreIslemleri_ekstreSonuc": {"bastarih": "20261122", "bittarih": "20261222", "ekstreler": [
            {"ekstre": {"vergituru": "0015", "aciklama": "BANKA", "fisnumarasi": "E2", "tarih": "18/12/2026", "fisturu": "THS",
                        "vergilendirmedonemi": "10/2026-10/2026", "miktar": "807.88"}},
            {"ekstre": {"vergituru": "0015", "aciklama": "", "fisnumarasi": "E1", "tarih": "25/11/2026", "fisturu": "THK",
                        "vergilendirmedonemi": "10/2026-10/2026", "miktar": "791.00"}}]},
    }


def test_mukellef_dosyasi_uc_sorgu_faal_daire_ve_tutarlar():
    ivd, notlar = _Dosya(_dosya_yanitlari()), []
    s = gib.mukellef_dosyasi(ivd, "1234567890", 2026, 11, notlar.append, bugun=date(2026, 12, 22))
    assert [x["sorgu"].rsplit(" - ", 1)[-1] for x in s] == ["Beyannameler", "Tahsilatlar", "Ekstre"] and all(x["durum"] == "veri" for x in s)
    assert s[0]["satirlar"] == [["KDV1", "10/2026-10/2026", "", "internet"], ["MUHSGK", "11/2026-11/2026", "", "internet"]]
    assert "gizli-oid" not in json.dumps(s, ensure_ascii=False)                    # beyanname kimliği saklanmaz
    ths = s[1]["satirlar"]                                                         # ödeme tarihi sırası; yalnız faal daire (099002)
    assert [r[:4] for r in ths] == [["099002", "0003 - G.STOPAJ", "10/2026-10/2026", "17.11.2026"],
                                    ["099002", "0015 - KDV GERCEK", "10/2026-10/2026", "18.12.2026"]]
    assert ths[1][4:6] == [791.0, 16.88] and "1048" in ths[1][8] and ths[0][4] is None and "tutar alınamadı" in ths[0][8]
    assert s[2]["satirlar"][0] == ["099002", "0015 - KDV GERCEK", "10/2026-10/2026", "25.11.2026", "THK", 791.0, "E1", ""]
    assert s[2]["mesaj"].startswith("22.11.2026–22.12.2026")
    jp = {x["cmd"]: x["jp"] for x in ivd.istekler}
    assert jp["beyannameIslemleri_beyannameSorgulaSorgu"] == {"vkn": {"vkn": "1234567890"}, "basDonem": {"ay": "09", "yil": "2026"},
                                                             "bitDonem": {"ay": "11", "yil": "2026"}}
    assert jp["tahsilatIslemleri_thsSorgula"] == {"vkn": "1234567890", "vd": "099002", "vergiKodu": "hepsi", "basAy": "09", "basYil": "2026",
                                                 "bitAy": "12", "bitYil": "2026"}
    assert {x["cmd"] for x in ivd.istekler} <= gib.DOSYA_KOMUTLARI and len(notlar) == 3


def test_mukellef_dosyasi_yil_basi_ve_bir_sorgunun_hatasi_otekileri_durdurmaz():
    y = _dosya_yanitlari()
    y["beyannameIslemleri_beyannameSorgulaSorgu"] = []                             # kayıt yokken boş liste gelir
    y["tahsilatIslemleri_thsSorgula"] = {"error": "1", "messages": [{"text": "Oturum zamanaşımına uğradı"}]}
    y["ekstreIslemleri_ekstreSonuc"] = {"error": "1", "messages": [{"text": "Ekstre bilgisi bulunamadı."}]}
    ivd = _Dosya(y)
    s = gib.mukellef_dosyasi(ivd, "1234567890", 2027, 1, bugun=date(2027, 1, 5))
    assert [x["durum"] for x in s] == ["kayit_yok", "hata", "kayit_yok"] and "zamanaşımı" in s[1]["mesaj"]
    assert ivd.istekler[0]["jp"]["basDonem"] == {"ay": "11", "yil": "2026"}         # iki ay geri: yıl sınırını geçer


def test_dosya_sorgusu_yalniz_izinli_komutlar():
    ivd = _Dosya({})
    with pytest.raises(gib.GibHatasi, match="izin verilmeyen"):
        gib._dosya_sorgu(ivd, "odemeIslemleri_odemeYap", {}, "Ödeme")
    assert ivd.istekler == []
    assert all(re.search(r"load|Sorgu|Sonuc", k) for k in gib.DOSYA_KOMUTLARI)       # yalnız okuma komutları
    with pytest.raises(gib.GibHatasi, match="kimlik"):
        gib.beyanname_listesi(ivd, "", (2026, 10), (2026, 11))


def test_dosya_kaydet_donem_klasorune_yazar_ve_ayni_icerigi_yinelemez(firma_kok):
    s = gib.mukellef_dosyasi(_Dosya(_dosya_yanitlari()), "1234567890", 2026, 11, bugun=date(2026, 12, 22))
    notlar = []
    yol = gib.dosya_kaydet(4242421, 2026, 11, s, notlar.append)
    assert yol.endswith(".xlsx") and "GIB Mukellef Dosyasi" in yol and "01_Kaynaklar" in yol and "GIB" in yol
    veri = json.loads(open(yol[:-5] + ".json", encoding="utf-8").read())
    assert [x["sorgu"] for x in veri["sonuclar"]] == [x["sorgu"] for x in s] and veri["ay"] == 11
    import openpyxl
    wb = openpyxl.load_workbook(yol)
    assert wb.sheetnames == ["Beyannameler", "Tahsilatlar", "Ekstre"] and wb["Tahsilatlar"]["E6"].value == 791
    assert gib.dosya_kaydet(4242421, 2026, 11, s, notlar.append) == yol and "yeniden yazılmadı" in notlar[-1]
    assert gib.dosya_kaydet(999, 2026, 11, s, notlar.append) is None


def test_gcb_dosya_parametresiyle_ayni_giriste_dosya_sorgulari(monkeypatch, firma_kok):
    ctx, d = _Baglam(), _Dosya(_dosya_yanitlari())
    ctx.pages[0].evaluate = lambda kod, arg=None: ({"adet": 3, "gorunen": 1} if "img[alt]" in kod else
                                                   _veri() if "gumrukSorgulaSorgu" in kod else d.evaluate(kod, arg))
    girisler = []
    monkeypatch.setattr(gib, "luca_gib_bilgisi", lambda *a: {"kullanici": KUL, "sifre": SIFRE})
    monkeypatch.setattr(gib, "giris", lambda c, bilgi, *a, **k: girisler.append(1) or c.pages[0])
    monkeypatch.setattr(gib, "cikis", lambda c, g: g("çıkış"))
    b = _B(ctx)
    r = gib.gcb(b, {"ay": 11, "yil": 2026, "vkn": "1234567890", "param": {"dosya": True}})
    assert r["durum"] == "kayit_yok" and girisler == [1] and b.notlar[-1] == "çıkış"
    md = r["mukellef_dosyasi"]
    assert md["dosya"].endswith(".xlsx") and [x["durum"] for x in md["sonuclar"]] == ["veri", "veri", "veri"]
    assert "mukellef_dosyasi" not in gib.gcb(_B(_gcb_bos(ctx, monkeypatch)), {"ay": 11, "yil": 2026, "vkn": "1234567890"})


def _gcb_bos(ctx, monkeypatch):
    yeni = _Baglam()
    yeni.pages[0].evaluate = lambda kod, arg=None: ({"adet": 3, "gorunen": 1} if "img[alt]" in kod else _veri())
    return yeni

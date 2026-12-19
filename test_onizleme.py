"""Canlı önizleme (onizleme.py) birim testleri: Chrome ve Tk gerekmez, sahte CDP oturumu kullanılır."""
import onizleme
import tarayici


class Saat:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_depo_son_kare_ve_kapali():
    s = Saat()
    d = onizleme.Depo(saat=s)
    d.koy("Ana", 1, "x", "https://auygs.luca.com.tr/a")
    assert d.son() is None                          # kapalıyken kare saklanmaz
    d.ayarla(acik=True)
    d.koy("Ana", 1, "a", "u1")
    d.koy("Ana", 1, "b", "u2")
    k = d.son()
    assert (k["ad"], k["b64"], k["url"]) == ("Ana", "b", "u2")
    d.ayarla(acik=False)                            # kapatınca eski kareler silinir
    d.ayarla(acik=True)
    assert d.son() is None


def test_depo_en_yeni_kare_ve_yapiskanlik():
    s = Saat()
    d = onizleme.Depo(saat=s)
    d.ayarla(acik=True)
    d.koy("Ana", 1, "a", "u")
    k = d.son()
    onceki = (k["ad"], k["sayfa_no"])
    s.t += 0.5
    d.koy("Luca-1", 7, "l", "u")
    assert d.son(onceki=onceki)["ad"] == "Ana"     # gösterilen sayfa 1,5 sn içinde kare ürettiyse yerinde kalır
    s.t += 2
    assert d.son(onceki=onceki)["ad"] == "Luca-1"  # süre geçti: en yeni kareye geçer
    assert d.son()["ad"] == "Luca-1"
    assert d.son(secim="Ana")["b64"] == "a"         # elle seçim


def test_depo_gizli_ve_sil_ve_kaynaklar():
    d = onizleme.Depo()
    d.ayarla(acik=True)
    d.koy("Luca-2", 1, "gizli-veri", "https://agiris.luca.com.tr/", gizli=True)
    assert d.son()["b64"] is None
    d.koy("Ana", 3, "a", "u")
    assert d.kaynaklar() == ["Ana", "Luca-2"]
    d.sil("Ana", 3)
    assert d.son()["ad"] == "Luca-2"
    d.sil("Luca-2")
    assert d.son() is None
    d.mesgul_yaz("Ana", True)
    k = d.son(secim="Ana")
    assert k["sayfa_no"] is None and k["mesgul"] is True


def test_yardimcilar():
    assert onizleme.site_adi("https://auygs13.luca.com.tr/x") == "Luca"
    assert onizleme.site_adi("about:blank") == "Boş sayfa"
    assert onizleme.site_adi("https://app.mihsap.com/") == "Mihsap"
    assert onizleme.sag_alt((0, 0, 1920, 1032), 480, 330) == (1428, 690)


class SahteOturum:
    def __init__(self):
        self.gonderilen, self.dinleyici, self.ayrildi = [], {}, False

    def on(self, olay, f):
        self.dinleyici[olay] = f

    def send(self, yontem, prm=None):
        self.gonderilen.append((yontem, prm))
        return {"data": "ilk"} if yontem == "Page.captureScreenshot" else {}

    def detach(self):
        self.ayrildi = True


class SahteSayfa:
    url = "https://auygs.luca.com.tr/Luca/x"
    viewport_size = {"width": 1280, "height": 900}

    def __init__(self):
        self.olay = {}

    def is_closed(self):
        return False

    def on(self, olay, f):
        self.olay[olay] = f


class SahteBaglam:
    def __init__(self):
        self.oturumlar = []

    def new_cdp_session(self, pg):
        s = SahteOturum()
        self.oturumlar.append(s)
        return s


def test_izleyici_kapaliyken_cdp_yok_acinca_baslar_kapatinca_durur(monkeypatch):
    monkeypatch.setattr(onizleme, "destek", lambda: True)
    d = onizleme.Depo()
    ctx, pg = SahteBaglam(), SahteSayfa()
    iz = onizleme.SayfaIzleyici("Ana", ctx, depo=d)
    iz.bagla(pg)
    iz.esitle()
    assert ctx.oturumlar == []                      # kapalıyken hiçbir CDP çağrısı yok
    d.ayarla(acik=True)
    iz.esitle()
    s = ctx.oturumlar[0]
    bas = [p for y, p in s.gonderilen if y == "Page.startScreencast"][0]
    assert bas["format"] == "png" and bas["maxWidth"] == 480
    assert d.son()["b64"] == "ilk"                  # açılışta tek seferlik görüntü
    s.dinleyici["Page.screencastFrame"]({"sessionId": 5, "data": "k1"})
    assert ("Page.screencastFrameAck", {"sessionId": 5}) in s.gonderilen      # anında onay
    assert d.son()["b64"] == "k1"
    s.dinleyici["Page.screencastFrame"]({"sessionId": 6, "data": "k2"})       # 0,25 sn dolmadan gelen kare saklanmaz
    assert d.son()["b64"] == "k1"
    assert ("Page.screencastFrameAck", {"sessionId": 6}) in s.gonderilen
    d.ayarla(acik=False)
    iz.esitle()
    assert ("Page.stopScreencast", None) in s.gonderilen and s.ayrildi
    pg.olay["close"]()
    assert iz._sayfalar == {}


def test_izleyici_linuxta_calismaz(monkeypatch):
    monkeypatch.setattr(onizleme, "destek", lambda: False)
    d = onizleme.Depo()
    d.ayarla(acik=True)
    ctx = SahteBaglam()
    iz = onizleme.SayfaIzleyici("Ana", ctx, depo=d)
    iz.bagla(SahteSayfa())
    iz.esitle()
    assert ctx.oturumlar == []


def test_isci_giris_ekrani_gizli():
    isci = tarayici.Isci(None, baslat=False)
    assert isci._onizleme_gizli("https://agiris.luca.com.tr/LUCASSO/giris.erp")
    assert not isci._onizleme_gizli("https://auygs.luca.com.tr/Luca/rapor.do")
    assert isci.onizleme_adi == "Ana"

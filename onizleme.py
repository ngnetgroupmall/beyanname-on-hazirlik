"""Canlı önizleme (19.12.2026, kullanıcı isteği): programın o an çalıştığı Luca / E-Mükellef / Mihsap sayfasını küçük, her zaman
üstte duran bir pencerede gösterir (pencere: onizleme_pencere.py). Bu modül Tk içe aktarmaz; işçi iş parçacıklarından kullanılır.

Yöntem: her sayfaya CDP oturumu + Page.startScreencast (PNG; Tk JPEG açamaz, Pillow yok). Kareler işçinin iş parçacığında,
işçi herhangi bir Playwright çağrısı yaparken (bekleme dahil) gelir; anında onaylanır (ack), depoya en çok saniyede ~4 kez yazılır.
Kareler olay kuyruğuna girmez, diske/günlüğe yazılmaz; arayüz DEPO'yu yoklar. Önizleme kapalıyken hiçbir CDP çağrısı yapılmaz.
Deneme (19.12.2026): ekran dışı ve gizli Chrome'da kare geliyor; iş akışı yavaşlamıyor."""
import os
import threading
import time
from urllib.parse import urlparse

KARE_ARALIGI = 0.25                 # sn; depoya yazma sıklığı sınırı (sayfa başına)
YAPISKAN = 1.5                      # sn; gösterilen sayfa bu süre kare üretmeden başka sayfaya geçilmez
BOYUTLAR = {"kucuk": (480, 300), "buyuk": (720, 450)}


def destek():
    """Yalnız Windows masaüstünde (Linux sunucuda Xvfb var ama izleyen yok)."""
    return os.name == "nt"


def site_adi(url):
    h = (urlparse(url or "").hostname or "").lower()
    if not h or url.startswith(("about:", "chrome:", "data:")):
        return "Boş sayfa"
    if "luca.com.tr" in h:
        return "Luca"
    if "mihsap" in h:
        return "Mihsap"
    if h.endswith("gib.gov.tr"):
        return "GİB"
    if "sgk.gov.tr" in h:
        return "SGK"
    return h


def sag_alt(alan, en, boy, pay=12):
    """alan: (sol, üst, sağ, alt) çalışma alanı (görev çubuğu hariç). -> pencerenin (x, y) konumu."""
    sol, ust, sag, alt = alan
    return max(sol, sag - en - pay), max(ust, alt - boy - pay)


class Depo:
    """İş parçacıkları arası tek nokta. Kaynak = işçi adı ("Ana", "Luca 2. hesap", "Luca-3"); her kaynakta sayfa no -> son kare."""

    def __init__(self, saat=time.monotonic):
        self._kilit = threading.Lock()
        self._saat = saat
        self.acik = False
        self.boyut = "kucuk"
        self.surum = 0                              # aç/kapa/boyut değişince artar; işçiler esitle() ile yakalar
        self._kaynak = {}                           # ad -> {"sayfalar": {no: (sayac, b64, url, zaman)}, "mesgul", "not", "gizli"}
        self._sayac = 0

    def ayarla(self, acik=None, boyut=None):
        with self._kilit:
            if acik is not None:
                self.acik = bool(acik)
            if boyut in BOYUTLAR:
                self.boyut = boyut
            self.surum += 1
            if not self.acik:
                for k in self._kaynak.values():
                    k["sayfalar"].clear()

    def _k(self, ad):
        return self._kaynak.setdefault(ad, {"sayfalar": {}, "mesgul": False, "not": "", "zaman": 0.0})

    def koy(self, ad, sayfa_no, b64, url, gizli=False):
        if not self.acik:
            return
        with self._kilit:
            self._sayac += 1
            self._k(ad)["sayfalar"][sayfa_no] = (self._sayac, None if gizli else b64, url, self._saat())

    def mesgul_yaz(self, ad, mesgul):
        with self._kilit:
            k = self._k(ad)
            k["mesgul"] = bool(mesgul)
            k["zaman"] = self._saat()

    def not_yaz(self, ad, metin):
        with self._kilit:
            self._k(ad)["not"] = str(metin or "").strip().splitlines()[0][:120] if metin else ""

    def sil(self, ad, sayfa_no=None):
        with self._kilit:
            if ad not in self._kaynak:
                return
            if sayfa_no is None:
                self._kaynak.pop(ad, None)
            else:
                self._kaynak[ad]["sayfalar"].pop(sayfa_no, None)

    def kaynaklar(self):
        with self._kilit:
            return sorted(self._kaynak, key=lambda a: (a != "Ana", a))

    def son(self, secim=None, onceki=None):
        """Gösterilecek kare. secim: kaynak adı ya da None (otomatik: en yeni kare).
        onceki: bir önceki dönüşün (ad, sayfa_no) çifti — YAPISKAN süresince korunur (titreme olmasın).
        -> dict(ad, sayfa_no, sayac, b64, url, zaman, mesgul, not) ya da None."""
        with self._kilit:
            simdi = self._saat()
            adaylar = []
            for ad, k in self._kaynak.items():
                if secim and ad != secim:
                    continue
                for no, (sayac, b64, url, zaman) in k["sayfalar"].items():
                    adaylar.append((ad, no, sayac, b64, url, zaman, k["mesgul"], k["not"]))
            if not adaylar:
                if secim and secim in self._kaynak:
                    k = self._kaynak[secim]
                    return {"ad": secim, "sayfa_no": None, "sayac": 0, "b64": None, "url": "", "zaman": 0.0,
                            "mesgul": k["mesgul"], "not": k["not"]}
                return None
            if onceki:
                for a in adaylar:
                    if (a[0], a[1]) == tuple(onceki) and (not secim or a[0] == secim):
                        en_yeni = max(adaylar, key=lambda x: x[2])
                        if en_yeni is a or simdi - a[5] < YAPISKAN:
                            break
                else:
                    a = None
                if a is not None:
                    return dict(zip(("ad", "sayfa_no", "sayac", "b64", "url", "zaman", "mesgul", "not"), a))
            a = max(adaylar, key=lambda x: x[2])    # en yeni kare (ikinci Luca hesabı ana işçinin iş parçacığında çalışır: meşgul
                                                    # bayrağı ana işçide olsa da kare yan oturumdan gelir)
            return dict(zip(("ad", "sayfa_no", "sayac", "b64", "url", "zaman", "mesgul", "not"), a))


DEPO = Depo()


class SayfaIzleyici:
    """Bir işçinin tarayıcı bağlamındaki sayfaları izler. YALNIZ sahibi işçinin iş parçacığında çağrılır (sync Playwright kuralı).
    gizli_mi(url) -> bool: giriş ekranları gibi gösterilmeyecek sayfalar (kare yerine 'gizlendi' yazısı)."""

    def __init__(self, ad, ctx, depo=None, gizli_mi=lambda url: False):
        self.ad, self.ctx = ad, ctx
        self.depo = depo or DEPO
        self.gizli_mi = gizli_mi
        self._sayfalar = {}                         # id(pg) -> {"pg", "s" (cdp oturumu ya da None), "son"}
        self._surum = None
        self._boyut = None

    # ---- bağlam olayları
    def bagla(self, pg):
        try:
            if pg.is_closed() or id(pg) in self._sayfalar:
                return
            self._sayfalar[id(pg)] = {"pg": pg, "s": None, "son": 0.0}
            pg.on("close", lambda *_: self._kapandi(pg))
            if self.depo.acik and destek():
                self._baslat(self._sayfalar[id(pg)])
        except Exception:
            pass

    def _kapandi(self, pg):
        self._sayfalar.pop(id(pg), None)
        self.depo.sil(self.ad, id(pg))

    # ---- açma / kapama
    def esitle(self, zorla=False):
        """Depo ayarı değiştiyse tüm sayfalarda screencast'i başlatır/durdurur/yeniden boyutlar. Ucuz: çoğu çağrıda tek karşılaştırma."""
        if not zorla and self._surum == self.depo.surum:
            return
        self._surum = self.depo.surum
        acik = self.depo.acik and destek()
        for k in list(self._sayfalar.values()):
            if k["s"] is not None and (not acik or self._boyut != self.depo.boyut):
                self._durdur(k)
            if acik and k["s"] is None:
                self._baslat(k)
        self._boyut = self.depo.boyut
        if acik:
            self.ilk_kare()

    def ilk_kare(self):
        """Boşta duran sayfa kare üretmez: açılışta her sayfanın o anki görüntüsü tek seferlik alınır."""
        if not (self.depo.acik and destek()):
            return
        en, boy = BOYUTLAR.get(self.depo.boyut, BOYUTLAR["kucuk"])
        for k in list(self._sayfalar.values()):
            pg = k["pg"]
            try:
                if pg.is_closed() or k["s"] is None:
                    continue
                v = pg.viewport_size or {"width": 1280, "height": 900}
                olcek = min(en / max(1, v["width"]), boy / max(1, v["height"]), 1)
                r = k["s"].send("Page.captureScreenshot", {"format": "png", "clip": {"x": 0, "y": 0, "width": v["width"],
                                                                                     "height": v["height"], "scale": olcek}})
                url = pg.url
                self.depo.koy(self.ad, id(pg), r.get("data"), url, gizli=self._gizli(url))
            except Exception:
                pass

    def birak(self):
        for k in list(self._sayfalar.values()):
            self._durdur(k)
        self._sayfalar.clear()
        self.depo.sil(self.ad)

    def _gizli(self, url):
        try:
            return bool(self.gizli_mi(url))
        except Exception:
            return False

    def _baslat(self, k):
        pg = k["pg"]
        try:
            s = self.ctx.new_cdp_session(pg)
        except Exception:
            return

        def kare(prm):
            try:
                s.send("Page.screencastFrameAck", {"sessionId": prm["sessionId"]})
            except Exception:
                pass
            if not self.depo.acik:
                return
            simdi = time.monotonic()
            if simdi - k["son"] < KARE_ARALIGI:
                return
            k["son"] = simdi
            try:
                url = pg.url
            except Exception:
                url = ""
            self.depo.koy(self.ad, id(pg), prm.get("data"), url, gizli=self._gizli(url))

        en, boy = BOYUTLAR.get(self.depo.boyut, BOYUTLAR["kucuk"])
        try:
            s.on("Page.screencastFrame", kare)
            s.send("Page.startScreencast", {"format": "png", "maxWidth": en, "maxHeight": boy})
            k["s"] = s
        except Exception:
            try:
                s.detach()
            except Exception:
                pass

    def _durdur(self, k):
        s, k["s"] = k["s"], None
        if s is None:
            return
        for yontem in ("stop", "detach"):
            try:
                s.send("Page.stopScreencast") if yontem == "stop" else s.detach()
            except Exception:
                pass
        self.depo.sil(self.ad, id(k["pg"]))

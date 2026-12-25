"""Luca'da Claude'un komut.py ile verdiği işler (programın kendi Luca oturumunda; ayrı Chrome açılmadan).

İşlemler (istek["islem"]):
  durum   açık firma/dönem, açık Luca pencereleri ve çerçeveleri (firma seçmez)
  ekran   firmayı/dönemi seçer, istenirse bir çerçeveyi verilen Luca sayfasına götürür, ekran görüntüsü + çerçeve listesi
  js      firmayı/dönemi seçer, verilen çerçevede JavaScript çalıştırır, sonucu JSON olarak döndürür
  betik   firmayı/dönemi seçer, izinli klasördeki Python betiğinin calistir(b) işlevini çalıştırır

Güvenlik (kazaya karşı; kötü niyete karşı değil):
  - Her işlem firma + dönem seçer ve açık firmayı doğrular (yanlış firmada çalışmamak için).
  - Okuma kipinde (yazma=False) tarayıcıdan çıkan GET dışı istekler yalnız okuma desenine uyuyorsa geçer; diğerleri kesilir
    ve sonuçta listelenir. Yazma kipi istekte yazma=True VE programda 'Luca yazma izni' (ayarlar.json luca_yazma) açıkken olur.
  - Luca'nın onay/uyarı pencereleri kaydedilir; yalnız yazma kipinde ve diyalog='kabul' ise kabul edilir, yoksa reddedilir.
  - GET dışı her istek (şifre alanları maskeli) iş klasöründeki ag.jsonl'ye yazılır.
İş klasörü: %LOCALAPPDATA%\\KdvOnHazirlik\\luca-islem\\YYYY-AA\\<id>\\ (istek.json, betik kopyası, png'ler, ag.jsonl, sonuc.json).
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import ayar
import luca

KLASOR = ayar.VERI / "luca-islem"
BETIK_KLASORU = Path(__file__).resolve().parent.parent / "scripts" / "luca_betik"     # yalnız buradaki betikler çalışır
os.environ.setdefault("KDV_BETIK_KLASORU", str(BETIK_KLASORU))     # betikler kardeş betiği buradan yükler (Linux sunucuda D:\ yok)
ISLEMLER = ("durum", "ekran", "js", "betik", "gcb")      # gcb: GİB İnternet VD ihracat beyannamesi listesi (gib.py)
# okuma kipinde geçen GET dışı istekler (adres yolu + sorgu dizesi içinde aranır)
OKUMA_DESENI = re.compile(r"(validate|kontrol|check|liste|list|getir|get|rapor|report|jasper|\.jq|sorgu|ara(ma)?\b|combo|donem|takip|indir|view|goster|bul|search|load)",
                          re.I)
# Luca Bağlantı Merkezi (LucaProxy, yerel yardımcı): robotla SGK işleri (e-Bildirge, E-SGK) bu uca gider ve SGK'da geri alınamaz.
# Okuma kipinde yalnız bu salt okunur yollar geçer; gerisi (POST dahil) kesilir. Gövdesi (SGK şifreleri olabilir) günlüğe yazılmaz.
YEREL_HOSTLAR = ("localhost", "127.0.0.1", "::1", "[::1]")
YEREL_OKUMA_YOLLARI = ("/test.json",)
# Kullanıcı kararı 11.12.2026: Luca'nın GİB robotu (KDV1 109 "Sorgula" vb.) firma adına Dijital VD'ye girip elle doğrulama kodu
# istiyor; kullanılmaz. Robot (LucaProxy) yalnız SGK işlerinde, istekte açık "robot": "sgk" (komut.py luca --robot sgk) + yazma
# kipiyle, yalnız LucaProxy portuna ve — betikse — aşağıdaki SGK betikleriyle açılır. GİB ve SGK robotu aynı uca
# (/Luca/jqRequest.do) gittiğinden ayrım istek bayrağıyla yapılır.
ROBOT_PORT = luca.YEREL_YARDIMCI_PORT
SGK_BETIKLERI = ("esgk_rapor_sorgu.py", "sgk_ise_giris_pdf.py")


def robot_izni(istek):
    """İstek LucaProxy robotuna yazma isteği atabilir mi: robot == 'sgk', yazma kipi ve (betikse) SGK betiği."""
    if istek.get("robot") != "sgk" or not istek.get("yazma"):
        return False
    if istek.get("islem") == "betik":
        return Path(str(istek.get("dosya") or "")).name in SGK_BETIKLERI
    return istek.get("islem") in ("js", "ekran")


# Kullanıcı kararı 21.12.2026: Luca 'GİB e-Arşiv Entegrasyon' (gib_530) ekranındaki faturayı görüntüleme/indirme LucaProxy
# robotundan geçer (Luca.downloadPost -> localhost:15822/Luca/jqRequest.do?...&_u=ea530:view|download, gövdede userid/sifre).
# Yalnız bu iki işlem, istekte açık "robot": "gib530" ile, OKUMA kipinde (Luca'ya yazmaz) ve js/ekran işinde açılır.
# Diğer GİB robot işleri (list530, 109 Sorgula vb.) kapalı kalır.
GIB530_ISLEMLERI = ("ea530:view", "ea530:download")
GIB530_GOVDE_ALANLARI = frozenset({"userid", "sifre"})


def gib530_izni(istek):
    """İstek LucaProxy robotuna e-Arşiv (gib_530) görüntüle/indir isteği atabilir mi: robot == 'gib530', okuma kipi, js/ekran."""
    return istek.get("robot") == "gib530" and not istek.get("yazma") and istek.get("islem") in ("js", "ekran")


def gib530_istegi_mi(r, u):
    """Yerel istek yalnız izinli e-Arşiv görüntüle/indir isteği mi (yol, yöntem, port, tek _u, gövde alanları)."""
    if not (u.scheme == "http" and (u.hostname or "") == "localhost" and u.port == ROBOT_PORT and r.method == "POST"
            and u.path == "/Luca/jqRequest.do" and not u.params):
        return False
    degerler = parse_qs(u.query, keep_blank_values=True).get("_u", [])
    if len(degerler) != 1 or degerler[0] not in GIB530_ISLEMLERI:
        return False
    try:
        govde = r.post_data or ""
    except Exception:
        return False                                # çok parçalı/ikili gövde: alanları doğrulanamaz
    alanlar = parse_qs(govde, keep_blank_values=True)
    return bool(alanlar) and set(alanlar) <= GIB530_GOVDE_ALANLARI and all(len(v) == 1 for v in alanlar.values())


YAZMA_DESENI = re.compile(r"(kaydet|save|sil|delete|guncelle|update|insert|ekle|onay|gonder|send|kes|iptal|aktar)", re.I)
GIZLI_ALAN = re.compile(r'("?(?:[a-z_]*(?:sifre|parola|password|pass|kullanici_kodu|gib_kullanici)[a-z_]*)"?\s*[:=]\s*)("[^"]*"|[^&,}\s]*)', re.I)


class IslemHatasi(Exception):
    pass


def _maskele(metin):
    return GIZLI_ALAN.sub(lambda m: m.group(1) + '"***"', str(metin or ""))


def _kisa_url(u):
    p = urlparse(u)
    return f"{p.hostname or p.scheme}{p.path}"


def yazma_izni():
    try:
        return bool(ayar.ayarlari_oku().get("luca_yazma"))
    except Exception:
        return False


class Baglam:
    """Betiğe verilen nesne (b). Betik yalnız bunun üzerinden çalışmalı."""

    def __init__(self, ctx, pg, istek, klasor, gunluk, iptal):
        self.ctx, self.pg, self.luca = ctx, pg, luca
        self.istek, self.klasor, self._gunluk, self._iptal = istek, klasor, gunluk, iptal
        self.param = istek.get("param") or {}
        self.yazma = bool(istek.get("yazma"))
        self.robot = robot_izni(istek)              # LucaProxy robotuna (localhost:15822) yazma isteği: yalnız SGK, açık bayrakla
        self.gib530 = gib530_izni(istek)            # LucaProxy: yalnız e-Arşiv faturası görüntüle/indir (okuma kipi, 21.12.2026)
        self.sirket_id, self.donem_id, self.firma = str(istek.get("sirket_id") or ""), None, None
        self.ekranlar, self.diyaloglar, self.engellenen, self.yazma_istekleri, self.yeni_pencereler = [], [], [], 0, []
        self.notlar = []

    # ---- yardımcılar
    def gunluk(self, m):
        self.notlar.append(str(m)[:500])
        self._gunluk("    Luca: " + str(m)[:300])

    def cerceve(self, ad="frm3", sayfa=None):
        """'frm3' ya da iç içe 'frm3>adı' / 'frm3>#0' (sıra). sayfa: Luca sayfa sırası (0 ana pencere; açılır pencereler 1..)."""
        pg = self.sayfa(sayfa)
        parcalar = [p for p in str(ad or "").split(">") if p]
        if not parcalar:
            return pg.main_frame
        if sayfa in (None, 0):
            fr = luca._cerceve(pg, parcalar[0])
        else:
            fr = pg.frame(name=parcalar[0]) if parcalar[0] != "(ana)" else pg.main_frame
            if fr is None:
                raise IslemHatasi(f"{sayfa}. açılır pencerede '{parcalar[0]}' çerçevesi yok (ana çerçeve için '(ana)')")
        for p in parcalar[1:]:
            alt = fr.child_frames
            if p.startswith("#"):
                i = int(p[1:])
                if i >= len(alt):
                    raise IslemHatasi(f"'{ad}': {i}. alt çerçeve yok ({len(alt)} alt çerçeve var)")
                fr = alt[i]
            else:
                bul = [c for c in alt if c.name == p]
                if not bul:
                    raise IslemHatasi(f"'{ad}': '{p}' adlı alt çerçeve yok ({', '.join(c.name or '?' for c in alt)})")
                fr = bul[0]
        return fr

    def sayfalar(self):
        return [p for p in self.ctx.pages if not p.is_closed() and luca.HOST_DESENI.fullmatch(urlparse(p.url).hostname or "")]

    def sayfa(self, sira=None):
        if sira in (None, 0):
            return self.pg
        s = [p for p in self.sayfalar() if p is not self.pg]
        if sira - 1 >= len(s):
            raise IslemHatasi(f"{sira}. Luca açılır penceresi yok ({len(s)} açılır pencere var)")
        return s[sira - 1]

    def ekran(self, ad="ekran", sayfa=None):
        self._iptal_bak()
        yol = self.klasor / f"{len(self.ekranlar) + 1:02d}-{re.sub(r'[^0-9A-Za-z_-]', '_', ad)[:40]}.png"
        self.sayfa(sayfa).screenshot(path=str(yol), full_page=False, timeout=30_000)
        self.ekranlar.append(str(yol))
        return str(yol)

    def dogrula(self):
        """Her yazmadan hemen önce: açık firma/dönem bu işin firması mı."""
        return luca._acik_firma_dogrula(self.pg, self.sirket_id, self.donem_id)

    def bekle(self, sn):
        son = time.time() + sn
        while time.time() < son:
            self._iptal_bak()
            dilim = min(0.25, max(0, son - time.time()))
            # Playwright'ın kendi beklemesi: time.sleep istek süzgecini (ctx.route) de durdurur, sayfanın o sırada başlattığı istek
            # sunucuya gitmeden bekler (26.12.2026: KDV1 GİB sorguları "3 saniye içinde cevap vermedi" sanılıyordu)
            self._sayfa_bekle(dilim)

    def _sayfa_bekle(self, dilim):
        """Açık bir sayfada bekler. Hata fırlatmaz: gönderim/onaydan hemen sonraki bekleme kesilirse iş 'yapılmadı' sanılıp yinelenebilir."""
        son = time.time() + dilim
        try:
            sayfa = next((s for s in [self.pg] + self.sayfalar() if not s.is_closed()), None)
            if sayfa is not None:
                sayfa.wait_for_timeout(dilim * 1000)
        except Exception as e:
            if not getattr(self, "_bekle_uyarildi", False):
                self._bekle_uyarildi = True
                try:
                    self.gunluk(f"bekleme sırasında sayfa hatası: {type(e).__name__}: {str(e)[:150]}")
                except Exception:
                    pass
        time.sleep(max(0, son - time.time()))            # açık sayfa yoksa / hata olduysa süre yine dolar

    def dosya_yaz(self, ad, bayt):
        ad = re.sub(r"[^0-9A-Za-z_.-]", "_", str(ad))[:80] or "dosya"
        yol = self.klasor / ad
        yol.write_bytes(bayt if isinstance(bayt, (bytes, bytearray)) else str(bayt).encode("utf-8"))
        return str(yol)

    def _iptal_bak(self):
        if self._iptal():
            raise luca.Iptal("İptal edildi.")

    def cerceve_listesi(self):
        liste = []
        for i, p in enumerate([self.pg] + [x for x in self.sayfalar() if x is not self.pg]):
            for fr in p.frames:
                yol, f = [], fr
                while f.parent_frame is not None:
                    yol.append(f.name or "?")
                    f = f.parent_frame
                liste.append({"sayfa": i, "cerceve": ">".join(reversed(yol)) or "(ana)", "adres": _kisa_url(fr.url)})
        return liste


def _ag_korumasi(b, ag_dosyasi):
    """Tarayıcı bağlamına istek koruması kurar; kaldırma işlevini döner."""
    def yonlendir(route):
        r = route.request
        u = urlparse(r.url)
        if (u.hostname or "") in YEREL_HOSTLAR:      # yerel yardımcı (LucaProxy): Luca dalından önce, ayrı kural
            okuma = r.method in ("GET", "HEAD", "OPTIONS") and u.path in YEREL_OKUMA_YOLLARI
            robot = bool(b.yazma and b.robot and u.port == ROBOT_PORT)
            gib530 = bool(getattr(b, "gib530", False) and gib530_istegi_mi(r, u))
            gecti = bool(robot or gib530 or okuma or r.method == "OPTIONS")
            try:
                govde_uzunluk = len(r.post_data_buffer or b"")
            except Exception:
                govde_uzunluk = -1
            try:
                with open(ag_dosyasi, "a", encoding="utf-8") as g:
                    g.write(json.dumps({"zaman": time.strftime("%H:%M:%S"), "yontem": r.method, "adres": f"yerel:{u.port}{u.path}",
                                        "govde_uzunluk": govde_uzunluk, "gecti": gecti}, ensure_ascii=False) + "\n")
            except OSError:
                pass
            if not gecti:
                neden = ("gib530 izni yalnız e-Arşiv faturası görüntüle/indir isteğine (ea530:view/download)"
                         if getattr(b, "gib530", False) else "okuma kipi" if not b.yazma else
                         "robot bayrağı yok (LucaProxy robotu yalnız SGK işlerinde --yazma --robot sgk ile; GİB robotu kullanılmaz)"
                         if not b.robot else f"LucaProxy portu değil ({ROBOT_PORT} bekleniyor)")
                b.engellenen.append(f"{r.method} yerel:{u.port}{u.path} (LucaProxy; {neden})")
                return route.abort()
            if b.yazma and r.method not in ("GET", "HEAD", "OPTIONS"):
                b.yazma_istekleri += 1
            return route.continue_()
        if r.method in ("GET", "HEAD", "OPTIONS") or not luca.HOST_DESENI.fullmatch(urlparse(r.url).hostname or ""):
            # Luca dışı (ör. statik dosya, Google) ve GET istekleri: GET'te yazma deseni varsa okuma kipinde kesilir
            if r.method == "GET" and not b.yazma and r.resource_type not in ("script", "stylesheet", "image", "font", "media") and YAZMA_DESENI.search(urlparse(r.url).query + urlparse(r.url).path) \
                    and not OKUMA_DESENI.search(urlparse(r.url).path):
                b.engellenen.append(f"GET {_kisa_url(r.url)}")
                return route.abort()
            return route.continue_()
        try:
            govde = r.post_data or ""
        except Exception:
            govde = "(okunamadı)"
        hedef = urlparse(r.url).path + "?" + urlparse(r.url).query
        # Oturum süresi uzatma (Luca'nın 'Yenile' düğmesinin isteği): veri yazmaz, parola taşımaz; okuma kipinde de geçer
        yenileme = urlparse(r.url).path.endswith("/RenewSessionServlet") and govde.strip() == "renew=true&"
        izinli = b.yazma or yenileme or (OKUMA_DESENI.search(hedef) and not YAZMA_DESENI.search(hedef))
        try:
            with open(ag_dosyasi, "a", encoding="utf-8") as g:
                g.write(json.dumps({"zaman": time.strftime("%H:%M:%S"), "yontem": r.method, "adres": _maskele(r.url)[:400],
                                    "govde": _maskele(govde)[:3000], "gecti": bool(izinli)}, ensure_ascii=False) + "\n")
        except OSError:
            pass
        if not izinli:
            b.engellenen.append(f"{r.method} {_kisa_url(r.url)}")
            return route.abort()
        if b.yazma and not yenileme:
            b.yazma_istekleri += 1                  # yazma kipinde GET dışı her Luca isteği (belirsiz sonucu kaçırmamak için)
        return route.continue_()
    b.ctx.route("**/*", yonlendir)
    return lambda: b.ctx.unroute("**/*", yonlendir)


def _diyalog_dinle(b):
    kabul = b.yazma and b.istek.get("diyalog") == "kabul"

    def dinle(d):
        if not luca.HOST_DESENI.fullmatch(urlparse(d.page.url).hostname or "") and d.page.url != "about:blank":
            b.diyaloglar.append(f"{d.type} (Luca dışı sayfa): {d.message[:200]} → reddedildi")
            return d.dismiss()
        b.diyaloglar.append(f"{d.type}: {d.message[:300]}" + (" → KABUL" if kabul else " → reddedildi"))
        try:
            d.accept() if kabul else d.dismiss()
        except Exception:
            pass

    def yeni(p):
        b.yeni_pencereler.append(_kisa_url(p.url) or "about:blank")
        p.on("dialog", dinle)
        bagli.append(p)
    bagli = []
    for p in b.ctx.pages:
        p.on("dialog", dinle)
        bagli.append(p)
    b.ctx.on("page", yeni)

    def kaldir():
        for p in bagli:
            try:
                p.remove_listener("dialog", dinle)
            except Exception:
                pass
        try:
            b.ctx.remove_listener("page", yeni)
        except Exception:
            pass
    return kaldir


def _json(x):
    try:
        json.dumps(x, ensure_ascii=False)
        return x
    except (TypeError, ValueError):
        return str(x)


def calistir(ctx, istek, gunluk, iptal):
    """İşçi iş parçacığında çalışır. -> özet sözlüğü (durum.json'a girer; kısa tutulur)."""
    islem = istek.get("islem")
    if islem not in ISLEMLER:
        raise IslemHatasi(f"bilinmeyen Luca işlemi: {str(islem)[:20]}")
    pg = luca.luca_sayfasi(ctx)
    if pg is None or pg.frame(name="frm4") is None:
        raise luca.LucaHatasi("Luca penceresi açık değil")
    klasor = KLASOR / time.strftime("%Y-%m") / re.sub(r"[^0-9A-Za-z_-]", "", str(istek.get("id")))[:40]
    klasor.mkdir(parents=True, exist_ok=True)
    (klasor / "istek.json").write_text(json.dumps({k: v for k, v in istek.items() if k != "kod"}, ensure_ascii=False, indent=2), encoding="utf-8")
    if istek.get("kod"):
        (klasor / "kod.js").write_text(str(istek["kod"]), encoding="utf-8")
    b = Baglam(ctx, pg, istek, klasor, gunluk, iptal)
    yerel_izin = luca.yerel_ag_izni(ctx, urlparse(pg.url).hostname)    # numaralı auygsNN kökeni gelirse (açılışta auygs. verildi)
    if b.yazma and not yazma_izni():
        raise IslemHatasi("Luca yazma izni kapalı (programda Ayarlar > 'Luca yazma izni (Claude)')")
    ozet = {"islem": islem, "klasor": str(klasor), "yazma": b.yazma}
    if yerel_izin.startswith("HATA"):
        ozet["yerel_ag_izni"] = yerel_izin
    kaldir_d = _diyalog_dinle(b)
    kaldir_ag = lambda: None                        # noqa: E731
    sonuc = None
    try:
        if islem != "durum":                        # firma seçimi programın sınanmış kodu: ağ koruması ondan SONRA kurulur
            b.donem_id = luca.firma_sec(pg, b.sirket_id, int(istek["yil"]), int(istek["ay"]), gunluk, iptal)
            b.firma = b.dogrula()
        else:
            b.firma = luca.secili_firma(pg)
        kaldir_ag = _ag_korumasi(b, klasor / "ag.jsonl")
        if islem == "durum":
            sonuc = {"cerceveler": b.cerceve_listesi(), "yerel_ag_izni": yerel_izin}
            if istek.get("ekran"):
                b.ekran("durum")
        elif islem == "ekran":
            if istek.get("ac"):
                ac = str(istek["ac"]).lstrip("/")
                if "://" in ac or ".." in ac:
                    raise IslemHatasi("'ac' yalnız Luca içi göreli sayfa adı olabilir (ör. fisListesi.do?...)")
                fr = b.cerceve(istek.get("cerceve") or "frm3")
                adres = luca._taban(pg) + ac
                if "c_musteri_id" not in ac:
                    adres += ("&" if "?" in ac else "?") + "c_musteri_id=" + luca._musteri_id(pg)
                fr.goto(adres, timeout=60_000)
                b.bekle(float(istek.get("bekle") or 2))
            b.ekran(istek.get("ad") or "ekran", istek.get("sayfa"))
            sonuc = {"cerceveler": b.cerceve_listesi()}
        elif islem == "js":
            kod = str(istek.get("kod") or "")
            if not kod.strip():
                raise IslemHatasi("JavaScript kodu boş")
            fr = b.cerceve(istek.get("cerceve") or "frm3", istek.get("sayfa"))
            if b.yazma:
                b.dogrula()
            sonuc = fr.evaluate(kod, istek.get("param")) if istek.get("param") is not None else fr.evaluate(kod)
            if istek.get("ekran"):
                b.bekle(float(istek.get("bekle") or 1))
                b.ekran("sonra", istek.get("sayfa"))
        elif islem == "gcb":                        # GİB Dijital VD / İnternet VD: bilgi Luca'dan okunur, doğrulama kodunu kullanıcı yazar
            import gib
            importlib.reload(gib)                   # gib.py güncellenince program yeniden başlatılmadan geçerli olsun
            if b.yazma:
                raise IslemHatasi("gcb işlemi yalnız okuma kipinde çalışır")
            sonuc = gib.gcb(b, istek)
        elif islem == "betik":
            kaynak = Path(str(istek.get("dosya") or "")).resolve()
            if kaynak.parent != BETIK_KLASORU.resolve() or kaynak.suffix != ".py":
                raise IslemHatasi(f"betik yalnız {BETIK_KLASORU} klasöründen (.py) çalışır (verilen: {kaynak})")
            if not kaynak.is_file():
                raise IslemHatasi(f"betik dosyası yok: {kaynak}")
            kopya = klasor / kaynak.name
            shutil.copyfile(kaynak, kopya)
            ozet["betik_sha256"] = hashlib.sha256(kopya.read_bytes()).hexdigest()[:16]
            spec = importlib.util.spec_from_file_location(f"luca_betik_{istek.get('id')}", kopya)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if not callable(getattr(mod, "calistir", None)):
                raise IslemHatasi("betikte calistir(b) işlevi yok")
            sonuc = mod.calistir(b)
        ozet["durum"] = "bitti"
    except Exception as e:
        ozet["durum"] = "hata"
        ozet["hata"] = f"{type(e).__name__}: {str(e).splitlines()[0][:400] if str(e) else ''}"
        if b.yazma and b.yazma_istekleri:
            ozet["belirsiz"] = True                 # yazma isteği gitmiş olabilir: yeniden denemeden önce Luca'dan okunmalı
        try:
            b.ekran("hata")
        except Exception:
            pass
    finally:
        kaldir_d()
        try:
            kaldir_ag()
        except Exception:
            pass
    sonuc = _json(sonuc)
    (klasor / "sonuc.json").write_text(json.dumps({"ozet": ozet, "firma": b.firma, "sonuc": sonuc, "notlar": b.notlar,
                                                    "diyaloglar": b.diyaloglar, "engellenen": b.engellenen,
                                                    "yeni_pencereler": b.yeni_pencereler, "ekranlar": b.ekranlar},
                                                   ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    metin = json.dumps(sonuc, ensure_ascii=False, default=str)
    ozet.update({"acik_firma": b.firma, "sonuc_dosyasi": str(klasor / "sonuc.json"), "ekranlar": b.ekranlar[-5:],
                 "diyaloglar": b.diyaloglar[-5:], "engellenen": b.engellenen[-10:], "engellenen_sayisi": len(b.engellenen),
                 "yazma_istekleri": b.yazma_istekleri, "yeni_pencereler": b.yeni_pencereler[-5:],
                 "uyari": (f"{len(b.engellenen)} istek okuma kipinde kesildi: işlem tamamlanmamış olabilir" if b.engellenen else None),
                 "ozet": metin[:1500] + (" …(devamı sonuc.json'da)" if len(metin) > 1500 else "")})
    return ozet

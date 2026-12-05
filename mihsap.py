"""Mihsap (app.mihsap.com, mali müşavir paneli) sorguları — SALT OKUNUR.

Program kendi API çağrısı yapmaz, oturum anahtarını (token) okumaz: Mihsap ekranları adresle açılır, liste verisi sayfanın KENDİ
isteğinin yanıtından (page.expect_response) okunur. Yazma isteği gidemesin diye Mihsap API'sine GET dışında yalnız bilinen liste
uçları (POST) geçer; gerisi tarayıcıda kesilir. Entegratör kullanıcı/şifre bilgisi taşıyan yanıtlardan yalnız kimlik (id), program ve
ad alınır; yanıt hiçbir yere yazılmaz.

Sorgular (keşif 05.12.2026, Kirman Kasım 2026):
  mihsap_satis  Gelen Belgeler (bekleyen) + Arşivim (onaylı) Satış: Z raporları, firmanın 0 TL "Fatura" olarak yüklediği belgeler ve
                diğer kâğıt satış belgeleri indirilir  -> 01_Kaynaklar\\Z Raporları\\
  mihsap_alis   aynı listelerin Alış'ı: e-fatura / e-arşiv DIŞINDAKİ belgeler (fiş, kâğıt fatura) indirilir -> 01_Kaynaklar\\Alış Fişleri\\
  mihsap_ent    Entegratörler -> firmanın entegratörü (Nilvera, e-Logo…) -> Alış E-Fatura / Satış E-Fatura / E-Arşiv listesi
                (dönem + ertesi ayın 1-15'i): reddedilmiş / iptal faturalar ACİL uyarısıyla
Mihsap'ın okuduğu tutar ve tarih güvenilmez: Z raporlarında rakamlar PDF'ten okunur (kdv-genel skill'i).
"""
import calendar
import hashlib
import json
import os
import re
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlparse, parse_qs

import cikti
import emukellef
import luca

ADRES = "https://app.mihsap.com"
MIHSAP_HOST = "app.mihsap.com"
INDIRME_HOSTLARI = {"invoice.mihsap.com"}
IZINLI_POST = {"/api/mali-musavir/all-faturas", "/api/mali-musavir/mukelleflerWithBilgi", "/api/ui/listeBilgisi"}
EN_BUYUK_DOSYA = 40 * 1024 * 1024
VERI = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "KdvOnHazirlik"

SORGULAR = [
    ("mihsap_satis", "Mihsap Z Raporları / Satış Belgeleri"),
    ("mihsap_alis", "Mihsap Alış Fişleri (kâğıt belge)"),
    ("mihsap_ent", "Mihsap Entegratör Listesi (red / iptal)"),
]
ANAHTARLAR = {k for k, _ in SORGULAR}
AD = dict(SORGULAR)
BIRIM = {"mihsap_satis": "belge", "mihsap_alis": "belge", "mihsap_ent": "fatura"}
E_BELGE = {"E_FATURA", "EARSIV_FATURA"}
ENT_SEKMELERI = [("Alış E-Fatura", "alisFaturaListesi", "alis"), ("Satış E-Fatura", "satisFaturaListesiEfatura", "satis"),
                 ("E-Arşiv", "satisFaturaListesiEarsiv", "satis")]


class MihsapHatasi(Exception):
    pass


class MihsapOturumYok(MihsapHatasi):
    pass


class MihsapGirisHatasi(MihsapHatasi):
    """Kayıtlı bilgiyle giriş kabul edilmedi (aynı bilgiyle yeniden denenmez)."""


def _tl(v):
    try:
        return f"{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except (TypeError, ValueError):
        return "?"


def _iptal_bak(iptal):
    if iptal():
        raise luca.Iptal("iptal edildi")


# ================================================================ sayfa, oturum, koruma
def _mihsap_adresi_mi(url):
    p = urlparse(url or "")
    return p.scheme == "https" and (p.hostname or "") == MIHSAP_HOST and p.port in (None, 443)


def sayfa(ctx):
    for pg in ctx.pages:
        if not pg.is_closed() and _mihsap_adresi_mi(pg.url):
            return pg
    return ctx.new_page()


def _ekran_bekle(pg, sure=30000):
    """'giris' (giriş formu) ya da 'uygulama' (sol menü) — hangisi önce görünürse."""
    pg.wait_for_selector('input[placeholder="Şifre"], aside .ant-menu', state="visible", timeout=sure)
    return "giris" if pg.locator('input[placeholder="Şifre"]').first.is_visible() else "uygulama"


def oturum_var_mi(pg):
    if not _mihsap_adresi_mi(pg.url):
        pg.goto(ADRES, wait_until="domcontentloaded", timeout=45000)
    try:
        return _ekran_bekle(pg) == "uygulama"
    except Exception:
        return False


def giris(pg, kullanici, sifre):
    """Kayıtlı bilgiyle giriş. Kabul edilmezse MihsapGirisHatasi (mesaj giriş bilgisi içermez)."""
    if not _mihsap_adresi_mi(pg.url):
        pg.goto(ADRES, wait_until="domcontentloaded", timeout=45000)
    if _ekran_bekle(pg) == "uygulama":
        return
    if not _mihsap_adresi_mi(pg.url):              # şifre yalnız https://app.mihsap.com sayfasına yazılır
        raise MihsapHatasi("Mihsap giriş sayfası beklenen adreste değil")
    pg.fill('input[placeholder="Kullanıcı Adı"]', kullanici)
    pg.fill('input[placeholder="Şifre"]', sifre)
    pg.click('button[type="submit"]')
    try:
        pg.wait_for_selector("aside .ant-menu", state="visible", timeout=30000)
        return
    except Exception:
        pass
    uyari = ""
    try:
        loc = pg.locator(".ant-message-notice, .ant-notification-notice, .ant-form-item-explain-error, .ant-alert")
        if loc.count():
            uyari = loc.first.inner_text(timeout=2000).strip()
    except Exception:
        pass
    for parca in (sifre, kullanici):
        if parca:
            uyari = uyari.replace(parca, "***")
    uyari = uyari[:150]
    raise MihsapGirisHatasi("Mihsap girişi kabul edilmedi" + (f": {uyari}" if uyari else " (kullanıcı adı/şifre ya da ek doğrulama)"))


class Koruma:
    """Mihsap API'sine GET dışında yalnız IZINLI_POST geçer; gerisi kesilir (salt okunur güvence). with bloğuyla kullanılır."""

    def __init__(self, ctx, gunluk):
        self.ctx, self.gunluk, self.kesilen = ctx, gunluk, []
        self.desen = re.compile(r"^https?://([a-z0-9-]+\.)*mihsap\.com(:\d+)?/")

    def _yakala(self, route, request):
        yol = urlparse(request.url).path
        if request.method in ("GET", "HEAD", "OPTIONS") or (request.method == "POST" and yol in IZINLI_POST):
            route.continue_()
            return
        self.kesilen.append(f"{request.method} {yol}")
        self.gunluk(f"Mihsap: salt okunur koruma bir isteği kesti ({request.method} {yol}).")
        route.abort()

    def __enter__(self):
        self.ctx.route(self.desen, self._yakala)
        return self

    def __exit__(self, *a):
        try:
            self.ctx.unroute(self.desen, self._yakala)
        except Exception:
            pass
        return False


def _yanit(pg, kosul, eylem, sure=45000):
    """eylem() sırasında kosul(response) olan yanıtın JSON'u. Oturum düştüyse MihsapOturumYok."""
    try:
        with pg.expect_response(kosul, timeout=sure) as bilgi:
            eylem()
        r = bilgi.value
    except Exception as e:
        try:
            if _ekran_bekle(pg, 5000) == "giris":
                raise MihsapOturumYok("Mihsap oturumu yok (giriş ekranı açıldı)")
        except MihsapOturumYok:
            raise
        except Exception:
            pass
        raise MihsapHatasi(f"Mihsap ekranı beklenen yanıtı vermedi ({type(e).__name__})") from None
    if r.status in (401, 403):
        raise MihsapOturumYok(f"Mihsap oturumu yok (HTTP {r.status})")
    if r.status != 200:
        raise MihsapHatasi(f"Mihsap HTTP {r.status}")
    try:
        j = r.json()
    except Exception:
        raise MihsapHatasi("Mihsap yanıtı JSON değil") from None
    if isinstance(j, dict) and j.get("success") is False:
        raise MihsapHatasi("Mihsap hata döndürdü: " + re.sub(r"(?i)(şifre|sifre|password|token)\S*", "***",
                                                              str(j.get("hataMesaji") or j.get("errorCode") or ""))[:150])
    return j


def _yol(r):
    return urlparse(r.url).path


def _govde(r):
    try:
        return json.loads(r.request.post_data or "{}")
    except Exception:
        return {}


def _filtre(govde, alan_id):
    for v in govde.get("valueList") or []:
        if v.get("alanId") == alan_id:
            return v.get("values")
    return None


# ================================================================ mükellef eşleme
def vkn_bul(f):
    """Firmanın VKN'si: E-Mükellef mükellef listesinden (emukellef_id) — firmalar.json'da VKN tutulmuyor."""
    if f.get("vkn"):
        return str(f["vkn"]).strip()
    try:
        liste = json.loads((VERI / "mukellefler.json").read_text(encoding="utf-8")).get("liste", [])
    except (OSError, ValueError):
        liste = []
    for m in liste:
        if f.get("emukellef_id") is not None and str(m.get("id")) == str(f.get("emukellef_id")):
            return str(m.get("vkn") or "").strip()
    return ""


def mukellef_bul(pg, vkn):
    """Mihsap mükellef kaydı {'id','firmaUnvan','vergiNo','defterTuru'} ya da None. Liste Entegratörler ekranının kendi isteğinden."""
    j = _yanit(pg, lambda r: _yol(r) == "/api/mali-musavir/getMukellefler",
               lambda: pg.goto(ADRES + "/entegrator", wait_until="domcontentloaded", timeout=45000))
    for m in (j.get("sonucValue") or []):
        if vkn and vkn in (str(m.get("vergiNo") or "").strip(), str(m.get("vkn") or "").strip()):
            return {"id": m.get("id"), "firmaUnvan": m.get("firmaUnvan") or "", "vergiNo": m.get("vergiNo") or "",
                    "defterTuru": m.get("defterTuru") or "BILANCO"}
    return None


# ================================================================ belge listeleri (Gelen Belgeler + Arşivim)
def _sayfalari_topla(pg, ilk, kosul_sayfa):
    """Sayfalı listede kalan sayfaları sayfanın kendi 'sonraki sayfa' düğmesiyle gezer."""
    icerik = list(ilk.get("content") or [])
    son = ilk
    while not son.get("last", True) and (son.get("number", 0) + 1) < son.get("totalPages", 1):
        n = son.get("number", 0) + 1
        dugme = pg.locator("li.ant-pagination-next:visible").first
        j = _yanit(pg, lambda r, n=n: kosul_sayfa(r) and f"page={n}" in r.url, lambda: dugme.click())
        son = j.get("sonucValue") or {}
        icerik += list(son.get("content") or [])
    return icerik


def belge_listesi(pg, m, yon, arsiv, iptal, donem_bas=None):
    """Döner: (kayıtlar, not). yon: 'alis'|'satis'; arsiv: False -> bekleyenler, True -> Arşivim onaylananlar + iptal edilenler."""
    tur = "ALIS" if yon == "alis" else "SATIS"
    mid = str(m["id"])

    def kosul(r, onayli=None):
        if _yol(r) != "/api/mali-musavir/all-faturas" or r.request.method != "POST":
            return False
        g = _govde(r)
        if _filtre(g, 8) != [tur] or _filtre(g, 9) != [mid] or _filtre(g, 44) != [1 if arsiv else 0]:
            return False
        q = parse_qs(urlparse(r.url).query)
        return onayli is None or q.get("onayliMi") == [onayli]

    adres = f"{ADRES}/{'archives' if arsiv else 'documents'}/{m['defterTuru']}/{1 if yon == 'alis' else 2}/{mid}"
    tarih_notu = ""
    if not arsiv:
        j = _yanit(pg, kosul, lambda: pg.goto(adres, wait_until="domcontentloaded", timeout=45000))
        kayitlar = [dict(x, _liste="Bekleyen") for x in _sayfalari_topla(pg, j.get("sonucValue") or {}, kosul)]
    else:
        aralik = {}

        def kosul_onayli(r):
            ok = kosul(r, "true")
            if ok:
                aralik["v"] = _filtre(_govde(r), 37)
            return ok
        j = _yanit(pg, kosul_onayli, lambda: pg.goto(adres, wait_until="domcontentloaded", timeout=45000))
        kayitlar = [dict(x, _liste="Arşiv (onaylı)") for x in _sayfalari_topla(pg, j.get("sonucValue") or {}, lambda r: kosul(r, "true"))]
        if aralik.get("v"):
            tarih_notu = f"Arşiv listesi Mihsap'ın fatura tarihi süzgeciyle alındı ({' – '.join(map(str, aralik['v']))})."
            try:
                sbas = date.fromisoformat(str(aralik["v"][0])[:10])
            except (ValueError, IndexError):
                sbas = None
            if sbas is None or sbas > donem_bas:
                raise MihsapHatasi(f"Arşivim'in tarih süzgeci ({' – '.join(map(str, aralik['v']))}) dönemi kapsamıyor; "
                                   "onaylı belgeler eksik kalırdı (eski dönem: Mihsap'ta elle bakın)")
        _iptal_bak(iptal)
        sekme = pg.locator('[role="tab"]', has_text="İptal Edilenler").first
        if sekme.count():
            j = _yanit(pg, lambda r: kosul(r, "false"), lambda: sekme.click())
            kayitlar += [dict(x, _liste="Arşiv (iptal edilen)")
                         for x in _sayfalari_topla(pg, j.get("sonucValue") or {}, lambda r: kosul(r, "false"))]
    for x in kayitlar:
        if str(x.get("userFirmaBilgisiId")) != mid:
            raise MihsapHatasi("Mihsap listesinde başka mükellefe ait kayıt göründü; sonuç kullanılmadı")
    return kayitlar, tarih_notu


def _belge_tarihi(x):
    s = str(x.get("faturaTarihiStr") or "").strip()
    try:
        return datetime.strptime(s, "%d-%m-%Y").date() if s else None
    except ValueError:
        return None


def _yukleme_tarihi(x):
    try:
        return datetime.fromisoformat(str(x.get("insertDttm"))[:19]).date()
    except (TypeError, ValueError):
        return None


def _donem_ici(x, ay, yil):
    """(dönemde mi, not). Tarihli belge fatura tarihine göre; tarihsiz (ya da Mihsap'ın 0 TL okuduğu) belge yükleme tarihine göre:
    dönem başı – ertesi ayın 15'i (kullanıcı kararı 05.12.2026: tarihsiz belge yükleme tarihine göre döneme alınır)."""
    t, y = _belge_tarihi(x), _yukleme_tarihi(x)
    tarihsiz = t is None or (not x.get("toplamTutar") and y is not None and t == y)   # 0 TL ve tarih = yükleme günü: Mihsap okuyamamış
    if not tarihsiz:
        return (t.year, t.month) == (yil, ay), ""
    if y is None:
        return False, ""
    # yükleme penceresi: bu ayın 16'sı – ertesi ayın 15'i (her belge TEK döneme düşer)
    bas = date(yil, ay, 16)
    bit = date(yil + (ay == 12), ay % 12 + 1, 15)
    if bas <= y <= bit:
        return True, "tarihsiz (yükleme tarihine göre)" if t is None else "Mihsap tarihi okunamamış, 0 TL (yükleme tarihine göre alındı)"
    return False, ""


def _sinif(x, yon):
    """İndirilecek belge sınıfı ya da None (e-belgeler E-Mükellef'ten gelir, indirilmez)."""
    bt = str(x.get("belgeTuru") or "").upper()
    if bt in E_BELGE:
        return None
    if yon == "satis":
        if bt == "ZRAPORU":
            return "Z Raporu"
        if bt == "FATURA" and not x.get("toplamTutar"):
            return "Z Raporu adayi (Mihsap Fatura 0 TL)"
        return "Satis " + (bt.title() or "Belge")
    return "Alis " + {"FIS": "Fis", "FATURA": "Fatura"}.get(bt, bt.title() or "Belge")


def indir(url):
    """Belge dosyası (bayt). Yalnız https ve Mihsap belge sunucusu; yönlendirmede de denetlenir. Bağlantı günlüğe yazılmaz."""
    def denetle(u):
        p = urlparse(u)
        if p.scheme != "https" or (p.hostname or "") not in INDIRME_HOSTLARI:
            raise MihsapHatasi(f"izin verilmeyen indirme adresi ({p.hostname})")

    class Yonlendirme(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            denetle(newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    denetle(url)
    acici = urllib.request.build_opener(Yonlendirme())
    with acici.open(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r:
        bayt = r.read(EN_BUYUK_DOSYA + 1)
    if len(bayt) > EN_BUYUK_DOSYA:
        raise MihsapHatasi("belge dosyası çok büyük")
    if not bayt:
        raise MihsapHatasi("belge dosyası boş")
    return bayt


def uzanti(bayt, varsayilan=""):
    if bayt[:4] == b"%PDF":
        return ".pdf"
    if bayt[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if bayt[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if bayt[:4] in (b"II*\x00", b"MM\x00*"):
        return ".tif"
    return ".bin"                               # tanınmayan içerik: sunucunun verdiği uzantı kullanılmaz


def _kaydet(hedef, ad, bayt, uz, gunluk):
    """Klasörde AYNI içerikli dosya (hangi adla olursa olsun) varsa yazmaz. Döner: (yol, 'ayni'|'yeni'|'yeni_ad')."""
    ozet = hashlib.sha256(bayt).hexdigest()
    for p in hedef.iterdir():
        try:
            if p.is_file() and p.stat().st_size == len(bayt) and hashlib.sha256(p.read_bytes()).hexdigest() == ozet:
                return p, "ayni"
        except OSError:
            continue
    return cikti.belge_kaydet(hedef, ad, uz, bayt, gunluk=gunluk)


def _belge_sorgusu(anahtar, pg, f, m, ay, yil, gunluk, iptal):
    ad = AD[anahtar]
    yon = "satis" if anahtar == "mihsap_satis" else "alis"
    donem = f"{yil}-{ay:02d}"
    kayitlar, notlar = [], []
    for arsiv in (False, True):
        _iptal_bak(iptal)
        k, n = belge_listesi(pg, m, yon, arsiv, iptal, donem_bas=date(yil, ay, 1))
        kayitlar += k
        if n:
            notlar.append(n)
    alt = "Z Raporları" if yon == "satis" else "Alış Fişleri"
    kolonlar = ["Liste", "Belge türü", "No", "Mihsap tarihi", "Mihsap tutarı", "Karşı taraf", "Yüklenme", "Yükleyen", "Onay durumu",
                "Dosya", "Not"]
    satirlar, hatalar, e_say, iptal_edilen = [], [], 0, 0
    hedef = None
    for x in sorted(kayitlar, key=lambda x: (str(x.get("faturaTarihiStr") or "")[6:] + str(x.get("faturaTarihiStr") or "")[3:5]
                                              + str(x.get("faturaTarihiStr") or "")[:2], str(x.get("faturaNo") or ""))):
        _iptal_bak(iptal)
        ic, not_ = _donem_ici(x, ay, yil)
        if not ic:
            continue
        sinif = _sinif(x, yon)
        if sinif is None:
            e_say += 1
            continue
        if x.get("_liste") == "Arşiv (iptal edilen)":
            iptal_edilen += 1
        t = _belge_tarihi(x)
        dosya = ""
        bag = x.get("fileDownloadLink") or x.get("fileLink")
        if bag:
            try:
                bayt = indir(bag)
                uz = uzanti(bayt, x.get("orjDosyaTuru"))
                if hedef is None:
                    hedef = cikti.donem_klasoru(f["klasor"], yil, ay, "01_Kaynaklar", alt, gunluk=gunluk)
                tarih = f"{t:%d.%m.%Y}" if t else "tarih yok"
                karsi = cikti.temiz_ad(x.get("faturaFirmaAdi") or "", 40)
                dosya_adi = cikti.temiz_ad(f"{f['ad']} {donem} {sinif} {tarih} No {x.get('faturaNo') or '-'}"
                                           + (f" {karsi}" if yon == "alis" and karsi else "")
                                           + f" Mihsap {_tl(x.get('toplamTutar') or 0)} (M{x.get('id')})", 180)
                yol, durum = _kaydet(hedef, dosya_adi, bayt, uz, gunluk)
                dosya = yol.name + (" (zaten vardı)" if durum == "ayni" else "")
            except Exception as e:
                hatalar.append(f"{x.get('faturaNo') or x.get('id')}: {str(e).splitlines()[0][:80] if str(e) else type(e).__name__}")
                dosya = "İNDİRİLEMEDİ"
        else:
            dosya = "dosya bağlantısı yok"
        notlar_s = [s for s in (not_, "iptal edilmiş" if x.get("_liste") == "Arşiv (iptal edilen)" else "",
                                str(x.get("iptalSebebi") or "")) if s]
        satirlar.append([x.get("_liste"), sinif, x.get("faturaNo") or "", f"{t:%d.%m.%Y}" if t else "",
                         float(x.get("toplamTutar") or 0), x.get("faturaFirmaAdi") or "", str(x.get("insertDttm") or "")[:16].replace("T", " "),
                         x.get("sonIslemYapan") or "", x.get("onayDurumu") or "", dosya, "; ".join(notlar_s)])
    kapsam = f"{donem} (fatura tarihi; tarihsiz belgeler yükleme tarihine göre, ertesi ayın 15'ine kadar)"
    if not satirlar:
        mesaj = (f"Mihsap'ta bu dönem için indirilecek {'Z raporu / kâğıt satış belgesi' if yon == 'satis' else 'kâğıt alış belgesi'} yok"
                 + (f" ({e_say} e-belge E-Mükellef sorgularında)." if e_say else "."))
        return emukellef._sonuc(ad, kapsam, "kayit_yok", mesaj + (" " + " ".join(notlar) if notlar else ""), kolonlar)
    z = sum(1 for r in satirlar if r[1] == "Z Raporu")
    aday = sum(1 for r in satirlar if r[1].startswith("Z Raporu adayi"))
    if yon == "satis":
        mesaj = f"{len(satirlar)} belge: {z} Z raporu" + (f", {aday} Z raporu adayı (0 TL Fatura)" if aday else "") \
                + (f", {len(satirlar) - z - aday} diğer kâğıt satış belgesi" if len(satirlar) - z - aday else "") + "."
    else:
        mesaj = f"{len(satirlar)} kâğıt alış belgesi (fiş / fatura)."
    mesaj += f" Dosyalar: 01_Kaynaklar\\{alt}. Mihsap'ın okuduğu tutar/tarih güvenilmez: PDF'ten okuyun" \
             + (", ÖKC bildirimiyle karşılaştırın." if yon == "satis" else "; yanlış sekmeye yüklenmiş belge olabilir.")
    if iptal_edilen:
        mesaj += f" {iptal_edilen} belge Mihsap'ta iptal edilmiş."
    if hatalar:
        mesaj += f" UYARI: {len(hatalar)} belge indirilemedi ({'; '.join(hatalar[:3])})."
    if notlar:
        mesaj += " " + " ".join(notlar)
    return emukellef._sonuc(ad, kapsam, "veri" if not hatalar else "hata", mesaj, kolonlar, satirlar)


# ================================================================ entegratör listesi
def ent_araligi(ay, yil, bugun=None):
    """Dönem başı – ertesi ayın 15'i (bugünü geçmez)."""
    bugun = bugun or date.today()
    bas = date(yil, ay, 1)
    bit = date(yil + (ay == 12), ay % 12 + 1, 15)
    return bas, min(bit, max(bugun, date(yil, ay, calendar.monthrange(yil, ay)[1])))


def ent_araliklari(ay, yil, bugun=None):
    """Mihsap entegratör ekranı yalnız AYNI AY içinde aralık kabul eder: [dönem ayı], [ertesi ayın 1'i – 15'i (bugünü geçmez)]."""
    bas, bit = ent_araligi(ay, yil, bugun)
    ay_sonu = date(yil, ay, calendar.monthrange(yil, ay)[1])
    araliklar = [(bas, min(ay_sonu, bit))]
    if bit > ay_sonu:
        araliklar.append((ay_sonu + timedelta(days=1), bit))
    return araliklar


def _uyari_kutusu(pg):
    """Açılan Mihsap hata/uyarı kutusunun metni (varsa 'Tamam' ile kapatılır) ya da ''."""
    try:
        kutu = pg.locator(".ant-modal-confirm:visible").first
        if not kutu.count():
            return ""
        metin = kutu.inner_text(timeout=2000).replace("Tamam", "").strip()
        dugme = kutu.locator("button", has_text="Tamam").first
        if dugme.count():
            dugme.click()
        return " ".join(metin.split())[:200]
    except Exception:
        return ""


def _tarih_yaz(pg, yer_tutucu, deger):
    kutu = pg.locator(f'input[placeholder="{yer_tutucu}"]:visible').first
    kutu.click()
    kutu.press("Control+a")
    kutu.type(deger, delay=20)
    kutu.press("Enter")


def entegrator_listesi(pg, m, vkn, ay, yil, gunluk, iptal):
    mid = str(m["id"])
    unvan = quote(m["firmaUnvan"], safe="")
    j = _yanit(pg, lambda r: _yol(r) == f"/api/entegrator/userList/{mid}",
               lambda: pg.goto(f"{ADRES}/entegrator/{mid}/{unvan}", wait_until="domcontentloaded", timeout=45000))
    kullanicilar = [{"id": u.get("id"), "program": u.get("entegratorProgram") or "", "ad": u.get("entegratorAdi") or ""}
                    for u in (j.get("sonucValue") or []) if u.get("id") is not None]
    del j                                           # entegratör kullanıcı/şifre içerir: tutulmaz
    if not kullanicilar:
        return [], [], "Mihsap'ta bu mükellef için entegratör tanımlı değil."
    bas, bit = ent_araligi(ay, yil)
    satirlar, sorunlar = [], []
    for u in kullanicilar:
        _iptal_bak(iptal)
        adres = f"{ADRES}/taxpayers/entegratorFatura/{unvan}/{mid}/{u['id']}/{quote(u['program'], safe='')}/{quote(u['ad'], safe='')}"
        pg.goto(adres, wait_until="domcontentloaded", timeout=45000)
        try:
            pg.wait_for_selector(".ant-tabs-tab-btn", state="visible", timeout=30000)
        except Exception:
            if _ekran_bekle(pg, 5000) == "giris":
                raise MihsapOturumYok("Mihsap oturumu yok (giriş ekranı açıldı)")
            raise MihsapHatasi(f"{u['ad']} entegratör ekranı açılmadı")
        for sekme_adi, uc, yon in ENT_SEKMELERI:
            _iptal_bak(iptal)
            sekme = pg.locator(".ant-tabs-tab-btn", has_text=re.compile(rf"^\s*{re.escape(sekme_adi)}\s*$")).first
            if not sekme.count():
                sorunlar.append(f"{u['ad']}: '{sekme_adi}' sekmesi yok")
                continue
            sekme.click()
            pg.wait_for_timeout(600)
            for a_bas, a_bit in ent_araliklari(ay, yil):
                _iptal_bak(iptal)
                satirlar += _ent_sekme_sorgu(pg, u, sekme_adi, uc, yon, vkn, a_bas, a_bit)
    return kullanicilar, satirlar, "; ".join(sorunlar)


def _ent_sekme_sorgu(pg, u, sekme_adi, uc, yon, vkn, bas, bit):
    """Açık sekmede tek aralığın (aynı ay) sorgusu -> satırlar."""
    satirlar = []
    _tarih_yaz(pg, "Bitiş Tarihi", f"{bit:%d.%m.%Y}")        # önce bitiş: ileri aya geçerken başlangıç > bitiş olmasın
    _tarih_yaz(pg, "Başlangıç Tarihi", f"{bas:%d.%m.%Y}")
    _tarih_yaz(pg, "Bitiş Tarihi", f"{bit:%d.%m.%Y}")
    dugme = pg.locator("button:visible", has_text="Sorgula").first

    def kosul(r, uc=uc):
        q = parse_qs(urlparse(r.url).query)
        return (_yol(r) == f"/api/entegrator/{uc}" and q.get("userInfoId") == [str(u["id"])]
                and q.get("baslangicTarihi") == [f"{bas:%Y%m%d}"] and q.get("bitisTarihi") == [f"{bit:%Y%m%d}"])
    yakalanan = {}

    def kosul_kayit(r, kosul=kosul):
        ok = kosul(r)
        if ok:
            yakalanan["q"] = parse_qs(urlparse(r.url).query)
        return ok
    try:
        jj = _yanit(pg, kosul_kayit, lambda: dugme.click(), sure=120000)
    except MihsapOturumYok:
        raise
    except MihsapHatasi:
        uyari = _uyari_kutusu(pg)
        raise MihsapHatasi(f"{u['ad']} {sekme_adi}: {bas:%d.%m.%Y}–{bit:%d.%m.%Y} aralığıyla sorgu yanıtı alınamadı"
                           + (f" (Mihsap: {uyari})" if uyari else " (tarih aralığı ayarlanamamış olabilir)")) from None
    liste = jj.get("sonucValue") or []
    if isinstance(liste, dict):
        if not liste.get("last", True):
            raise MihsapHatasi(f"{u['ad']} {sekme_adi}: liste sayfalı geldi; tamamı okunamadı")
        liste = liste.get("content") or []
    for x in liste:
        taraf = x.get("aliciVknTckn") if yon == "alis" else x.get("saticiVknTckn")
        # e-Logo alış listesinde alıcı VKN boş geliyor (05.12.2026): bağ, mükellefin kendi entegratör kullanıcısıyla (userList/<id>)
        # kurulur; VKN DOLUYSA mükellefinkiyle aynı olmalı
        if taraf and str(taraf).strip() != vkn:
            raise MihsapHatasi(f"{u['ad']} {sekme_adi}: listede başka mükellefin faturası göründü; sonuç kullanılmadı")
        karsi_vkn = x.get("saticiVknTckn") if yon == "alis" else x.get("aliciVknTckn")
        karsi = x.get("saticiUnvanAdSoyad") if yon == "alis" else x.get("aliciUnvanAdSoyad")
        tutar = x.get("toplamTutar")
        satirlar.append([sekme_adi, u["ad"], x.get("belgeNumarasi") or "", x.get("ettn") or "", x.get("belgeTarihi") or "",
                         karsi_vkn or "", karsi or "", float(tutar) if isinstance(tutar, (int, float)) else "",
                         x.get("paraBirimi") or "", x.get("durum") or "", "Evet" if x.get("aktarilmisMi") else "Hayır"])
    return satirlar


def _ent_sorgusu(pg, f, m, vkn, ay, yil, gunluk, iptal):
    ad = AD["mihsap_ent"]
    bas, bit = ent_araligi(ay, yil)
    kapsam = f"Belge tarihi {bas:%d.%m.%Y} - {bit:%d.%m.%Y} (dönem + ertesi ayın 1-15'i)"
    kolonlar = ["Liste", "Entegratör", "Belge no", "ETTN", "Tarih", "Karşı taraf VKN", "Karşı taraf", "Tutar", "Para birimi", "Durum",
                "Mihsap'a aktarıldı"]
    kullanicilar, satirlar, sorun = entegrator_listesi(pg, m, vkn, ay, yil, gunluk, iptal)
    if not kullanicilar:
        return emukellef._sonuc(ad, kapsam, "kayit_yok", sorun, kolonlar)
    if not satirlar:
        return emukellef._sonuc(ad, kapsam, "kayit_yok", "Entegratörde bu aralıkta fatura yok." + (f" UYARI: {sorun}." if sorun else ""), kolonlar)
    red = [r for r in satirlar if re.search(r"red|ret\b|iptal|hata|itiraz", str(r[9]), re.I)]
    sorunlu = red + [r for r in satirlar if r not in red and not re.search(r"başarı|tamamlan|gönderil|kabul", str(r[9]), re.I)]
    say = {}
    for r in satirlar:
        say[r[0]] = say.get(r[0], 0) + 1
    mesaj = f"{len(satirlar)} fatura (" + ", ".join(f"{k} {v}" for k, v in say.items()) + f"); entegratör: {', '.join(u['ad'] for u in kullanicilar)}."
    if red:
        mesaj = (f"ACİL: {len(red)} reddedilmiş/iptal fatura: "
                 + "; ".join(f"{r[0]} {r[2]} {r[4]} {str(r[6])[:25]} ({r[9]})" for r in red[:6]) + (" …" if len(red) > 6 else "")
                 + ". KDV1 öncesi kayıtlarla (ETTN) karşılaştırın ve Açık Konular'a yazın. " + mesaj)
    diger = [r for r in sorunlu if r not in red]
    if diger:
        mesaj += f" {len(diger)} fatura sonuçlanmamış durumda ({', '.join(sorted({str(r[9]) for r in diger}))[:80]})."
    if sorun:
        mesaj += f" UYARI: {sorun}."
    return emukellef._sonuc(ad, kapsam, "veri", mesaj, kolonlar, satirlar)


# ================================================================ çalıştırma
def calistir(anahtar, ctx, f, ay, yil, gunluk, iptal=lambda: False):
    """Mihsap sorgusu -> sonuç sözlüğü (emukellef._sonuc biçimi). Oturum yoksa MihsapOturumYok."""
    ad = AD[anahtar]
    vkn = vkn_bul(f)
    if not vkn:
        return emukellef.calistirilmadi(ad, "Firmanın VKN'si bulunamadı (E-Mükellef mükellef listesi)")
    pg = sayfa(ctx)
    with Koruma(ctx, gunluk) as koruma:
        m = mukellef_bul(pg, vkn)
        if m is None:
            return emukellef.calistirilmadi(ad, f"Mihsap'ta bu VKN ({vkn}) ile mükellef yok")
        if anahtar == "mihsap_ent":
            s = _ent_sorgusu(pg, f, m, vkn, ay, yil, gunluk, iptal)
        else:
            s = _belge_sorgusu(anahtar, pg, f, m, ay, yil, gunluk, iptal)
        if koruma.kesilen:
            s["mesaj"] += f" (Salt okunur koruma {len(koruma.kesilen)} isteği kesti: {', '.join(koruma.kesilen[:3])}.)"
    return s

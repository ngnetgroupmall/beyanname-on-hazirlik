"""E-Mükellef sorguları (salt okunur; e-arşiv toplu sorgu, GİB'deki faturayı E-Mükellef'e alır).
Sorgular giriş yapılan Chrome sekmesinden, aynı siteyle sınırlı olarak gönderilir.

Her sorgu fonksiyonu bir sözlük döner:
    {sorgu, kapsam, durum: "veri" | "kayit_yok" | "hata" | "calistirilmadi", mesaj, kolonlar, satirlar, toplam, sorgu_zamani}
"kayit_yok" yalnız yanıt düzgün geldiğinde ve içinde gerçekten kayıt olmadığında verilir; beklenmedik
yanıt her zaman "hata"dır. Bir sorgunun hatası diğerlerini durdurmaz; oturum düşmüşse OturumYok yükselir.
"""
import base64
import io
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlencode, urlparse

# Adres ofise özeldir (https://<ofis>.emukellef.org); program açılışta ayarlardan okuyup adres_ayarla() ile verir (bkz. ayar.py).
# Tanımsızken hiçbir sayfayla eşleşmeyen, istek atılırsa hemen hata veren bir yer tutucudur.
ADRES = "https://adres-tanimsiz.invalid"
YONETIM = ADRES + "/emukellef/yonetim/"


def adres_ayarla(adres):
    """E-Mükellef adresini ('https://<sunucu>') ayarlar. Tarayıcı işçisi başlamadan ÖNCE çağrılır; çalışırken değiştirilmez
    (adres değişikliği programı yeniden başlatarak yapılır)."""
    global ADRES, YONETIM
    ADRES = str(adres).rstrip("/")
    YONETIM = ADRES + "/emukellef/yonetim/"


GIRIS_YOLU = "/emukellef/yonetim/giris"
AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
         "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
OKC_DETAY = "okc_bildirim_goruntule_detay/"
ISTEK_ARASI_SN = 0.3


class OturumYok(Exception):
    """E-Mükellef oturumu yok veya düşmüş."""


class ErisimEngeli(OturumYok):
    """E-Mükellef'in önündeki Cloudflare koruması programın isteğini engelledi (HTTP 403; giriş sorunu değil).
    OturumYok'un alt sınıfıdır: mevcut 'except OturumYok: raise' yolları onu da durdurmadan yukarı iletir ve
    yalnız E-Mükellef sorguları durur (Luca sürer). Bu koruma ATLATILMAZ; kullanıcıya gerçek neden gösterilir (17.12.2026)."""


ENGEL_MESAJI = ("E-Mükellef erişimi reddetti (HTTP 403). ‘Tarayıcıda elle giriş yap’ ile Chrome'u açın. "
                "Varsa site doğrulamasını tamamlayıp giriş yapın ve pencereyi açık bırakın. "
                "Engel sürerse E-Mükellef desteğine başvurun.")

# Son oturum denetiminde (oturum_var_mi) Cloudflare engeli görüldüyse ENGEL_MESAJI, görülmediyse None.
# Ana ve yan (Luca) işçi aynı iş parçacığında çalışır; tek bir modül değişkeni yeterlidir.
son_engel = None


# ================================================================ genel yardımcılar
def _simdi():
    return datetime.now().strftime("%d.%m.%Y %H:%M:%S")


def _sayi(v):
    """API'nin noktalı ondalık değeri ("11294.61" veya sayı) -> float. Okunamazsa None."""
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    s = str(v or "").strip()
    if not s:
        return 0.0
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def _kurus(x):
    """Decimal'e çevrilebilen değer -> 2 haneli float (yarım kuruş YUKARI; float round'un ikili kesir hatası olmasın)."""
    d = Decimal(str(x))
    if not d.is_finite():                           # nan / inf: quantize hata vermeden nan döndürür
        raise InvalidOperation(str(x))
    return float(d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _tr_sayi(v):
    """Türkçe biçimli tutar metni ("96.035,95", "3.500,00 TRY") -> float. Sayı gelirse olduğu gibi. Okunamazsa None.
    Binlik kuralı kdv_kar.sayi_coz ile aynıdır: virgülsüz "3.500" binliktir, "0.125" ondalıktır (25.12.2026)."""
    if isinstance(v, (int, float)):
        try:
            return _kurus(v)
        except InvalidOperation:                    # nan / inf
            return None
    s = str(v or "").strip()
    if not s or s.lower() == "null":
        return 0.0
    t = re.sub(r"[^\d,.\-]", "", s)
    if not t:
        return None
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?[1-9]\d{0,2}(\.\d{3})+", t):     # "3.500" = üç bin beş yüz
        t = t.replace(".", "")
    try:
        return _kurus(t)
    except InvalidOperation:
        return None


def _topla(degerler):
    try:
        return float(sum((Decimal(str(d)) for d in degerler if isinstance(d, (int, float))), Decimal("0")).quantize(Decimal("0.01")))
    except InvalidOperation:
        return None


def _okunamayan(satirlar, kolon_indisleri):
    return sum(1 for s in satirlar for i in kolon_indisleri if s[i] is None)


def _sonuc(sorgu, kapsam, durum, mesaj="", kolonlar=None, satirlar=None, toplam=None):
    return {"sorgu": sorgu, "kapsam": kapsam, "durum": durum, "mesaj": mesaj,
            "kolonlar": kolonlar or [], "satirlar": satirlar or [], "toplam": toplam,
            "sorgu_zamani": _simdi()}


def calistirilmadi(sorgu, neden):
    return _sonuc(sorgu, "", "calistirilmadi", neden)


def _baslik(sayfa):
    return {"X-Requested-With": "XMLHttpRequest", "Referer": YONETIM + sayfa, "Origin": ADRES}


def _giris_sayfasi_mi(url):
    # Dikkat: ÖKC penceresinin adresi de ".../modal/giris" ile biter; yalnız gerçek giriş sayfası sayılır.
    return urlparse(url).path.rstrip("/") == GIRIS_YOLU


def _oturum_kontrol(yanit):
    if _giris_sayfasi_mi(yanit.url):
        raise OturumYok("E-Mükellef oturumu yok veya düşmüş; tarayıcıda giriş yapın.")


def _bot_engeli_mi(r):
    """Yanıt Cloudflare engeli mi: 403 + 'cf-mitigated: challenge' (bot doğrulaması) ya da Cloudflare sunucusunun 403'ü."""
    if r.status != 403:
        return False
    h = r.headers
    return h.get("cf-mitigated", "").lower() == "challenge" or "cloudflare" in h.get("server", "").lower()


class _Yanit:
    def __init__(self, veri):
        self.status, self.url, self.headers, icerik = veri
        self._bayt = base64.b64decode(icerik)

    def body(self):
        return self._bayt

    def text(self):
        return self._bayt.decode("utf-8-sig", errors="replace")

    def json(self):
        return json.loads(self._bayt)


def _sekme(ctx, timeout):
    """Başka hizmetlerin sekmelerine dokunma. İlk açılışta sitenin yönlendirmesini izle."""
    for pg in ctx.pages:
        if pg.url.startswith(ADRES + "/"):
            return pg
    pg = next((t for t in ctx.pages if t.url == "about:blank"), None) or ctx.new_page()
    r = pg.goto(YONETIM + "dashboard", wait_until="domcontentloaded", timeout=timeout)
    if r and _bot_engeli_mi(r):
        raise ErisimEngeli(ENGEL_MESAJI)
    if not pg.url.startswith(ADRES + "/"):
        raise OturumYok("E-Mükellef sekmesi açılamadı.")
    return pg


def _tarayici_istegi(ctx, adres, *, timeout, headers=None, data=None):
    """Chrome çerezleri kendisi yönetir. PDF ve ZIP yanıtlarını da bayt olarak koru."""
    pg = _sekme(ctx, timeout)
    baslik = dict(headers or {})
    kaynak = baslik.pop("Referer", None)
    baslik.pop("Origin", None)
    veri = pg.evaluate("""async ([site, url, headers, referrer, body, timeout]) => {
        if (location.origin !== site || new URL(url).origin !== site)
            throw Error("E-Mükellef dışına istek gönderilemez.");
        const r = await fetch(url, {method: body === null ? "GET" : "POST",
            mode: "same-origin", cache: "no-store", headers, referrer: referrer || undefined,
            body, signal: AbortSignal.timeout(timeout)});
        const blob = await r.blob();
        const data = await new Promise((resolve, reject) => {
            const f = new FileReader();
            f.onload = () => resolve(f.result.split(",")[1]);
            f.onerror = () => reject(f.error);
            f.readAsDataURL(blob);
        });
        return [r.status, r.url, Object.fromEntries(r.headers), data];
    }""", [ADRES, adres, baslik, kaynak, data, timeout])
    return _Yanit(veri)


def _istek(fn, *a, **kw):
    """Kısa bekleme + 429/5xx için sınırlı tekrar. Cloudflare engelinde tekrar denenmez: ErisimEngeli."""
    for deneme in range(3):
        time.sleep(ISTEK_ARASI_SN)
        r = fn(*a, **kw)
        if _bot_engeli_mi(r):
            raise ErisimEngeli(ENGEL_MESAJI)
        if r.status == 429 or r.status >= 500:
            if deneme < 2:                          # son denemeden sonra beklemenin anlamı yok (yanıt zaten dönülecek)
                time.sleep(10 * (deneme + 1))
            continue
        return r
    return r


def _post(ctx, sayfa, yol, form, zaman_asimi=120_000):
    """form: sözlük veya (ad, değer) listesi (tekrarlı alanlar için)."""
    adres = yol if yol.startswith("http") else YONETIM + yol       # panel dışındaki (ajax/…) adresler tam yazılır
    r = _istek(_tarayici_istegi, ctx, adres, data=urlencode(form, doseq=True), timeout=zaman_asimi,
               headers={**_baslik(sayfa), "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
    _oturum_kontrol(r)
    if r.status != 200:
        raise RuntimeError(f"{yol}: HTTP {r.status}")
    return r


def _get(ctx, sayfa, yol, zaman_asimi=120_000):
    r = _istek(_tarayici_istegi, ctx, YONETIM + yol if not yol.startswith("http") else yol, headers=_baslik(sayfa), timeout=zaman_asimi)
    _oturum_kontrol(r)
    return r


def _ham_json(r, yol):
    try:
        return r.json()
    except Exception:
        if "SMMM Paneli" in r.text():
            raise OturumYok("E-Mükellef oturumu düşmüş; tarayıcıda yeniden giriş yapın.")
        raise RuntimeError(f"{yol}: JSON beklenirken başka yanıt geldi")


def _json(r, yol):
    j = _ham_json(r, yol)
    if not isinstance(j, dict) or "success" not in j:
        raise RuntimeError(f"{yol}: beklenmeyen yanıt yapısı")
    return j


def _tablo_json(r, yol):
    """DataTables yanıtı: {draw, recordsTotal, recordsFiltered, data:[...]}"""
    j = _ham_json(r, yol)
    if not isinstance(j, dict) or not isinstance(j.get("data"), list):
        raise RuntimeError(f"{yol}: liste beklenen yapıda gelmedi")
    toplam = j.get("recordsFiltered", j.get("recordsTotal"))
    if isinstance(toplam, int) and toplam != len(j["data"]):
        raise RuntimeError(f"{yol}: liste eksik geldi ({len(j['data'])}/{toplam})")
    return j["data"]


def _html_metin(v):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", str(v if v is not None else "")))).strip()


def _mesaj(j):
    d = j.get("data") if isinstance(j, dict) else None
    m = (d.get("msg") if isinstance(d, dict) else None) or (j.get("message") if isinstance(j, dict) else None)
    return _html_metin(m)


GIB_YETKI_YOK = re.compile(r"sözleşme\w*\s+bulunmamaktad|sorgulama\s+yapma\s+yetkiniz\s+yok", re.I)


def gib_yetki_yok(m):
    """GİB'in müşavire bu mükellef için sorgu İZNİ vermediğini söyleyen (kalıcı) yanıt mı: müşavir sözleşmesi yok / sorgulama yetkisi yok.
    Geçici hatalar (zaman aşımı, boş yanıt, gün bazında hata) bu sayılmaz. Bu durumda fatura belgeleri Luca'dan alınabilir (tarayici.py)."""
    return bool(GIB_YETKI_YOK.search(str(m or "")))


# 21.12.2026 (günlük incelemesi): GİB'in dönem sınırı, günlük rapor kotası ve telefon onayı yanıtları da beklemekle düzelmiyor
# (gelen e-arşivde 16 otomatik tekrarın hiçbiri düzelmedi; kota yanıtında tekrar kotayı da tüketir).
KALICI_HATA = re.compile(r"geçersiz veya eksik parametre|yetkiniz\s+yok|sözleşme\w*\s+bulunmamaktad|tanımlı değil"
                         r"|must be greater than the value of|maximum reporting limit|maksimum raporlama"
                         r"|telefon numarasını onaylaması", re.I)


def kalici_hata(m):
    """Yeniden denemekle düzelmeyecek hata mesajı mı (parametre hatası, yetki/sözleşme yok, firma tanımsız). Otomatik tekrar
    (tarayici._calistir_kaydet) bunları atlar; elle 'hatalıları tekrar dene' yine dener (11.12.2026)."""
    return bool(KALICI_HATA.search(str(m or "")))


def _gecici_hata(m):
    """E-Mükellef'in GİB'e bağlanırken yaşadığı geçici hatalar (bir kez tekrar denenir)."""
    return bool(re.search(r"güvenlik kodu|giriş yapılamad|zaman aşımı|timeout|tekrar deneyin", str(m or ""), re.I))


def _json_tekrarli(ctx, sayfa, yol, form):
    """success=false ve geçici hata mesajı gelirse 5 sn bekleyip bir kez daha dener."""
    j = _json(_post(ctx, sayfa, yol, form), yol)
    if not j.get("success") and _gecici_hata(_mesaj(j)):
        time.sleep(5)
        j = _json(_post(ctx, sayfa, yol, form), yol)
    return j


def _kayit_yok_mesaji(m):
    """Yanıt 'kayıt yok' anlamında mı. Yetki/sözleşme ve diğer kalıcı hata yanıtları ("…sözleşme bulunmamaktadır") aynı
    sözcükleri taşır ama kayıt yok DEĞİLDİR: sorgu yapılamamıştır (21.12.2026)."""
    m = str(m or "")
    if gib_yetki_yok(m) or KALICI_HATA.search(m):
        return False
    return bool(re.search(r"bulunama|bulunmamakta|bulunmuyor|kayıt yok|kayit yok", m, re.I))


def _tek_liste(d):
    """data içindeki listeyi bulur; birden fazla liste varsa belirsizlik hatası verir."""
    if isinstance(d, list):
        return d
    if not isinstance(d, dict):
        return None
    listeler = [v for k, v in d.items() if isinstance(v, list) and k != "mukellef"]
    if len(listeler) > 1:
        raise RuntimeError("Yanıtta birden fazla liste var; hangisinin kullanılacağı belirsiz.")
    return listeler[0] if listeler else None


def _genel_tablo(liste, atla=("secureId",)):
    """Yapısı önceden bilinmeyen liste -> kolonlar (tüm kayıtların anahtar birleşimi) + satırlar."""
    kolonlar = []
    for x in liste:
        if isinstance(x, dict):
            for k in x:
                if k not in atla and k not in kolonlar:
                    kolonlar.append(k)

    def deger(v):
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False)
        return _html_metin(v) if isinstance(v, str) else v
    return kolonlar, [[deger(x.get(k)) if isinstance(x, dict) else None for k in kolonlar] for x in liste]


def _sonraki_ay(ay, yil):
    return (1, yil + 1) if ay == 12 else (ay + 1, yil)


def oturum_var_mi(ctx, zaman_asimi=60_000):
    """Kimlik isteyen sayfaya sorar (yalnız sayfa adresine bakmak yetmez).
    Cloudflare engeli görülürse False döner ve son_engel'e ENGEL_MESAJI yazılır (oturum açık olsa bile program sorgu yapamaz)."""
    global son_engel
    son_engel = None
    try:
        r = _tarayici_istegi(ctx, YONETIM + "dashboard", timeout=zaman_asimi)
        if _bot_engeli_mi(r):
            son_engel = ENGEL_MESAJI
            return False
        if r.status != 200 or _giris_sayfasi_mi(r.url):
            return False
        return "Yönetim Paneli" in r.text()
    except ErisimEngeli as e:
        son_engel = str(e)
        return False
    except Exception:
        return False


def oturum_tani(ctx):
    """Giriş 'belirsiz' kaldığında tanı için: dashboard yanıtının durumu (giriş bilgisi içermez)."""
    try:
        r = _tarayici_istegi(ctx, YONETIM + "dashboard", timeout=15_000)
        ham = r.text()
        baslik = re.search(r"<title[^>]*>(.*?)</title>", ham, re.S | re.I)
        return (f"dashboard: HTTP {r.status}, yol={urlparse(r.url).path}, giriş formu={'var' if 'name=\"kul_adi\"' in ham else 'yok'}, "
                f"'Yönetim Paneli' metni={'var' if 'Yönetim Paneli' in ham else 'yok'}, "
                f"başlık={baslik.group(1).strip()[:80] if baslik else '-'}, "
                f"server={r.headers.get('server', '-')}, cf-mitigated={r.headers.get('cf-mitigated', '-')}")
    except Exception as e:
        return f"dashboard denemesi hata: {type(e).__name__}"


def odeme_ayi(ay, yil):
    """KDV dönemi -> KDV2 ödemesinin aranacağı ay (KDV1'in hazırlandığı ay)."""
    return _sonraki_ay(ay, yil)


# ================================================================ KDV2 ödeme
def kdv2_odeme(ctx, mid, ay, yil):
    o_ay, o_yil = odeme_ayi(ay, yil)
    sorgu = "KDV 2 Ödeme Sorgulama"
    kapsam = f"Ödeme ayı {AYLAR[o_ay - 1]} {o_yil}, vergi kodu 4017 (KDV tevkifatı)"
    sayfa = "emukellef/kdv2_sorgulama"
    yol = sayfa + "/sorgula"
    try:
        j = _json(_post(ctx, sayfa, yol, {"ay": f"{o_ay:02d}", "yil": str(o_yil), "id": str(mid), "vergikodu": "4017"}), yol)
        if not j.get("success"):
            return _sonuc(sorgu, kapsam, "hata", _mesaj(j) or "GİB yanıt vermedi")
        data = j.get("data")
        if not isinstance(data, dict) or "odemeleralindilar" not in data:
            return _sonuc(sorgu, kapsam, "hata", "Yanıtta ödeme listesi yok (yapı değişmiş olabilir).")
        kolonlar = ["Vergi dönemi", "Ödeme tarihi", "Tutar", "Belge no", "Ödeme türü", "Vergi dairesi", "Vergi"]
        satirlar = [[o.get("vergiDonemFormatted"), o.get("odemeTarihi"), _sayi(o.get("odemeMiktar")),
                     o.get("belgeNo"), o.get("odemeTuru"), o.get("vergiDairesiAdi"), o.get("vergiTurleri")]
                    for o in data["odemeleralindilar"] or []]
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", "Bu ödeme ayında 4017 ödemesi yok (geç/önceki ay ödemeleri bu sorguya girmez).", kolonlar)
        mesaj = f"{len(satirlar)} ödeme. Tutar damga vergisini (1048) içerebilir; KDV1 109'a yalnız KDV kısmı yazılır."
        if _okunamayan(satirlar, [2]):
            mesaj += " UYARI: okunamayan tutar var."
        return _sonuc(sorgu, kapsam, "veri", mesaj, kolonlar, satirlar, _topla(s[2] for s in satirlar))
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


# ================================================================ ÖKC (Z raporu)
class _TabloOkuyucu(HTMLParser):
    """<th> başlıklarını, <tr> satırlarının hücre metinlerini ve data-href değerlerini toplar."""

    def __init__(self):
        super().__init__()
        self.basliklar, self.satirlar = [], []
        self._satir, self._hucre, self._tur = None, [], None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tr":
            self._satir = {"hucreler": [], "hrefler": []}
        elif tag in ("td", "th"):
            self._tur, self._hucre = tag, []
        if self._satir is not None and a.get("data-href"):
            self._satir["hrefler"].append(a["data-href"])

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._tur:
            metin = re.sub(r"\s+", " ", "".join(self._hucre)).strip()
            if tag == "th":
                self.basliklar.append(metin)
            elif self._satir is not None:
                self._satir["hucreler"].append(metin)
            self._tur = None
        elif tag == "tr" and self._satir is not None:
            if self._satir["hucreler"]:
                self.satirlar.append(self._satir)
            self._satir = None

    def handle_data(self, data):
        if self._tur:
            self._hucre.append(data)


def _okc_detay_coz(href):
    parca = unquote(href.split(OKC_DETAY, 1)[1]).split("?")[0].strip()
    ham = base64.b64decode(parca + "=" * (-len(parca) % 4), validate=False)
    d = json.loads(ham.decode("utf-8"))
    if not isinstance(d, dict) or not isinstance(d.get("detayBilgi"), dict):
        raise ValueError("ÖKC detay verisi beklenen yapıda değil")
    return d


OKC_ALANLAR = [("okcfistutartutar", "Satış toplamı"), ("satisKdv0", "%0"), ("satisKdv1", "%1"),
               ("satisKdv8", "%8"), ("satisKdv10", "%10"), ("satisKdv18", "%18"), ("satisKdv20", "%20"),
               ("kdvToplam", "KDV toplamı"), ("bkkartodemetutar", "Kart"), ("nakitodemetutar", "Nakit"),
               ("yemekkcodemetutar", "Yemek kartı"), ("digerodemetutar", "Diğer ödeme"),
               ("faturatutartutar", "Fatura")]


def okc(ctx, mid, ay, yil):
    sorgu = "Yeni Nesil ÖKC Aylık Satış Rapor Bildirimleri"
    kapsam = f"Dönem {AYLAR[ay - 1]} {yil}"
    sayfa = "emukellef/yeni_nesil_okc_aylik_satis_rapor_bildirimleri"
    try:
        # Sorgu penceresinin açılışı (sayfadaki "Sorgula" düğmesinin yaptığı ilk istek)
        r = _get(ctx, sayfa, sayfa + f"/modal/giris?id={mid}")
        if r.status != 200:
            raise RuntimeError(f"ÖKC pencere açılışı: HTTP {r.status}")
        r = _post(ctx, sayfa, sayfa + "/okc_bildirim_goruntule", {"id": str(mid), "donemAy": f"{ay:02d}", "donemYil": str(yil)})
        html = r.text()
        okuyucu = _TabloOkuyucu()
        okuyucu.feed(html)
        if not any("Bildirim" in b for b in okuyucu.basliklar):
            metin = _html_metin(html)[:200]
            if _kayit_yok_mesaji(metin):
                return _sonuc(sorgu, kapsam, "kayit_yok", metin)
            return _sonuc(sorgu, kapsam, "hata", "Beklenen tablo gelmedi: " + (metin or "boş yanıt"))
        kolonlar = ["Bildirim zamanı", "Bildirim yöntemi", "Sicil no", "Rapor no"] + [ad for _, ad in OKC_ALANLAR]
        satirlar = []
        for s in okuyucu.satirlar:
            detay = next((h for h in s["hrefler"] if OKC_DETAY in h), None)
            if not detay:
                if len(s["hucreler"]) <= 1:   # "kayıt bulunamadı" gibi tek hücreli satır
                    continue
                raise ValueError("Detay bağlantısı olmayan ÖKC satırı: " + " | ".join(s["hucreler"])[:120])
            d = _okc_detay_coz(detay)
            b = d["detayBilgi"]
            h = s["hucreler"]
            satirlar.append([h[5] if len(h) > 5 else "", h[6] if len(h) > 6 else "", d.get("sicilNo") or "",
                             b.get("aylikSatisRaporNo") or ""] + [_sayi(b.get(k)) for k, _ in OKC_ALANLAR])
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", "Bu dönem için ÖKC bildirimi yok.", kolonlar)
        sayisal = list(range(4, len(kolonlar)))
        toplam = ["TOPLAM", "", "", ""] + [_topla(s[i] for s in satirlar) for i in sayisal]
        mesaj = f"{len(satirlar)} bildirim."
        if any(not s[2] for s in satirlar):
            mesaj += " Sicil no boş geldi; aynı cihazın tekrar bildirimi olabilir, kontrol edin."
        if _okunamayan(satirlar, sayisal):
            mesaj += " UYARI: okunamayan tutar var."
        return _sonuc(sorgu, kapsam, "veri", mesaj, kolonlar, satirlar, toplam)
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


# ================================================================ POS ve TÖDEB (aynı yapı)
def _pos_benzeri(ctx, sorgu, sayfa, yol, liste_anahtari, alanlar, mid, ay, yil, iptal):
    kapsam = f"{AYLAR[ay - 1]} {yil}"
    try:
        j = None
        for _ in range(2):
            j = _json(_post(ctx, sayfa, yol, {"mukellef_id": str(mid), "ay": f"{ay:02d}", "yil": str(yil)}), yol)
            if j.get("success") or iptal():
                break
            time.sleep(5)
        if not j.get("success"):
            m = _mesaj(j)
            if _kayit_yok_mesaji(m):
                return _sonuc(sorgu, kapsam, "kayit_yok", m)
            return _sonuc(sorgu, kapsam, "hata", "İki denemede de başarısız: " + (m or "GİB yanıt vermedi"))
        data = j.get("data")
        kolonlar = [ad for _, ad in alanlar] + ["Tutar"]
        if isinstance(data, dict) and liste_anahtari in data:        # eski yapı: arr_pos/arr_todeb, tutar 'toplam' (noktalı ondalık)
            satirlar = [[p.get(k) for k, _ in alanlar] + [_sayi(p.get("toplam"))] for p in data[liste_anahtari] or []]
        elif isinstance(data, dict) and isinstance(data.get("satirlar"), list):
            # yeni yapı (E-Mükellef, görüldü 21.12.2026): data.satirlar [{banka_vkn, banka_adi, uye_isyeri_no, tutar "4.139.647,45"}],
            # data.toplam (TR biçimli). Bulunamayan alan hata sayılır (sessiz boş kolon yok).
            yeni_ad = {"banka_adi": "banka_adi", "banka_vkn": "banka_vkn", "uye_isy": "uye_isyeri_no"}
            satirlar = []
            for p in data["satirlar"]:
                if not isinstance(p, dict):
                    return _sonuc(sorgu, kapsam, "hata", "Yanıtta satır yapısı bilinmiyor (yapı değişmiş olabilir).")
                satir = []
                for k, _ in alanlar:
                    k2 = yeni_ad.get(k.split("_", 1)[1], k)
                    if k2 not in p and k not in p:
                        return _sonuc(sorgu, kapsam, "hata", f"Yanıtta '{k2}' alanı yok (yapı değişmiş olabilir): {sorted(p)}")
                    satir.append(p.get(k2, p.get(k)))
                if str(p.get("tutar") or "").strip() == "":
                    return _sonuc(sorgu, kapsam, "hata", f"Yanıtta 'tutar' alanı yok/boş (yapı değişmiş olabilir): {sorted(p)}")
                satirlar.append(satir + [_tr_sayi(p.get("tutar"))])
            if data.get("toplam") not in (None, ""):        # GİB toplamı satır toplamıyla kuruşu kuruşuna (boş listede 0) tutmalı
                gib_toplam = _tr_sayi(data.get("toplam"))
                toplam = _topla(s[-1] for s in satirlar) if satirlar else 0.0
                if gib_toplam is None or toplam is None or \
                        Decimal(str(gib_toplam)).quantize(Decimal("0.01")) != Decimal(str(toplam)).quantize(Decimal("0.01")):
                    return _sonuc(sorgu, kapsam, "hata", f"Satır toplamı {toplam} ≠ GİB toplamı {data.get('toplam')} (yapı değişmiş olabilir).")
        else:
            return _sonuc(sorgu, kapsam, "hata", "Yanıtta liste yok (yapı değişmiş olabilir).")
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", "Bu ay kayıt yok.", kolonlar)
        mesaj = f"{len(satirlar)} satır." + (" UYARI: okunamayan tutar var." if _okunamayan(satirlar, [len(alanlar)]) else "")
        return _sonuc(sorgu, kapsam, "veri", mesaj, kolonlar, satirlar, _topla(s[-1] for s in satirlar))
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


def pos(ctx, mid, ay, yil, iptal=lambda: False):
    return _pos_benzeri(ctx, "Toplu POS Sorgulama", "emukellef/gib_pos_bilgileri", "emukellef/gib_pos_bilgileri/sorgula",
                        "arr_pos", [("pos_banka_adi", "Banka"), ("pos_banka_vkn", "Banka VKN"), ("pos_uye_isy", "Üye işyeri no")],
                        mid, ay, yil, iptal)


def todeb(ctx, mid, ay, yil, iptal=lambda: False):
    return _pos_benzeri(ctx, "TÖDEB Bilgileri", "todeb_bilgileri", "todeb_bilgileri/sorgula",
                        "arr_todeb", [("todeb_banka_adi", "Kuruluş"), ("todeb_banka_vkn", "Kuruluş VKN"), ("todeb_uye_isy", "Üye işyeri no")],
                        mid, ay, yil, iptal)


# ================================================================ 109 sorumlu sıfatıyla ödenen KDV
def _s109_tutar(v):
    """109 listesindeki 'odenen' -> float; boş / null / okunamayan None (boş tutar 0 sayılıp toplam satırı sanılmasın)."""
    if v is None or (isinstance(v, str) and (not v.strip() or v.strip().lower() == "null")):
        return None
    return _tr_sayi(v)


def _s109_toplam_ayir(satirlar):
    """E-Mükellef 109 listesinin SON satırı ödeme değil GİB'in toplam satırıdır: tarihi, vergi dairesi ve tahsil şekli boş, tutarı
    tarihli ödemelerin toplamı (kayıtlı 10 sonucun 10'unda böyle, ör. 292,76 + 2.469,75 = 2.762,51; 25.12.2026). Bu satır ödeme
    sayılınca toplam iki katı çıkıyordu. Yalnız kuruşu kuruşuna doğrulanan toplam satırı listeden ayrılır; doğrulanamayan
    tarihsiz satıra dokunulmaz, sayısı döner. Döner: (satırlar, ayrılan toplam satırının tutarı | None, kalan tarihsiz satır sayısı)."""
    def bos(v):
        return not str(v if v is not None else "").strip()
    tarihsiz = [r for r in satirlar if bos(r[0])]
    son = satirlar[-1]
    if len(satirlar) >= 2 and len(tarihsiz) == 1 and tarihsiz[0] is son and bos(son[2]) and bos(son[3]) \
            and all(isinstance(r[1], (int, float)) for r in satirlar):
        odemeler = _topla(r[1] for r in satirlar[:-1])
        if odemeler is not None and Decimal(str(odemeler)).quantize(Decimal("0.01")) == Decimal(str(son[1])).quantize(Decimal("0.01")):
            return satirlar[:-1], son[1], 0
    return satirlar, None, len(tarihsiz)


def sorumlu_109(ctx, mid, ay, yil):
    s_ay, s_yil = _sonraki_ay(ay, yil)
    sorgu = "109 - Sorumlu Sıfatıyla Ödenen KDV"
    kapsam = f"{AYLAR[ay - 1]} {yil} - {AYLAR[s_ay - 1]} {s_yil} aralığı"
    sayfa = "emukellef/sorumlu_sifatiyla_odenen_kdv"
    yol = sayfa + "/toplu_sorgula"
    try:
        j = _json_tekrarli(ctx, sayfa, yol, {"id": str(mid), "baslangic_ay": f"{ay:02d}", "baslangic_yil": str(yil),
                                              "bitis_ay": f"{s_ay:02d}", "bitis_yil": str(s_yil)})
        data = j.get("data") if isinstance(j.get("data"), dict) else {}
        liste = data.get("list")
        if not j.get("success") or not isinstance(liste, list):
            m = _mesaj(j)
            if data.get("notfound") or _kayit_yok_mesaji(m):
                return _sonuc(sorgu, kapsam, "kayit_yok", m or "Kayıt yok.")
            return _sonuc(sorgu, kapsam, "hata", m or "Beklenmeyen yanıt.")
        kolonlar = ["Ödeme tarihi", "Tutar", "Vergi dairesi", "Tahsil şekli"]
        liste = [x if isinstance(x, dict) else {} for x in liste]
        satirlar = [[x.get("odemeTarihi"), _s109_tutar(x.get("odenen")), x.get("vdKodu"), x.get("thsSekli")] for x in liste]
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", "Kayıt yok.", kolonlar)
        satirlar, toplam_satiri, tarihsiz = _s109_toplam_ayir(satirlar)
        mesaj = (f"{len(satirlar)} ödeme. KDV1 109 satırına hangi ödemenin yazılacağını ödeme tarihine göre seçin; "
                 "KDV2 ödeme sorgusundaki ödemeyle aynısı olabilir, iki kez saymayın.")
        if toplam_satiri is not None:
            mesaj += f" GİB'in toplam satırı ({_tl_yaz(toplam_satiri)}) ödemelerin toplamıyla tutuyor; ödeme sayılmadı, listeden ayrıldı."
        if tarihsiz:
            mesaj += (f" UYARI: {tarihsiz} tarihsiz satır var (GİB'in toplam satırı olabilir ama tutarı tarihli ödemelerin toplamına eşit "
                      "değil ya da doğrulanamadı); toplama katıldı, toplamı ödeme tarihli satırlardan doğrulayın.")
        if _okunamayan(satirlar, [1]):
            mesaj += " UYARI: okunamayan tutar var; toplam KISMİ (okunamayan satır toplamda yok)."
        return _sonuc(sorgu, kapsam, "veri", mesaj, kolonlar, satirlar, _topla(s[1] for s in satirlar))
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


# ================================================================ SGK 6661 asgari ücret desteği
# Ekran: emukellef/sgk_6661_asgari_destek ("Sorgulamalar uyg.sgk.gov.tr/IsverenSistemi üzerinden yapılmaktadır"). İstek SGK şubesi
# (işyeri) başına ve yıllıktır. Şube listesinde mükellef numarası yoktur: firma ÜNVANLA eşlenir ve mükellef listesindeki SGK şube
# sayısıyla doğrulanır; tutmuyorsa sorgu yapılmaz. Mükellefin SGK ayrıntı penceresi (SGK şifreleri orada) AÇILMAZ.
SGK6661 = "SGK 6661 Asgari Ücret Desteği"
SGK6661_KOLON = ["Sicil no", "Şube", "Yıl", "Ay", "Faydalanılan gün", "Destek tutarı", "Tahsilat tarihi"]


def _ing_sayi(v):
    """İngilizce biçimli tutar ("2,539.80 TL") -> float. Biçim tam beklenen gibi değilse None (yanlış okumaktansa okunamadı)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    m = re.fullmatch(r"\s*(-?(?:\d{1,3}(?:,\d{3})+|\d+))\.(\d{2})\s*(?:TL|TRY|₺)?\s*", str(v or ""), re.I)
    return round(float(m.group(1).replace(",", "") + "." + m.group(2)), 2) if m else None


def _tl_yaz(v):
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _unvan_norm(s):
    """Ünvan karşılaştırması için: boşluk/NBSP tek boşluk; harf büyüklüğü ve Türkçe İ/I/ı/i ayrımı yok sayılır."""
    t = re.sub(r"\s+", " ", unescape(str(s or "")).replace("\xa0", " ")).strip().casefold()
    return t.replace("i\u0307", "i").replace("ı", "i")


def _mukellef_sgk(ctx, mid):
    """Mükellef listesinden (ünvan, E-Mükellef'te tanımlı SGK şube sayısı). Şube sayısı okunamazsa None.
    Aynı ünvanlı birden fazla mükellef varsa hata verir (şubeler ünvanla eşlendiğinden ayırt edilemez)."""
    yol = "mukellef/datatable"
    j = _ham_json(_post(ctx, "mukellef", yol, [("draw", "1"), ("start", "0"), ("length", "5000"), ("durum", "1")]), yol)
    if not isinstance(j, dict) or not isinstance(j.get("data"), list):
        raise RuntimeError("Mükellef listesi beklenen yapıda gelmedi.")
    satirlar = [s for s in j["data"] if isinstance(s, list) and len(s) >= 4]
    sgk_kolon = next((i for s in satirlar for i, c in enumerate(s) if "tab=sgk" in str(c)), None)    # SGK şube sayısı sütunu
    unvanlar, bulunan = [], None
    for s in satirlar:
        u = re.search(r'data-copy="([^"]*)"', str(s[1]))
        unvan = unescape(u.group(1)) if u else _html_metin(s[1])
        unvanlar.append(_unvan_norm(unvan))
        m = re.search(r"""value=['"]?(\d+)""", str(s[0]))
        if not m or int(m.group(1)) != int(mid):
            continue
        sayi = None
        if sgk_kolon is not None and sgk_kolon < len(s):
            h = _html_metin(s[sgk_kolon])
            sayi = int(h) if h.isdigit() else (0 if h in ("—", "-", "") else None)
        bulunan = (unvan, sayi)
    if bulunan is None:
        raise RuntimeError("Firma E-Mükellef'in aktif mükellef listesinde bulunamadı.")
    if not _unvan_norm(bulunan[0]) or unvanlar.count(_unvan_norm(bulunan[0])) != 1:
        raise RuntimeError("E-Mükellef'te bu ünvanla birden fazla mükellef var (ya da ünvan boş); SGK şubeleri ünvanla eşlendiğinden ayırt "
                           "edilemiyor. '6661 Sayılı Asgari Destek' ekranından elle sorgulayın.")
    return bulunan


def _sgk_subeleri(ctx):
    """E-Mükellef'te tanımlı tüm SGK şubeleri (aktif + pasif): [{id, unvan, ad, aktif}]."""
    yol = ADRES + "/emukellef/ajax/sgk_sube_filtre"

    def liste(form):
        j = _json(_post(ctx, "emukellef/sgk_6661_asgari_destek", yol, form), "sgk_sube_filtre")
        d = j.get("data")
        if not j.get("success") or not isinstance(d, dict) or not isinstance(d.get("list"), list):
            raise RuntimeError("SGK şube listesi alınamadı.")
        if any(not isinstance(x, dict) or x.get("id") in (None, "") for x in d["list"]):
            raise RuntimeError("SGK şube listesi beklenen yapıda değil.")
        return d["list"]
    aktif = {str(x["id"]) for x in liste([("sube_durum", "1")])}
    tum = []
    for x in liste([]):
        ad = re.search(r"<small[^>]*>(.*?)</small>", str(x.get("content") or ""), re.S)
        tum.append({"id": str(x["id"]), "unvan": str(x.get("unvan") or ""), "ad": _html_metin(ad.group(1)) if ad else "",
                    "aktif": str(x["id"]) in aktif})
    if not aktif <= {x["id"] for x in tum}:
        raise RuntimeError("SGK şube listeleri birbirini tutmuyor (aktif şube tüm listede yok).")
    return tum


def asgari_destek(ctx, mid, ay, yil, iptal=lambda: False):
    """6661 sayılı Kanun asgari ücret desteği: firmanın AKTİF SGK şubeleri için dönem yılının aylık listesi.
    Ocak döneminde, Ocak'ta mahsup edilen Aralık desteği için önceki yıl da sorgulanır."""
    sorgu, kolonlar = SGK6661, SGK6661_KOLON
    yillar = [yil - 1, yil] if ay == 1 else [yil]
    donem = f"{AYLAR[ay - 1]} {yil}"
    kapsam = f"{' ve '.join(str(y) for y in yillar)} yılı (dönem {donem}); SGK İşveren Sistemi, aktif şubeler"
    sayfa = "emukellef/sgk_6661_asgari_destek"
    yol = sayfa + "/toplu_sorgula"
    try:
        unvan, beklenen = _mukellef_sgk(ctx, mid)
        hedef = _unvan_norm(unvan)
        benim = [x for x in _sgk_subeleri(ctx) if _unvan_norm(x["unvan"]) == hedef]
        if beklenen is None:                        # doğrulama yapılamıyorsa sorgu da yapılmaz (yanlış firmanın verisi alınmasın)
            return _sonuc(sorgu, kapsam, "hata", "Firmanın SGK şubeleri doğrulanamadı: mükellef listesinde SGK şube sayısı okunamadı. "
                          "E-Mükellef'te '6661 Sayılı Asgari Destek' ekranından elle sorgulayın.", kolonlar)
        if len(benim) != beklenen:
            return _sonuc(sorgu, kapsam, "hata", f"Firmanın SGK şubeleri eşleştirilemedi: mükellef listesinde {beklenen} SGK şubesi görünüyor, ünvanla "
                          f"{len(benim)} şube bulundu. E-Mükellef'te '6661 Sayılı Asgari Destek' ekranından elle sorgulayın.", kolonlar)
        if not benim:
            return _sonuc(sorgu, kapsam, "kayit_yok", "E-Mükellef'te bu firma için SGK şubesi (işyeri) tanımlı değil.", kolonlar)
        aktif = [x for x in benim if x["aktif"]]
        pasif = [x["ad"] or x["id"] for x in benim if not x["aktif"]]
        pasif_notu = f" {len(pasif)} pasif şube sorgulanmadı ({', '.join(pasif[:5])})." if pasif else ""
        if not aktif:
            return _sonuc(sorgu, kapsam, "kayit_yok", "Firmanın aktif SGK şubesi yok." + pasif_notu, kolonlar)
        satirlar, bos, hatalar, iptal_edildi = [], [], [], False
        for sube in aktif:
            for y in yillar:
                if iptal():
                    iptal_edildi = True
                    break
                etiket = f"{sube['ad'] or sube['id']} {y}"
                try:
                    j = _json_tekrarli(ctx, sayfa, yol, {"sgk_id": sube["id"], "donem_yil": str(y)})
                except OturumYok:
                    raise
                except Exception as e:              # bir şubenin isteği düşerse eldeki satırlar kaybolmasın
                    hatalar.append(f"{etiket}: {str(e)[:150]}")
                    continue
                data, m = j.get("data"), _mesaj(j)
                if j.get("success") is True and isinstance(data, list):
                    if any(not isinstance(x, dict) for x in data):
                        hatalar.append(f"{etiket}: satırlar beklenen yapıda değil")
                        continue
                    if any(_unvan_norm(x.get("unvan")) != hedef for x in data):
                        hatalar.append(f"{etiket}: yanıttaki ünvan firmayla aynı değil; sonuç kullanılmadı")
                        continue
                    if not data:
                        bos.append(etiket)
                    for x in data:
                        gun = str(x.get("faydalanilan_gun_sayisi") or "").strip()
                        tarih = str(x.get("tahsilat_tarihi") or "").strip()
                        t = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", tarih)
                        satirlar.append([str(x.get("sicil_no") or ""), str(x.get("sube_adi") or sube["ad"]), str(x.get("yil") or ""),
                                         str(x.get("ay") or "").zfill(2), int(gun) if gun.isdigit() else gun, _ing_sayi(x.get("destek_tutari")),
                                         f"{t.group(1)}.{t.group(2)}.{t.group(3)}" if t else tarih])
                elif isinstance(data, dict) and data.get("notfound") is True:
                    bos.append(etiket)                  # şubenin o yıl kaydı yok (hata değil); yalnız sunucunun kendi işaretiyle
                else:
                    hatalar.append(f"{etiket}: {m or 'beklenmeyen yanıt'}")
            if iptal_edildi:
                break
        if iptal_edildi:
            hatalar.append("iptal edildi; kalan şubeler sorgulanmadı")
        satirlar.sort(key=lambda r: (r[1], r[2], r[3]))
        sube_notu = f"{len(aktif)} aktif şube sorgulandı." + pasif_notu
        if hatalar:
            return _sonuc(sorgu, kapsam, "hata", f"{sube_notu} Liste EKSİK olabilir — {len(hatalar)} sorgu başarısız: " + "; ".join(hatalar[:5]),
                          kolonlar, satirlar)
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", f"{sube_notu} 6661 asgari ücret desteği kaydı bulunamadı.", kolonlar)

        def tutar(rs):
            return _topla(r[5] for r in rs)

        def gunler(rs):
            return sum(r[4] for r in rs if isinstance(r[4], int))
        hizmet = [r for r in satirlar if r[2] == str(yil) and r[3] == f"{ay:02d}"]
        mahsup = [r for r in satirlar if r[6].endswith(f".{ay:02d}.{yil}")]
        yil_satir = [r for r in satirlar if r[2] == str(yil)]
        son = max(satirlar, key=lambda r: (r[2], r[3]))
        mesaj = f"{sube_notu} {len(satirlar)} aylık kayıt. "
        if hizmet:
            mesaj += f"{donem} hizmet ayı desteği: {_tl_yaz(tutar(hizmet))} TL ({gunler(hizmet)} gün). "
        else:
            mesaj += f"{donem} hizmet ayı için kayıt henüz yok (son kayıt {son[3]}/{son[2]}). "
        if mahsup:
            aylar = ", ".join(sorted({f"{r[3]}/{r[2]}" for r in mahsup}))
            mesaj += f"{donem} içinde mahsup edilen (tahsilat tarihine göre): {_tl_yaz(tutar(mahsup))} TL ({aylar} hizmet ayı, {gunler(mahsup)} gün). "
        else:
            mesaj += f"{donem} içinde mahsup edilen kayıt yok. "
        if yil_satir:
            mesaj += f"{yil} toplamı {_tl_yaz(tutar(yil_satir))} TL ({len({r[3] for r in yil_satir})} ay)."
        if bos:
            mesaj += f" Kaydı olmayan: {', '.join(bos[:6])}."
        if _okunamayan(satirlar, [5]):
            mesaj += " UYARI: okunamayan tutar var; toplamlar eksik olabilir."
        return _sonuc(sorgu, kapsam, "veri", mesaj.strip(), kolonlar, satirlar, tutar(yil_satir) if yil_satir else None)
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


# ================================================================ SGK işe giriş / işten çıkış bildirgeleri (kullanıcı isteği 17.12.2026)
# Ekran: emukellef/yonetim/ise_giris_cikis_listele ("İşe Giriş Çıkış > Evrakları Listele"). E-Mükellef bildirgeleri SGK'dan haftada bir
# KENDİSİ sorgular; program yalnız bu listeyi okur ve PDF'leri indirir. "Toplu Sorgula" (ise_giris_cikis_toplu: SGK'ya yeni sorgu) ve
# mail/SMS/WhatsApp/bildirim gönderme ekranları ASLA çağrılmaz. Ay filtresi giriş/ayrılış tarihine göredir. Ayrıntı: KESIF_NOTLARI.md.
GIRIS_CIKIS = "SGK İşe Giriş / İşten Çıkış Bildirgeleri"
GIRIS_CIKIS_SAYFA = "ise_giris_cikis_listele"
GIRIS_CIKIS_KOLON = ["Ay", "Şube", "İşe giriş", "İşten çıkış"]       # sonuç dosyasına kişi verisi YAZILMAZ (yalnız adetler)
GIRIS_CIKIS_TURLERI = {"işe giriş": "İşe Giriş", "işten çıkış": "İşten Çıkış"}
GIRIS_CIKIS_PARCA = 200                     # bir liste isteğindeki en çok mükellef (sayfanın kendisi ~480'i tek istekte gönderiyor)


def _tr_kucuk(s):
    return str(s or "").replace("İ", "i").replace("I", "ı").lower()


def _giris_cikis_satir(h):
    """DataTables satırı (10 hücre) -> kayıt sözlüğü. Tanınmayan satır ValueError verir (sessizce atlanmaz)."""
    if not isinstance(h, list) or len(h) < 8:
        raise ValueError("satır beklenen yapıda değil")
    kid = re.search(r"value=['\"]?(\d+)", str(h[0]))
    mid = re.search(r"duzenle=(\d+)", str(h[1]))
    bag = re.search(r"href=\"([^\"]*goruntule\?[^\"]*)\"", str(h[3]).replace("\\/", "/"))
    tur = GIRIS_CIKIS_TURLERI.get(_tr_kucuk(_html_metin(h[3])))
    tarih = _html_metin(h[6])
    if not (kid and mid and bag and tur and re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", tarih)):
        raise ValueError(f"satır tanınmadı ({_html_metin(h[3])[:20]} {tarih[:12]})")
    adres = unescape(bag.group(1))
    u = urlparse(adres)
    q = parse_qs(u.query)
    if f"{u.scheme}://{u.netloc}" != ADRES or u.path != "/emukellef/goruntule" or q.get("filetype") != ["ise_giris_cikis"]:
        raise ValueError("belge bağlantısı beklenen biçimde değil")
    return {"id": kid.group(1), "mid": int(mid.group(1)), "unvan": _html_metin(h[1]), "sube": _html_metin(h[2]), "tur": tur,
            "adres": adres, "vkn": re.sub(r"\D", "", (q.get("vn") or [""])[0]), "tckn": _html_metin(h[4]), "ad": _html_metin(h[5]),
            "tarih": tarih, "islem_tarihi": _html_metin(h[7]), "indirme": _html_metin(h[9]) if len(h) > 9 else ""}


def ise_giris_cikis_liste(ctx, midler, ay, yil, iptal=lambda: False):
    """Verilen mükelleflerin (E-Mükellef no) giriş/ayrılış tarihi ay/yil olan bildirgeleri -> (kayıtlar, hatalar).
    Tanınmayan satırlar 'hatalar'a yazılır (kayıt listesine girmez); istek hatası RuntimeError'dır (liste eksik kalmasın)."""
    kayitlar, hatalar, gorulen, midler = [], [], set(), [int(m) for m in midler]
    for i in range(0, len(midler), GIRIS_CIKIS_PARCA):
        parca = midler[i:i + GIRIS_CIKIS_PARCA]
        if iptal():
            raise RuntimeError("iptal edildi; liste eksik")
        form = [("draw", "1"), ("start", "0"), ("length", "-1"), ("islem_turu", "tumu"), ("ay", f"{ay:02d}"), ("yil", str(yil))]
        form += [("user_id[]", str(m)) for m in parca]
        yol = GIRIS_CIKIS_SAYFA + "/datatable"
        for h in _tablo_json(_post(ctx, GIRIS_CIKIS_SAYFA, yol, form), yol):
            try:
                k = _giris_cikis_satir(h)
            except ValueError as e:
                hatalar.append(str(e))
                continue
            if k["mid"] not in parca:               # bu istekte sorulmayan mükellefin satırı: liste güvenilmez, hiçbiri kullanılmaz
                raise RuntimeError("E-Mükellef istenmeyen mükellef satırı döndürdü; liste kullanılmadı.")
            if k["tarih"][3:] != f"{ay:02d}.{yil}":
                hatalar.append(f"istenen ay dışında tarih ({k['tarih']})")
                continue
            anahtar = (k["mid"], k["id"], k["tur"])
            if anahtar in gorulen:
                hatalar.append(f"aynı bildirge iki kez geldi (no {k['id']})")
                continue
            gorulen.add(anahtar)
            kayitlar.append(k)
    kayitlar.sort(key=lambda k: (k["mid"], k["tarih"][6:] + k["tarih"][3:5] + k["tarih"][:2], k["tur"], k["ad"]))
    return kayitlar, hatalar


def giris_cikis_pdf(ctx, kayit):
    """Bildirgenin PDF'i (bayt). Yalnız E-Mükellef'in kendi görüntüleme adresi; PDF değilse hata."""
    adres = kayit["adres"]
    u = urlparse(adres)
    if f"{u.scheme}://{u.netloc}" != ADRES or u.path != "/emukellef/goruntule":
        raise RuntimeError("belge adresi E-Mükellef görüntüleme adresi değil")
    r = _get(ctx, GIRIS_CIKIS_SAYFA, adres)
    b = r.body()
    if r.status != 200 or not b.startswith(b"%PDF-"):
        raise RuntimeError(f"PDF gelmedi (HTTP {r.status})")
    return b


def giris_cikis_ozeti(kayitlar):
    """Kişisiz özet satırları: [Ay, Şube, İşe giriş adedi, İşten çıkış adedi]."""
    say = {}
    for k in kayitlar:
        a = say.setdefault((k["tarih"][6:] + "-" + k["tarih"][3:5], k["sube"]), [0, 0])
        a[0 if k["tur"] == "İşe Giriş" else 1] += 1
    return [[ay, sube, g, c] for (ay, sube), (g, c) in sorted(say.items())]


def giris_cikis_aylari(ay, yil):
    """Tek firma sorgusunda alınan aylar: önceki ay + dönem ayı (bordro karşılaştırmasında önceki ay çıkışları gerekir)."""
    oa, oy = (ay - 1, yil) if ay > 1 else (12, yil - 1)
    return [(oa, oy), (ay, yil)]


# ================================================================ İthalde ödenen KDV
def ithalat(ctx, mid, ay, yil):
    sorgu = "İthalde Ödenen KDV"
    kapsam = f"{AYLAR[ay - 1]} {yil}"
    sayfa = "emukellef/ithalde_odenen_kdv_bilgileri_sorgulama"
    yol = sayfa + "/sorgula"
    try:
        # ithalat formunda firma alanı 'id' iken 'mukellef_id' oldu (21.12.2026: 'id' ile "Geçersiz veya eksik parametre")
        j = _json_tekrarli(ctx, sayfa, yol, {"mukellef_id": str(mid), "baslangic_ay": f"{ay:02d}", "baslangic_yil": str(yil),
                                              "bitis_ay": f"{ay:02d}", "bitis_yil": str(yil)})
        m = _mesaj(j)
        if not j.get("success"):
            if _kayit_yok_mesaji(m):
                return _sonuc(sorgu, kapsam, "kayit_yok", m)
            return _sonuc(sorgu, kapsam, "hata", m or "GİB yanıt vermedi")
        liste = _tek_liste(j.get("data"))
        if liste is None:
            return _sonuc(sorgu, kapsam, "hata", "Yanıtta liste yok (yapı bilinmiyor). " + m)
        kolonlar, satirlar = _genel_tablo(liste)
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", m or "Kayıt yok.", kolonlar)
        return _sonuc(sorgu, kapsam, "veri", f"{len(satirlar)} kayıt. Kolonlar GİB'in ham alan adlarıdır; ithalat KDV'sini kontrol edin.",
                      kolonlar, satirlar)
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


# ================================================================ Araçlar
def _yanit_yapisi(j, derinlik=3):
    """Tanı için JSON yanıtın DEĞER İÇERMEYEN yapısı: anahtar adları ve düğüm türleri (success yalnız true/false)."""
    if isinstance(j, dict):
        if derinlik <= 0:
            return "{…}"
        parca = []
        for a, v in list(j.items())[:12]:
            if a == "success":
                parca.append(f"success={v is True}")
            else:
                parca.append(f"{str(a)[:20]}:{_yanit_yapisi(v, derinlik - 1)}")
        return "{" + ", ".join(parca) + "}"
    if isinstance(j, list):
        return f"liste[{len(j)}]"
    return type(j).__name__


def _arac(ctx, mid, gecmis):
    sorgu = "Araç Bilgisi (geçmiş)" if gecmis else "Araç Bilgisi (mevcut)"
    kapsam = "Firma adına daha önce kayıtlı (terk edilmiş) araçlar" if gecmis else "Firma adına kayıtlı mevcut araçlar"
    sayfa = "emukellef/gib_arac_bilgisi_sorgula"
    yol = sayfa + ("/gecmis_sorgula" if gecmis else "/mevcut_sorgula")
    form = {"id": str(mid), "tescil_tarihi": ""}
    if gecmis:
        form["terk_tarihi"] = ""
    try:
        j = _json_tekrarli(ctx, sayfa, yol, form)
        veri = j.get("data") if isinstance(j.get("data"), dict) else {}
        ic = veri.get("sorgula")
        araclar = (ic.get("data") or {}).get("araclar") if isinstance(ic, dict) and isinstance(ic.get("data"), dict) else None
        if araclar is None and "sorgula" not in veri:       # 27.11.2026 düzeni: {data: {mukellef, toplam_arac, araclar: [...]}}
            araclar = veri.get("araclar")
            toplam = veri.get("toplam_arac")
            if j.get("success") and isinstance(araclar, list) and isinstance(toplam, int) and toplam != len(araclar):
                return _sonuc(sorgu, kapsam, "hata", f"E-Mükellef {toplam} araç bildirdi ama listede {len(araclar)} araç var. "
                                                     f"[yanıt yapısı: {_yanit_yapisi(j)}]")
        if isinstance(araclar, list) and araclar and not all(isinstance(a, dict) and str(a.get("plaka") or "").strip() for a in araclar):
            ilk = next((a for a in araclar if isinstance(a, dict)), {})
            return _sonuc(sorgu, kapsam, "hata", f"Araç listesi beklenen yapıda değil (plaka alanı yok). [araç alanları: {_yanit_yapisi(ilk, 1)}]")
        if not j.get("success") or not isinstance(araclar, list):
            m = _mesaj(j) or (_html_metin(ic.get("msg")) if isinstance(ic, dict) else "")
            if _kayit_yok_mesaji(m):
                return _sonuc(sorgu, kapsam, "kayit_yok", m)
            return _sonuc(sorgu, kapsam, "hata", m or f"Beklenmeyen yanıt. [yanıt yapısı: {_yanit_yapisi(j)}]")
        kolonlar = ["Plaka", "Marka", "Tip", "Model yılı", "Cins", "Tescil tarihi", "Tescil durumu", "Terk tarihi", "Terk türü"]
        satirlar = [[a.get("plaka"), a.get("marka"), a.get("tip"), a.get("model"), a.get("cinsAd"),
                     a.get("tescilTarihi"), a.get("tescilDurumu"), a.get("terkTarihi") or "", a.get("terkTuru") or ""] for a in araclar]
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", "Araç yok.", kolonlar)
        binek = sum(1 for s in satirlar if "OTOMOB" in str(s[4]).upper())
        return _sonuc(sorgu, kapsam, "veri", f"{len(satirlar)} araç; cinsi OTOMOBİL olan (binek): {binek}.", kolonlar, satirlar)
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


def arac(ctx, mid):
    return _arac(ctx, mid, gecmis=False)


def arac_gecmis(ctx, mid):
    return _arac(ctx, mid, gecmis=True)


def arac_alim_satim(ctx, mid, yil):
    sorgu = "Araç Alım/Satım Bilgileri"
    kapsam = f"{yil} yılı"
    sayfa = "emukellef/gib_arac_alim_satim_bilgileri_sorgula"
    yol = sayfa + "/toplu_sorgula"
    try:
        j = _json_tekrarli(ctx, sayfa, yol, {"id": str(mid), "yil": str(yil)})
        data = j.get("data") if isinstance(j.get("data"), dict) else {}
        m = _mesaj(j)
        if data.get("notfound") or (not j.get("success") and _kayit_yok_mesaji(m)):
            return _sonuc(sorgu, kapsam, "kayit_yok", m or "Kayıt yok.")
        liste = _tek_liste(data)
        if not j.get("success") or liste is None:
            return _sonuc(sorgu, kapsam, "hata", m or "Beklenmeyen yanıt.")
        kolonlar, satirlar = _genel_tablo(liste)
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", "Kayıt yok.", kolonlar)
        return _sonuc(sorgu, kapsam, "veri", f"{len(satirlar)} kayıt (ham alan adları).", kolonlar, satirlar)
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


# ================================================================ Beyanname / tahakkuk (önceki dönem)
BEYAN_VERGI = ["10", "11"]          # 10 = KDV 1, 11 = KDV 2 (E-Mükellef vergi türü kodları)
MUHSGK_VERGI = ["39"]
GECICI_VERGI = ["13"]                # Kurum geçici vergi (onay ayı 05/08/11, son çeyrek varsa 02)
KURUMLAR_VERGI = ["15"]              # Kurumlar vergisi (onay ayı 04, ertesi yıl)


def _beyan_tur(metin):
    t = metin.upper().replace(" ", "").replace("İ", "I").replace("Ç", "C").replace("Ü", "U").replace("Ş", "S").replace("Ğ", "G").replace("Ö", "O")
    tur = "KDV1" if "KDV1" in t else ("KDV2" if "KDV2" in t else ("MUHSGK" if "MUHSGK" in t else None))
    if tur is None:                                 # 18.12.2026: kurum geçici / kurumlar vergisi (gecici_kurumlar sorgusu)
        tur = "KGECICI" if "GECICI" in t else ("KURUMLAR" if "KURUMLAR" in t else None)
    belge = "Beyanname" if "BYN" in t else ("Tahakkuk" if "THK" in t else None)
    return tur, belge


def beyanname_tahakkuk(ctx, mid, ay, yil, iptal=lambda: False, vergiler=None, odeme_aylari=None,
                       sorgu="Önceki dönem KDV1/KDV2 beyanname ve tahakkuk", tur_adi="KDV1/KDV2", yalniz_donem=None):
    """Ödeme ayı = seçilen KDV dönemi olan (yani bir ÖNCEKİ döneme ait) beyanname ve tahakkukları indirir.
    Örn. Ocak 2027 seçilirse ödeme ayı Ocak 2027 -> belgeler Aralık 2026 dönemi.
    vergiler: E-Mükellef vergi türü kodları; odeme_aylari: [(ay, yil), ...] (varsayılan yalnız seçilen ay).
    yalniz_donem: (ay, yil) verilirse yalnız vergilendirme dönemi bu olan belgeler alınır (diğerleri listeye de girmez).
    Döner: (sonuç, belgeler[{tur, belge, donem_ay, donem_yil, vkn, bayt, tutar}])"""
    vergiler = vergiler or BEYAN_VERGI
    odeme_aylari = odeme_aylari or [(ay, yil)]
    kapsam = "Ödeme ayı " + ", ".join(f"{AYLAR[a - 1]} {y}" for a, y in odeme_aylari) + " (ödeme tarihine göre)"
    # 24.12.2026: E-Mükellef sayfayı vergi_evrak_bilgisayar_indir -> vergi_sgk_evrak_bilgisayar_indir adresine taşıdı (eskisi HTTP 404)
    # ve listeye "Şube" sütununu ekledi: [0 seç, 1 mükellef, 2 tür, 3 dönem, 4 şube, 5 tutar, 6 son ödeme, 7 tahakkuk/sicil no].
    sayfa = "vergi_sgk_evrak_bilgisayar_indir"
    yol = sayfa + "/datatable"
    belgeler = []
    try:
        liste = []
        for o_ay, o_yil in odeme_aylari:
            if iptal():                             # her liste isteğinden önce (çok ödeme ayı taranırken de durdurulabilsin)
                if not liste:
                    return _sonuc(sorgu, kapsam, "hata", "İptal edildi; beyanname listesi alınmadı."), []
                break
            form = [("draw", "1"), ("start", "0"), ("length", "-1"), ("month", f"{o_ay:02d}"), ("year", str(o_yil)),
                    ("user_id[]", str(mid))] + [("tax_id[]", k) for k in vergiler]
            liste += _tablo_json(_post(ctx, sayfa, yol, form), yol)
        kolonlar = ["Tür", "Dönem", "Tutar", "Ödeme tarihi", "İndirme"]
        satirlar, vknler, sayac = [], set(), {}
        for satir in liste:
            if iptal():
                satirlar.append(["(iptal)", "", None, "", "İPTAL — kalan belgeler indirilmedi"])
                break
            h = [str(x) for x in satir]
            if len(h) < 6:
                raise ValueError("Beyanname satırı beklenen yapıda değil")
            tur_metin, donem = _html_metin(h[2]), _html_metin(h[3])
            tur, belge = _beyan_tur(tur_metin)
            # dönem 'AA/YYYY' ya da 3 aylık beyanda 'AA-AA/YYYY' (27.11.2026: bir firmanın MUHSGK'sı '07-09/2026'); 3 aylıkta dönem ayı son aydır
            dm = re.fullmatch(r"(?:(\d{2})-)?(\d{2})/(\d{4})", donem)
            d_bas, d_ay, d_yil = (int(dm.group(1)) if dm.group(1) else None, int(dm.group(2)), int(dm.group(3))) if dm else (None, 0, 0)
            if dm and not (1 <= d_ay <= 12 and (d_bas is None or 1 <= d_bas <= d_ay)):
                dm = None                           # geçersiz ay: tanınmadı sayılır
            if yalniz_donem is not None and dm and (d_ay, d_yil) != tuple(yalniz_donem):
                continue                            # aynı ödeme ayındaki başka dönemin belgesi: istenmedi
            m = re.search(r'href="([^"]*goruntule[^"]*)"', h[2]) or re.search(r'href="([^"]*goruntule[^"]*)"', " ".join(h))
            i_tutar = 5 if len(h) >= 8 else 4       # yeni düzende (8 hücre) tutardan önce Şube sütunu var
            tutar, odeme_tarihi = _tr_sayi(_html_metin(h[i_tutar])), _html_metin(h[i_tutar + 1])
            if not (tur and belge and dm and m):
                satirlar.append([tur_metin, donem, tutar, odeme_tarihi, "TANINMADI — indirilmedi"])
                continue
            adres = unescape(m.group(1))
            adres = adres if adres.startswith("http") else ADRES + adres
            vkn = (parse_qs(urlparse(adres).query).get("vn") or [""])[0]
            vknler.add(vkn)
            sayac[(tur, belge, donem)] = sayac.get((tur, belge, donem), 0) + 1
            p = _get(ctx, sayfa, adres)
            bayt = p.body()
            if p.status == 200 and bayt[:5] == b"%PDF-":
                belgeler.append({"tur": tur, "belge": belge, "donem_ay": d_ay, "donem_yil": d_yil, "donem_bas": d_bas,
                                 "vkn": vkn, "bayt": bayt, "tutar": tutar})
                durum = "indirildi"
            else:
                durum = f"PDF gelmedi (HTTP {p.status})"
            satirlar.append([tur_metin, donem, tutar, odeme_tarihi, durum])
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", f"Bu ödeme ayında {tur_adi} belgesi yok.", kolonlar), []
        notlar = [f"{len(belgeler)} belge indirildi."]
        eksik = sum(1 for s in satirlar if s[4] != "indirildi")
        if eksik:
            notlar.append(f"{eksik} belge İNDİRİLEMEDİ.")
        if len(vknler) > 1:
            notlar.append("UYARI: belgelerde birden fazla VKN var.")
        if any(v > 1 for v in sayac.values()):
            notlar.append("Aynı tür/dönem için birden fazla belge var (düzeltme beyannamesi olabilir); hepsi ayrı adla kaydedildi.")
        return _sonuc(sorgu, kapsam, "hata" if eksik else "veri", " ".join(notlar), kolonlar, satirlar), belgeler
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e)), belgeler


VERILEN_AY_SINIRI = 36           # eski bir dönem seçilirse taranacak en çok ödeme ayı (aşılırsa sonuç mesajında yazılır)


def verilen_odeme_aylari(ay, yil, bugun=None):
    """Dönemin beyannamesinin aranacağı ödeme ayları: dönemi izleyen aydan bugünün ayına kadar (sonradan verilen düzeltme
    beyannameleri için). İzleyen ay henüz gelmediyse yalnız o ay. Döner: (aylar, kesildi) — kesildi: sınır yüzünden bugüne
    kadar taranamadı."""
    bugun = bugun or date.today()
    aylar, (a, y) = [], _sonraki_ay(ay, yil)
    while (y, a) <= (bugun.year, bugun.month):
        if len(aylar) >= VERILEN_AY_SINIRI:
            return aylar, True
        aylar.append((a, y))
        a, y = _sonraki_ay(a, y)
    return (aylar or [_sonraki_ay(ay, yil)]), False


def verilen_beyanname(ctx, mid, ay, yil, iptal=lambda: False, bugun=None):
    """Seçilen KDV döneminin VERİLMİŞ beyannameleri: KDV1, KDV2 ve MUHSGK beyanname + tahakkuk (düzeltmeler dahil).
    E-Mükellef listesi ödeme ayına göredir; yalnız vergilendirme dönemi seçilen ay olan belgeler indirilir.
    Döner: (sonuç, belgeler) — bkz. beyanname_tahakkuk."""
    aylar, kesildi = verilen_odeme_aylari(ay, yil, bugun)
    s, belgeler = beyanname_tahakkuk(ctx, mid, ay, yil, iptal=iptal, vergiler=BEYAN_VERGI + MUHSGK_VERGI, odeme_aylari=aylar,
                                     sorgu="Verilen beyanname ve tahakkuk", tur_adi="KDV1/KDV2/MUHSGK", yalniz_donem=(ay, yil))
    if s["durum"] == "kayit_yok":
        s["mesaj"] = (f"E-Mükellef'in beyanname listesinde {AYLAR[ay - 1]} {yil} dönemine ait KDV1/KDV2/MUHSGK belgesi yok "
                      "(beyanname henüz verilmemiş ya da E-Mükellef'e henüz alınmamış olabilir).")
    if kesildi:                                     # eksik kapsam sessiz kalmasın
        son_a, son_y = aylar[-1]
        s["mesaj"] += (f" DİKKAT: yalnız {AYLAR[son_a - 1]} {son_y} ödeme ayına kadar tarandı (ilk {len(aylar)} ay); daha sonra verilmiş "
                       "düzeltme beyannamesi varsa bu listede yoktur.")
    return s, belgeler


def muhsgk(ctx, mid, ay, yil, iptal=lambda: False):
    """MUHSGK beyanname + tahakkuk: önceki dönemin (ödeme ayı = seçilen ay) ve verildiyse seçilen dönemin (ödeme ayı +1)."""
    return beyanname_tahakkuk(ctx, mid, ay, yil, iptal=iptal, vergiler=MUHSGK_VERGI,
                              odeme_aylari=[(ay, yil), _sonraki_ay(ay, yil)],
                              sorgu="MUHSGK beyanname ve tahakkuk", tur_adi="MUHSGK")


def gecici_kurumlar(ctx, mid, ay, yil, iptal=lambda: False, bugun=None):
    """Seçilen YIL'ın kurum geçici vergi beyannameleri + tahakkukları ve kurumlar vergisi beyannameleri (18.12.2026).
    Taranan ödeme ayları: seçilen yılın Şubat–Aralık'ı (geçici 05/08/11, önceki yıl kurumlar 04, düzeltmeler için diğer aylar)
    ve ertesi yılın Ocak–Mayıs'ı (son çeyrek / yıllık kurumlar); bugünden ileri aylar taranmaz. ay parametresi kullanılmaz."""
    bugun = bugun or date.today()
    aylar = [(a, yil) for a in range(2, 13)] + [(a, yil + 1) for a in range(1, 6)]
    aylar = [(a, y) for a, y in aylar if (y, a) <= (bugun.year, bugun.month)] or [(5, yil)]
    s, belgeler = beyanname_tahakkuk(ctx, mid, ay, yil, iptal=iptal, vergiler=GECICI_VERGI + KURUMLAR_VERGI, odeme_aylari=aylar,
                                     sorgu="Geçici / kurumlar vergisi beyanname ve tahakkuk", tur_adi="geçici/kurumlar vergisi")
    s["kapsam"] = f"{yil} geçici vergi + kurumlar vergisi (ödeme ayı {AYLAR[aylar[0][0] - 1]} {aylar[0][1]} – {AYLAR[aylar[-1][0] - 1]} {aylar[-1][1]})"
    return s, belgeler


# ================================================================ E-arşiv ve e-fatura (gelen/giden)
EARSIV_KOLON = {11: "Satıcı VKN", 12: "Satıcı", 13: "Alıcı VKN", 14: "Alıcı", 15: "Belge no", 16: "Düzenleme tarihi",
                17: "Vergi hariç", 18: "Vergi", 19: "İskonto", 20: "Ödenecek", 21: "KDV oranı", 22: "Tevkifat",
                23: "Matrah %18-20", 24: "KDV %18-20", 25: "Matrah %8-10", 26: "KDV %8-10", 27: "Matrah %1", 28: "KDV %1"}
EARSIV_TUTAR = {17, 18, 19, 20, 23, 24, 25, 26, 27, 28}
# E-fatura listesinin 25-28. kolonları ("Matrah %0/1/10/20") güvenilir değil (örnekte KDV tutarı vardı) -> alınmaz.
EFATURA_KOLON = {13: "Satıcı", 14: "Satıcı VKN", 11: "Alıcı", 12: "Alıcı VKN", 15: "Senaryo", 16: "Tip", 17: "Belge no",
                 18: "Düzenleme tarihi", 19: "Para birimi", 20: "Vergi hariç", 21: "Vergiler", 22: "İskonto", 23: "Ödenecek",
                 24: "KDV oranı", 29: "Tevkifat", 30: "Tevkifat matrahı"}
EFATURA_TUTAR = {20, 21, 22, 23, 30}
YON_ADI = {"gelen": "Gelen", "giden": "Giden"}
SORUN_DURUMU = ("İNDİRİLEMEDİ", "iptal")


def _gib_earsiv_son_gun(simdi_utc=None):
    """GİB e-arşiv günlük sorgusunda izin verilen son gün. GİB 'tarih < (şimdi UTC − 3 gün)' ister:
    19.11.2026 00:40'ta (UTC 18.11 21:40) 16.11 "must be less than '2026/11/15'" ile reddedildi, 15.11 kabul edildi.
    Yani gece 00:00–03:00 arası sınır, yerel tarihe göre hesaplanandan bir gün geridedir (10 dk pay bırakılır)."""
    simdi = simdi_utc or datetime.now(timezone.utc)
    return (simdi - timedelta(days=3, minutes=10)).date()


def _gunler(bas, bit):
    g = bas
    while g <= bit:
        yield g
        g += timedelta(days=1)


def _ay_sonu(ay, yil):
    s_ay, s_yil = _sonraki_ay(ay, yil)
    return date(s_yil, s_ay, 1) - timedelta(days=1)


def _kimlik(satir):
    """Faturanın görüntüleme kimliği. Önce "Gör" bağlantısından okunur: e-faturada bu ETTN (UUID), e-arşivde sayıdır.
    DİKKAT: e-faturada 0. kolondaki onay kutusunun değeri yalnız satır sıra numarasıdır, kimlik değildir."""
    m = re.search(r"""goruntule/(?:pdf|xml|html)/([^/"'?&<>\s]+)""", " ".join(map(str, satir)))
    if m:
        return m.group(1)
    m = re.search(r"""value=['"]?(\d+)""", str(satir[0]))
    return m.group(1) if m else None


def _earsiv_liste(ctx, mid, ay, yil, yon="gelen"):
    yol = "e-arsiv/liste/datatable"
    form = [("draw", "1"), ("start", "0"), ("length", "-1"), ("fatura_taraf", yon), ("ay", f"{ay:02d}"),
            ("yil", str(yil)), ("mukellef_id[]", str(mid))]
    satirlar = []
    for s in _tablo_json(_post(ctx, f"e-arsiv/liste/{yon}", yol, form), yol):
        if not isinstance(s, list) or len(s) < 29:
            raise RuntimeError("E-arşiv liste satırı beklenen yapıda değil (kolon sayısı değişmiş).")
        satirlar.append({"id": _kimlik(s), **{ad: _html_metin(s[i]) for i, ad in EARSIV_KOLON.items()}})
    return satirlar


# E-fatura listesinin bilinen ham sütun düzenleri (EFATURA_KOLON adı -> ham indeks). EFATURA_KOLON sonraki adımlarda MANTIKSAL
# indeks olarak kalır; ham eşleme yalnız liste okunurken kullanılır. 27.11.2026'da E-Mükellef 11. sıraya mükellef adı ve belge
# no'dan sonra (19) onay durumu ("Onaylı") sütunu ekledi. Düzen TAHMİN EDİLMEZ: her satırda belge no + tarih + VKN birlikte tutmalı.
EFATURA_DUZENLERI = {
    "27.11.2026 (mükellef adı + onay durumu)": {ad: (i + 1 if i <= 17 else i + 2) for i, ad in EFATURA_KOLON.items()},
    "yalnız mükellef adı eklenmiş": {ad: i + 1 for i, ad in EFATURA_KOLON.items()},
    "eski": {ad: i for i, ad in EFATURA_KOLON.items()},
}
_EFATURA_BELGE_NO = re.compile(r"^[A-Z0-9]{3}\d{13}$")         # e-fatura ID'si: 3 karakter önek + 13 rakam (yıl + sıra)


def _efatura_duzeni(ham):
    """Ham liste satırlarına uyan düzen (ad -> ham indeks). Bilinen düzenlerden TAM BİRİ tüm satırlarda tutmazsa RuntimeError
    (sessiz yanlış veri olmasın)."""
    def uyar(s, d):
        if not isinstance(s, list) or len(s) <= max(d.values()):
            return False
        no = _html_metin(s[d["Belge no"]]).strip().upper()
        tarih = _html_metin(s[d["Düzenleme tarihi"]]).strip()
        vkn = [re.sub(r"\D", "", _html_metin(s[d[a]])) for a in ("Alıcı VKN", "Satıcı VKN")]
        try:
            datetime.strptime(tarih[:10], "%d.%m.%Y")
        except ValueError:
            return False
        return bool(_EFATURA_BELGE_NO.match(no) and all(len(v) in (10, 11) for v in vkn))
    uyan = [d for d in EFATURA_DUZENLERI.values() if all(uyar(s, d) for s in ham)]
    if len(uyan) != 1:
        uzunluk = sorted({len(s) for s in ham if isinstance(s, list)})
        bozuk = next((n + 1 for n, s in enumerate(ham) if not any(uyar(s, d) for d in EFATURA_DUZENLERI.values())), None)
        raise RuntimeError("E-fatura listesinin sütun düzeni tanınamadı (E-Mükellef listeyi değiştirmiş olabilir); faturalar yanlış "
                           f"okunmasın diye sorgu durduruldu (sütun sayısı {uzunluk}" + (f", uymayan ilk satır {bozuk}" if bozuk else "")
                           + "). Program güncellemesi gerekiyor.")
    return uyan[0]


def _efatura_liste(ctx, mid, ay, yil, yon):
    yol = f"e-fatura/liste/datatable/{yon}"
    form = [("draw", "1"), ("start", "0"), ("length", "-1"), ("invoice_way", yon), ("ay", f"{ay:02d}"),
            ("yil", str(yil)), ("mukellef_id[]", str(mid))]
    ham = list(_tablo_json(_post(ctx, f"e-fatura/liste/{yon}", yol, form), yol))
    if not ham:
        return []
    d = _efatura_duzeni(ham)
    return [{"id": _kimlik(s), **{ad: _html_metin(s[d[ad]]) for ad in EFATURA_KOLON.values()}} for s in ham]


def fatura_belgesi(ctx, tur, id_, cesit):
    """tur: 'earsiv' | 'efatura'; cesit: 'pdf' | 'xml'. Bayt veya None (PDF için %PDF kontrolü)."""
    kok = "e-arsiv" if tur == "earsiv" else "e-fatura"
    r = _get(ctx, f"{kok}/liste/gelen", f"{kok}/liste/goruntule/{cesit}/{id_}")
    b = r.body()
    if r.status != 200 or not b:
        return None
    if cesit == "pdf" and b[:5] != b"%PDF-":
        return None
    return b


def _faturalari_isle(liste, kolon_tanimi, tutar_kolonlari, belge_anahtari, liste_alanlari, isle, iptal, notlar):
    """Listedeki her fatura için isle() çağrılır (indir + kaydet + döküm kaydı); satırlar ve sorunlu sayısı döner.
    İptal edilirse kalan faturalar indirilmez ama listede ve dökümde (liste değerleriyle) yer alır."""
    satirlar, iptal_edildi = [], False
    for f in liste:
        if not iptal_edildi and iptal():
            iptal_edildi = True
            notlar.append("İndirme iptal edildi; kalan faturalar indirilmedi.")
        fa = {"id": f["id"], "belge_no": f[belge_anahtari], "liste": liste_alanlari(f)}
        if isle is None:
            pdf_d = xml_d = "—"
        else:
            pdf_d, xml_d = isle(fa, indir=not iptal_edildi)
        satirlar.append([_tr_sayi(f[k]) if i in tutar_kolonlari else f[k] for i, k in kolon_tanimi.items()] + [pdf_d, xml_d])
    sorunlu = sum(1 for s in satirlar if s[-1] in SORUN_DURUMU or s[-2] in SORUN_DURUMU)
    return satirlar, sorunlu


def _fatura_sonucu(sorgu, kapsam, kolon_tanimi, tutar_kolonlari, satirlar, sorunlu, gib_sorun, notlar, bos_mesaj):
    kolonlar = list(kolon_tanimi.values()) + ["PDF", "XML"]
    if not satirlar:
        return _sonuc(sorgu, kapsam, "hata" if gib_sorun else "kayit_yok", " ".join(notlar + [bos_mesaj]), kolonlar)
    tutar_indis = [j for j, i in enumerate(kolon_tanimi) if i in tutar_kolonlari]
    toplam = ["TOPLAM"] + [""] * (len(kolonlar) - 1)
    for j in tutar_indis:
        toplam[j] = _topla(s[j] for s in satirlar)
    notlar.append(f"{len(satirlar)} fatura." + (f" {sorunlu} faturanın PDF/XML'i İNDİRİLEMEDİ veya iptal edildi." if sorunlu else ""))
    if _okunamayan(satirlar, tutar_indis):
        notlar.append("UYARI: okunamayan tutar var.")
    return _sonuc(sorgu, kapsam, "hata" if (sorunlu or gib_sorun) else "veri", " ".join(notlar), kolonlar, satirlar, toplam)


_ETTN_BICIMI = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def _vkn_no_anahtari(vkn, no):
    """(VKN, belge no) karşılaştırma anahtarı: VKN yalnız rakam (10 hanelide baştaki sıfırsız; 11 haneli TCKN aynen), no büyük harf."""
    r = re.sub(r"\D", "", str(vkn or ""))
    return (r if len(r) == 11 else r.lstrip("0")), str(no or "").strip().upper()


def _gib_kayit_kimligi(x):
    """GİB e-fatura sorgu yanıtındaki bir kaydın son listede aranabilecek kimlikleri: (belge no'lar, ETTN'ler).
    Yanıtın alan adları E-Mükellef'e bağlı ve belgelenmemiş olduğundan ad UYDURULMAZ: belge no, DEĞERİ e-fatura no biçimine
    (3 karakter + 13 rakam) uyan alanlardan; ETTN, adı 'ettn'/'uuid' içeren ve değeri UUID biçiminde olan alanlardan alınır
    ('id' aktarım kimliğidir, ETTN sayılmaz). İkisi de boşsa kayıt kimlikle doğrulanamaz (çağıran sayı karşılaştırmasına düşer)."""
    nolar, ettnler = set(), set()
    for ad, v in x.items():
        if not isinstance(v, (str, int)) or isinstance(v, bool):
            continue
        t = _html_metin(str(v)).strip()
        if _EFATURA_BELGE_NO.match(t.upper()):
            nolar.add(t.upper())
        elif re.search(r"ettn|uuid", str(ad), re.I) and _ETTN_BICIMI.match(t):
            ettnler.add(t.lower())
    return nolar, ettnler


_VKN_ALANI = re.compile(r"vkn|tckn|vergi|tax|kimlik|identif", re.I)
_SATICI_ALANI = re.compile(r"sat[ıi]c|seller|sender|g[oö]nder|supplier", re.I)


def _gib_kayit_vknleri(x):
    """GİB e-fatura sorgu yanıtındaki bir kaydın VKN/TCKN'leri -> (satıcıya ait olduğu ADINDAN anlaşılanlar, öteki VKN alanları).
    Alan adları belgelenmemiş olduğundan yalnız adı VKN/TCKN/vergi/tax/kimlik içeren ve değeri 9-11 rakam olan alanlar alınır
    (sayı olarak gelen 10 haneli VKN'nin baştaki sıfırı düşmüş olabilir). Karşılaştırma biçimi: _vkn_no_anahtari."""
    satici, genel = set(), set()
    for ad, v in x.items():
        if not isinstance(v, (str, int)) or isinstance(v, bool) or not _VKN_ALANI.search(str(ad)):
            continue
        t = _html_metin(str(v)).strip()
        if re.fullmatch(r"\d{9,11}", t):
            (satici if _SATICI_ALANI.search(str(ad)) else genel).add(_vkn_no_anahtari(t, "")[0])
    return satici, genel


def _satir_vkn_uyumu(f, satici, genel):
    """Liste satırının satıcısı GİB kaydınınkiyle aynı mı -> True / False; karşılaştırılamıyorsa None (çelişki sayılmaz).
    Kayıtta satıcı alanı adından anlaşılmıyorsa kaydın VKN'lerinden satırın ALICISI çıkarılır, kalanlar satıcı adayıdır
    (yalnız alıcı VKN'si taşıyan kayıt karşılaştırılamaz)."""
    sv, av = _vkn_no_anahtari(f.get("Satıcı VKN"), "")[0], _vkn_no_anahtari(f.get("Alıcı VKN"), "")[0]
    aday = satici or (genel - {av})
    if not sv or not aday:
        return None
    return sv in aday


def _efatura_aktarim_dogrula(aktarilan, liste, notlar):
    """E-Mükellef'e aktarıldığı bildirilen (ya da yanıtı okunamayan) GİB kayıtlarını SON listede kimlikleriyle arar; yalnız sayıya
    güvenmez (yeni fatura beklenirken listede eski bir fatura varsa sayılar eşit çıkabilir). aktarilan: [(kayıt, yanıt okundu mu)].
    Eşleme SATIR bazındadır ve bire birdir (bir liste satırı yalnız bir aktarımı doğrular):
      - kayıtta ETTN varsa aynı satırın ETTN'siyle karşılaştırılır; belge no tutsa da ETTN'si FARKLI satır (aynı numaralı eski
        fatura) doğrulamaz. Satırın kimliği ETTN biçiminde değilse (karşılaştırılamaz) belge no + satıcı VKN'ye düşülür;
      - ETTN yoksa belge no + satıcı VKN çifti aranır; satıcısı açıkça farklı satır (başka satıcının aynı numaralı faturası)
        doğrulamaz; kayıtta satıcı VKN'si yoksa yalnız belge no (yine bire bir).
    Döner: sorun var mı (True -> sonuç 'hata'; otomatik tekrar gecikmeyi karşılar). Notları notlar'a ekler."""
    if not aktarilan:
        return False
    satirlar = []                                   # (belge no, ETTN ya da None, satır)
    for f in liste:
        kimlik = str(f.get("id") or "").strip().lower()
        satirlar.append((str(f.get("Belge no") or "").strip().upper(), kimlik if _ETTN_BICIMI.match(kimlik) else None, f))
    kullanilan, bekleyen = set(), []
    yok, kimliksiz, okunamayan_kimliksiz = [], 0, 0
    for x, okundu in aktarilan:
        nolar, ettnler = _gib_kayit_kimligi(x)
        if not nolar and not ettnler:
            kimliksiz += 1
            okunamayan_kimliksiz += not okundu
        else:
            bekleyen.append((nolar, ettnler, _gib_kayit_vknleri(x)))

    def esle(kosul):
        """bekleyen kayıtların her birine, koşulu sağlayan KULLANILMAMIŞ ilk satırı ayırır; eşlenemeyenler bekleyen'de kalır."""
        kalan = []
        for b in bekleyen:
            i = next((i for i, s in enumerate(satirlar) if i not in kullanilan and kosul(b, s)), None)
            if i is None:
                kalan.append(b)
            else:
                kullanilan.add(i)
        bekleyen[:] = kalan
    esle(lambda b, s: s[1] is not None and s[1] in b[1])                                  # 1) aynı satırda ETTN
    no_uyar = lambda b, s: s[0] in b[0] and not (b[1] and s[1] is not None)               # ETTN'si farklı satır belge no ile doğrulamaz
    esle(lambda b, s: no_uyar(b, s) and _satir_vkn_uyumu(s[2], *b[2]) is True)            # 2) belge no + satıcı VKN
    esle(lambda b, s: no_uyar(b, s) and _satir_vkn_uyumu(s[2], *b[2]) is None)            # 3) belge no (satıcı karşılaştırılamıyor)
    yok = [sorted(nolar)[0] if nolar else sorted(ettnler)[0] for nolar, ettnler, _ in bekleyen]
    sorun = False
    if yok:
        sorun = True
        notlar.append(f"UYARI: GİB'de görülüp E-Mükellef'e aktarılan {len(yok)} fatura son listede YOK ({', '.join(yok[:5])}"
                      + (f" … +{len(yok) - 5}" if len(yok) > 5 else "") + "); liste eksik, sorgu tekrarlanmalı.")
    if kimliksiz:
        if len(aktarilan) > len(liste):
            sorun = True
            notlar.append(f"UYARI: {len(aktarilan)} fatura aktarıldı ama son listede {len(liste)} fatura var; liste eksik, sorgu tekrarlanmalı.")
        else:
            notlar.append(f"{kimliksiz} aktarım belge kimliğiyle doğrulanamadı (GİB yanıtında belge no/ETTN alanı yok"
                          + (f"; {okunamayan_kimliksiz} aktarım yanıtı da okunamadı" if okunamayan_kimliksiz else "")
                          + "); yalnız fatura sayısı karşılaştırıldı.")
    return sorun


def e_arsiv(ctx, mid, ay, yil, yon="gelen", guncelle=True, iptal=lambda: False, gunluk=print, bugun=None, isle=None, bilgi=None,
            aralik=None):
    """E-arşiv faturaları (gelen/giden): (isteğe bağlı) GİB toplu sorgu -> liste -> her fatura için isle(fa, indir).
    bilgi (sözlük) verilirse: GİB sorgu izni yoksa bilgi["gib_yetki_yok"] = GİB'in mesajı.
    aralik=(bas, bit) (günlük artımlı çekim, 25.12.2026): GİB yalnız bu günler için sorgulanır (ayın 1'i – sonraki ay sonu ve
    GİB'in güncellik sınırıyla kırpılır); liste ve indirme yine ayın tamamı içindir. bilgi["gib_bitis"] = aralığın başından
    itibaren KESİNTİSİZ sorgulanan son gün (date) ya da None (çağıran, durumunu yalnız buraya kadar ilerletir)."""
    sorgu = f"{YON_ADI[yon]} E-Arşiv Faturalar"
    kapsam = f"Düzenleme ayı {AYLAR[ay - 1]} {yil}"
    sayfa = f"e-arsiv/sorgula/{yon}"
    notlar, gib_sorun = [], False      # GİB sorgusu tam yapılamadıysa sonuç "hata" sayılır (otomatik tekrar denensin)
    belge_hatalari, diger_sorun = [], False   # GİB'de listelenip ayrıntısı alınamayan (vkn, no, mesaj) / bunun dışındaki GİB sorunları
    aktarilan = []                     # bu çalıştırmada E-Mükellef'e alındığı bildirilen (satıcı VKN, belge no): son listede aranır
    try:
        if guncelle:
            ref_gun = bugun or date.today()
            bas = date(yil, ay, 1)
            s_ay, s_yil = _sonraki_ay(ay, yil)
            ay_sonu_2 = _ay_sonu(s_ay, s_yil)
            bit = min(ay_sonu_2, (bugun - timedelta(days=3)) if bugun else _gib_earsiv_son_gun())
            if aralik:
                bas, bit = max(bas, aralik[0]), min(bit, aralik[1])
            tam_gunler = set()         # belgeleri eksiksiz işlenen günler (liste alındı, aktarımda ağ hatası / iptal olmadı)
            if bit < bas:
                notlar.append("GİB sorgusu yapılmadı (tarih aralığı henüz oluşmadı).")
            else:
                ilk = {"mukellef_id": str(mid), "tarih": bas.strftime("%d.%m.%Y"), "sorguturu": yon, "faturaturu": "1"}
                ca = _json(_post(ctx, sayfa, "e-arsiv/sorgula/checkauth", ilk), "checkauth")
                if not ca.get("success"):
                    gib_sorun = diger_sorun = True
                    if bilgi is not None and gib_yetki_yok(_mesaj(ca)):
                        bilgi["gib_yetki_yok"] = _mesaj(ca)[:200]
                    notlar.append("GİB toplu sorgu yapılamadı: " + (_mesaj(ca) or "yetki hatası") + " (E-Mükellef'teki mevcut liste kullanıldı).")
                else:
                    # Aktarım sayfanın yaptığı gibi satıcı VKN'si + belge no ile yapılır (giden'de satıcı firmanın kendisidir)
                    mevcut = {(f["Satıcı VKN"], f["Belge no"]) for f in _earsiv_liste(ctx, mid, ay, yil, yon)}
                    mevcut |= {(f["Satıcı VKN"], f["Belge no"]) for f in _earsiv_liste(ctx, mid, s_ay, s_yil, yon)}
                    bulunan, yeni, hatalar, erken = 0, 0, [], None
                    gunler = list(_gunler(bas, bit))
                    gunluk(f"  {sorgu}: GİB'den {bas:%d.%m.%Y} - {bit:%d.%m.%Y} ({len(gunler)} gün) sorgulanıyor…")
                    # Tek günün ağ hatası (zaman aşımı, bağlantı kopması) bütün sorguyu düşürmesin (21.12.2026: günlükte 19 kez):
                    # düşen gün sona eklenip bir kez daha denenir; art arda 3 gün düşerse sorgu kesilir (40 gün x 120 sn beklenmesin).
                    kuyruk, tekrar_gun, art_arda, i = list(gunler), set(), 0, 0
                    while kuyruk:
                        g = kuyruk.pop(0)
                        i += 1
                        if iptal():
                            gib_sorun = diger_sorun = True
                            notlar.append("GİB sorgusu iptal edildi; liste eksik olabilir.")
                            break
                        try:
                            d = _json(_post(ctx, sayfa, "e-arsiv/sorgula/documents", {**ilk, "tarih": g.strftime("%d.%m.%Y")}), "documents")
                            art_arda = 0
                        except OturumYok:
                            raise
                        except Exception as e:
                            art_arda += 1
                            if art_arda >= 3:
                                hatalar.append(f"{g:%d.%m}: {type(e).__name__}; art arda 3 gün sorgulanamadı, kalan {len(kuyruk)} gün sorulmadı")
                                diger_sorun = True
                                break
                            if g not in tekrar_gun:
                                tekrar_gun.add(g)
                                kuyruk.append(g)            # sonda bir kez daha
                            else:
                                hatalar.append(f"{g:%d.%m}: {type(e).__name__} (2 denemede)")
                                diger_sorun = True
                            continue
                        if not d.get("success"):
                            m = _mesaj(d)
                            if re.search(r"'Date' must be less than", m, re.I) and (ref_gun - g).days <= 5 and g not in tekrar_gun:
                                erken = g                   # GİB son günleri henüz sorgulatmıyor (güncellik sınırı): hata değil
                                # (eski bir gün reddedilirse bu kural işlemez, HATA sayılır). Sonraki günler de reddedilir:
                                # sorulmaz; ağ hatası yüzünden sona bırakılmış ÖNCEKİ günler yine denenir (25.12.2026: eskiden
                                # döngü burada kesildiğinden o günler sessizce atlanıyordu).
                                kuyruk = [x for x in kuyruk if x in tekrar_gun and x < g]
                                continue
                            if not _kayit_yok_mesaji(m):
                                hatalar.append(f"{g:%d.%m}: {m[:60]}")
                                diger_sorun = True
                            else:
                                tam_gunler.add(g)
                            continue
                        gun_tam = True
                        for b in (d.get("data") or {}).get("result") or []:
                            if iptal():
                                gib_sorun = diger_sorun = True      # gün yarıda kaldı: liste eksik (son günde de 'tamam' sayılmasın)
                                gun_tam = False
                                break
                            bulunan += 1
                            no, vkn = str(b.get("documentNumber") or ""), str(b.get("sellerTaxNumber") or "")
                            if not no or not vkn or (vkn, no) in mevcut:
                                continue
                            try:
                                k = _json(_post(ctx, sayfa, f"e-arsiv/sorgula/document_id/{vkn}/{no}",
                                                {"mukellef_id": str(mid), "sorguturu": yon}), "document_id")
                            except OturumYok:
                                raise
                            except Exception as e:          # tek belgenin ağ hatası: kalan belgeler ve günler sürer
                                hatalar.append(f"{no}: {type(e).__name__}")
                                diger_sorun = True
                                gun_tam = False
                                continue
                            if k.get("success"):
                                yeni += 1
                                mevcut.add((vkn, no))
                                aktarilan.append((vkn, no))
                            else:
                                hatalar.append(f"{no}: {_mesaj(k)[:60]}")
                                belge_hatalari.append((vkn, no, _mesaj(k)[:200]))
                        if gun_tam:
                            tam_gunler.add(g)
                        if i % 10 == 0:
                            gunluk(f"  {sorgu}: {i}/{len(gunler)} gün sorgulandı, {bulunan} fatura görüldü.")
                    if erken is not None:
                        bit = erken - timedelta(days=1)
                    if bit < bas:
                        notlar.append(f"GİB hiçbir günü sorgulatmadı ({bas:%d.%m.%Y} ve sonrası henüz sorgulanamıyor); E-Mükellef'teki mevcut liste kullanıldı.")
                    else:
                        notlar.append(f"GİB toplu sorgu {bas:%d.%m.%Y}-{bit:%d.%m.%Y}: {bulunan} fatura görüldü, {yeni} yeni fatura E-Mükellef'e alındı.")
                    if bit < ay_sonu_2 and not aralik:
                        notlar.append(f"{bit + timedelta(days=1):%d.%m.%Y} sonrası (son 3 gün) GİB'den sorgulanmadı; geç düşen fatura için birkaç gün sonra tekrar çalıştırın.")
                    if bilgi is not None:
                        g = bas
                        while g <= bit and g in tam_gunler:
                            bilgi["gib_bitis"] = g
                            g += timedelta(days=1)
                    if hatalar:
                        gib_sorun = True
                        notlar.append(f"{len(hatalar)} gün/belgede GİB hatası: " + "; ".join(hatalar[:5]))
        liste = _earsiv_liste(ctx, mid, ay, yil, yon)
        if aktarilan:
            # Aktarım doğrulaması: "alındı" denen her belge son listede (GİB tarihi sonraki aya sarkabildiğinden gerekirse sonraki
            # ayın listesinde) kimliğiyle aranır; yalnız sayıya güvenilmez. Bulunamayan varsa sonuç hata olur (otomatik tekrar).
            var = {_vkn_no_anahtari(f["Satıcı VKN"], f["Belge no"]) for f in liste}
            yok = [a for a in aktarilan if _vkn_no_anahtari(*a) not in var]
            if yok:
                s_ay, s_yil = _sonraki_ay(ay, yil)
                var |= {_vkn_no_anahtari(f["Satıcı VKN"], f["Belge no"]) for f in _earsiv_liste(ctx, mid, s_ay, s_yil, yon)}
                yok = [a for a in yok if _vkn_no_anahtari(*a) not in var]
            if yok:
                gib_sorun = diger_sorun = True
                if bilgi is not None:
                    bilgi.pop("gib_bitis", None)      # aktarım doğrulanamadı: günlük çekim bu günleri yeniden sorgular
                notlar.append(f"UYARI: GİB'de görülüp E-Mükellef'e alındığı bildirilen {len(yok)} fatura son listede YOK ("
                              + ", ".join(no for _, no in yok[:5]) + (f" … +{len(yok) - 5}" if len(yok) > 5 else "")
                              + "); liste eksik, sorgu tekrarlanmalı.")
        disari = [f["Belge no"] for f in liste if not re.search(rf"\.{ay:02d}\.{yil}", f["Düzenleme tarihi"])]
        if disari:
            notlar.append(f"UYARI: {len(disari)} faturanın tarihi dönem dışında görünüyor: {', '.join(disari[:3])}")
        if liste:
            gunluk(f"  {sorgu}: {len(liste)} fatura indiriliyor/kaydediliyor…")

        def alanlar(f):
            return {"tarih": f["Düzenleme tarihi"], "vergi_haric": _tr_sayi(f["Vergi hariç"]), "odenecek": _tr_sayi(f["Ödenecek"]),
                    "satici_vkn": f["Satıcı VKN"], "satici": f["Satıcı"], "alici_vkn": f["Alıcı VKN"], "alici": f["Alıcı"],
                    "karsi": f["Satıcı"] if yon == "gelen" else f["Alıcı"], "karsi_vkn": f["Satıcı VKN"] if yon == "gelen" else f["Alıcı VKN"]}
        satirlar, sorunlu = _faturalari_isle(liste, EARSIV_KOLON, EARSIV_TUTAR, "Belge no", alanlar, isle, iptal, notlar)
        if bilgi is not None:
            # Çağıran (Luca öncelikli XML) bu belgeleri Luca'dan almışsa hatayı kapatabilir (21.12.2026); başka GİB sorunu ya da
            # indirme sorunu varsa kapatmaz.
            bilgi["gib_belge_hatasi"] = list(belge_hatalari)
            bilgi["diger_gib_sorun"] = bool(diger_sorun or sorunlu or (gib_sorun and not belge_hatalari))
        return _fatura_sonucu(sorgu, kapsam, EARSIV_KOLON, EARSIV_TUTAR, satirlar, sorunlu, gib_sorun, notlar,
                              f"Bu ay {yon} e-arşiv faturası yok.")
    except OturumYok:
        raise
    except Exception as e:
        if bilgi is not None:
            bilgi.pop("gib_bitis", None)          # doğrulama / liste yarıda kaldı: günlük çekim bu günleri yeniden sorgular
        return _sonuc(sorgu, kapsam, "hata", " ".join(notlar + [str(e)]))


def e_fatura(ctx, mid, ay, yil, yon="gelen", guncelle=True, iptal=lambda: False, gunluk=print, isle=None, bilgi=None, bugun=None,
             aralik=None):
    """E-faturalar (gelen/giden): (isteğe bağlı) GİB sorgusu + E-Mükellef'e aktarım -> liste -> her fatura için isle(fa, indir).
    bilgi (sözlük) verilirse: GİB sorgu izni yoksa bilgi["gib_yetki_yok"] = GİB'in mesajı.
    aralik=(bas, bit) (günlük artımlı çekim, 25.12.2026): GİB yalnız bu tarih aralığı için sorgulanır (ay ve dünle kırpılır); liste
    ve indirme yine ayın tamamı içindir. bilgi["gib_bitis"] = sorgu + aktarım sorunsuzsa aralığın son günü (date), değilse yok."""
    sorgu = f"{YON_ADI[yon]} E-Faturalar"
    kapsam = f"Fatura tarihi {AYLAR[ay - 1]} {yil}"
    sayfa = f"e-fatura/sorgula/{yon}"
    notlar, gib_sorun = [], False
    aktarilan = []                     # [(GİB kaydı, aktarım yanıtı okundu mu)]: son listede kimlikleriyle aranır
    try:
        # GİB bitiş tarihinin bugünden ÖNCE olmasını ister; ay sonu gönderilince içinde bulunulan ayın sorgusu tümden reddediliyordu
        bas, bit = date(yil, ay, 1), min(_ay_sonu(ay, yil), (bugun or date.today()) - timedelta(days=1))
        if aralik:
            bas, bit = max(bas, aralik[0]), min(bit, aralik[1])
        sorgulandi = False                          # GİB sorgusu yanıt verdi (liste ya da "bulunmadı")
        if guncelle and bit < bas:                  # hiç sorgulanamadı: sonuç "tamam" sayılmasın
            gib_sorun = True
            notlar.append("GİB sorgusu yapılmadı (tarih aralığı henüz oluşmadı).")
        elif guncelle and not iptal():
            if bit < _ay_sonu(ay, yil) and not aralik:
                notlar.append(f"GİB yalnız {bas:%d.%m.%Y}-{bit:%d.%m.%Y} için sorgulandı (bugün ve sonrası sorgulanamıyor); ay bitince tekrar çalıştırın.")
            form = {"id": str(mid), "tarih_baslangic": bas.strftime("%d.%m.%Y"), "tarih_bitis": bit.strftime("%d.%m.%Y")}
            j = _json_tekrarli(ctx, sayfa, f"e-fatura/sorgula/sorgula/{yon}", form)
            data = j.get("data")
            if j.get("success") and isinstance(data, list):
                sorgulandi = True
                aktar = [x for x in data if isinstance(x, dict) and x.get("id")]   # id dolu = E-Mükellef'te henüz yok
                yeni, hata, okunamadi = 0, 0, 0
                for x in aktar:
                    if iptal():
                        gib_sorun = True
                        notlar.append("Aktarım iptal edildi.")
                        break
                    r = _post(ctx, sayfa, f"e-fatura/sorgula/indir/{yon}", {"id": str(x["id"])})
                    try:
                        yanit = r.json()
                        ok = bool(yanit.get("success", True)) if isinstance(yanit, dict) else None
                    except Exception:
                        ok = None          # yanıt JSON değil: başarı SAYILMAZ; belge son listede aranır (aşağıda)
                    if ok is None:
                        okunamadi += 1
                        aktarilan.append((x, False))
                    elif ok:
                        yeni += 1
                        aktarilan.append((x, True))
                    else:
                        hata += 1
                notlar.append(f"GİB sorgusu: {len(data)} fatura görüldü, {yeni} yeni fatura E-Mükellef'e alındı.")
                if okunamadi:
                    notlar.append(f"{okunamadi} aktarım yanıtı okunamadı (JSON değil); başarı sayılmadı, son listede arandı.")
                if hata:
                    gib_sorun = True
                    notlar.append(f"{hata} fatura E-Mükellef'e aktarılamadı.")
            elif isinstance(data, dict) and data.get("notfound"):
                sorgulandi = True
                notlar.append("GİB'de bu dönem için fatura bulunmadı.")
            else:
                gib_sorun = True
                if bilgi is not None and gib_yetki_yok(_mesaj(j)):
                    bilgi["gib_yetki_yok"] = _mesaj(j)[:200]
                notlar.append("GİB sorgusu yapılamadı: " + (_mesaj(j) or "yanıt yok") + " (E-Mükellef'teki mevcut liste kullanıldı).")
        liste = _efatura_liste(ctx, mid, ay, yil, yon)
        if _efatura_aktarim_dogrula(aktarilan, liste, notlar):
            gib_sorun = True               # aktarılan belge listede yok: sonuç hata (otomatik tekrar gecikmeyi karşılar)
        if bilgi is not None and sorgulandi and not gib_sorun:
            bilgi["gib_bitis"] = bit
        if liste:
            gunluk(f"  {sorgu}: {len(liste)} fatura indiriliyor/kaydediliyor…")

        def alanlar(f):
            return {"tarih": f["Düzenleme tarihi"], "tip": f["Tip"], "senaryo": f["Senaryo"], "para": f["Para birimi"],
                    "vergi_haric": _tr_sayi(f["Vergi hariç"]), "odenecek": _tr_sayi(f["Ödenecek"]),
                    "satici_vkn": f["Satıcı VKN"], "satici": f["Satıcı"], "alici_vkn": f["Alıcı VKN"], "alici": f["Alıcı"],
                    "karsi": f["Satıcı"] if yon == "gelen" else f["Alıcı"], "karsi_vkn": f["Satıcı VKN"] if yon == "gelen" else f["Alıcı VKN"]}
        satirlar, sorunlu = _faturalari_isle(liste, EFATURA_KOLON, EFATURA_TUTAR, "Belge no", alanlar, isle, iptal, notlar)
        notlar.append("Oran kırılımı için Fatura Dökümü Excel'ine bakın (XML'den).")
        return _fatura_sonucu(sorgu, kapsam, EFATURA_KOLON, EFATURA_TUTAR, satirlar, sorunlu, gib_sorun, notlar,
                              f"Bu ay {yon} e-fatura yok.")
    except OturumYok:
        raise
    except Exception as e:
        if bilgi is not None:
            bilgi.pop("gib_bitis", None)
        return _sonuc(sorgu, kapsam, "hata", " ".join(notlar + [str(e)]))


# ================================================================ Tam mükellef listesi
def mukellef_listesi(ctx):
    """E-Mükellef'teki aktif mükellefler: [{id, unvan, vkn}] (e-posta/telefon alınmaz). Eksik gelirse hata verir."""
    yol = "mukellef/datatable"
    r = _post(ctx, "mukellef", yol, [("draw", "1"), ("start", "0"), ("length", "5000"), ("durum", "1")])
    j = _ham_json(r, yol)
    if not isinstance(j, dict) or not isinstance(j.get("data"), list):
        raise RuntimeError("Mükellef listesi beklenen yapıda gelmedi.")
    liste = []
    for s in j["data"]:
        if not isinstance(s, list) or len(s) < 4:
            raise RuntimeError("Mükellef satırı beklenen yapıda değil.")
        mid = re.search(r"""value=['"]?(\d+)""", str(s[0]))
        unvan = re.search(r'data-copy="([^"]*)"', str(s[1]))
        vkn = re.search(r'data-copy="(\d{10,11})"', str(s[3]))
        if not mid:
            continue
        liste.append({"id": int(mid.group(1)), "unvan": unescape(unvan.group(1)) if unvan else _html_metin(s[1]),
                      "vkn": vkn.group(1) if vkn else ""})
    beklenen = j.get("recordsFiltered", j.get("recordsTotal"))
    if isinstance(beklenen, int) and beklenen != len(liste):
        raise RuntimeError(f"Mükellef listesi eksik geldi ({len(liste)}/{beklenen}).")
    return liste


# ================================================================ E-arşiv: Mükellef Adına Düzenlenenler (çapraz kontrol)
ADINA_KOLON = {3: "Satıcı VKN/TCKN", 2: "Satıcı", 4: "Fatura no", 5: "Düzenleme tarihi", 6: "Vergi hariç", 7: "Vergiler",
               8: "Ödenecek", 9: "KDV oranı", 10: "Matrah %18-20", 11: "KDV %18-20", 12: "Matrah %8-10", 13: "KDV %8-10",
               14: "Matrah %1", 15: "KDV %1", 16: "Para birimi", 17: "İptal/İtiraz"}
ADINA_TUTAR = {6, 7, 8, 10, 11, 12, 13, 14, 15}


def _iptal_itiraz_durumu(v):
    """Liste sütunundaki değer gerçek bir iptal/itiraz durumu mu. E-Mükellef bu sütunda telefon/elektrik faturalarının abone
    (GSM, tesisat) numarasını da gösteriyor: yalnız rakamdan oluşan uzun değer durum DEĞİLDİR (21.12.2026: 58 satırın 7'sinde
    '5321234567' gibi numara 'ACİL: İPTAL/İTİRAZ' uyarısı üretmişti). GİB'in kendi durum alanı ayrıca okunur."""
    v = str(v or "").strip()
    return "" if re.fullmatch(r"[\d\s+()./-]{6,}", v) else v


def _adina_liste(ctx, mid, ay, yil):
    yol = "e-arsiv/liste/datatable_adimaduzenlenen"
    form = [("draw", "1"), ("start", "0"), ("length", "-1"), ("mukellef_id[]", str(mid)),
            ("tarih_baslangic", date(yil, ay, 1).strftime("%d.%m.%Y")), ("tarih_bitis", _ay_sonu(ay, yil).strftime("%d.%m.%Y"))]
    r = _post(ctx, "e-arsiv/liste/adimaduzenlenen", yol, form)
    j = _ham_json(r, yol)
    if not isinstance(j, dict) or not isinstance(j.get("data"), list):
        raise RuntimeError(f"{yol}: liste beklenen yapıda gelmedi")
    satirlar = []
    for s in j["data"]:
        if not isinstance(s, list) or len(s) < 18:
            raise RuntimeError("Adına düzenlenen satırı beklenen yapıda değil (kolon sayısı değişmiş).")
        if not _html_metin(s[4]):          # sondaki boş toplam satırı
            continue
        satirlar.append({ad: _html_metin(s[i]) for i, ad in ADINA_KOLON.items()})
    beklenen = j.get("recordsFiltered", j.get("recordsTotal"))
    if isinstance(beklenen, int) and beklenen != len(satirlar):
        raise RuntimeError(f"{yol}: liste eksik geldi ({len(satirlar)}/{beklenen})")
    return satirlar


def adina_duzenlenen(ctx, mid, ay, yil, guncelle=True, iptal=lambda: False):
    """Mükellef adına düzenlenen e-arşiv faturaları: (isteğe bağlı) aylık GİB sorgusu -> liste -> gelen e-arşiv listesiyle karşılaştırma."""
    sorgu = "E-Arşiv Mükellef Adına Düzenlenenler"
    kapsam = f"Düzenleme ayı {AYLAR[ay - 1]} {yil}; gelen e-arşiv listesiyle karşılaştırma"
    sayfa = "e-arsiv/sorgula/adimaduzenlenen"
    notlar, gib_sorun, iptal_itiraz = [], False, {}
    try:
        if guncelle and not iptal():
            form = {"mukellef_id": str(mid), "ay": f"{ay:02d}", "yil": str(yil), "faturaturu": "1"}
            ca = _json_tekrarli(ctx, sayfa, "e-arsiv/sorgula/checkauth/incoming", form)
            if not ca.get("success"):
                gib_sorun = True
                notlar.append("GİB sorgusu yapılamadı: " + (_mesaj(ca) or "yetki hatası") + " (E-Mükellef'teki mevcut liste kullanıldı).")
            else:
                inc = _json_tekrarli(ctx, sayfa, "e-arsiv/sorgula/incoming", form)
                if not inc.get("success"):
                    m = _mesaj(inc)
                    if not _kayit_yok_mesaji(m):
                        gib_sorun = True
                        notlar.append("GİB sorgusu hata verdi: " + (m or "yanıt yok"))
                else:
                    for fa in (inc.get("data") or {}).get("invoices") or []:
                        durum = fa.get("cancelAppealStatus") or fa.get("cancellationAppealResult")
                        if durum:
                            iptal_itiraz[str(fa.get("documentNumber"))] = str(durum)
                    notlar.append("GİB sorgusu: " + (_mesaj(inc) or "tamam") + ".")
        liste = _adina_liste(ctx, mid, ay, yil)
        gelen = {(f["Satıcı VKN"], f["Belge no"]) for f in _earsiv_liste(ctx, mid, ay, yil)}
        kolonlar = list(ADINA_KOLON.values()) + ["Gelen e-arşiv listesinde"]
        satirlar, eksik_gelen, ii = [], [], []
        for f in liste:
            no, vkn = f["Fatura no"], f["Satıcı VKN/TCKN"]
            listede = (vkn, no) in gelen
            if not listede:
                eksik_gelen.append(no)
            durum = _iptal_itiraz_durumu(f["İptal/İtiraz"]) or iptal_itiraz.get(no, "")
            if durum:
                ii.append(f"{no} ({durum})")
            satirlar.append([_tr_sayi(f[k]) if i in ADINA_TUTAR else (durum if k == "İptal/İtiraz" else f[k])
                             for i, k in ADINA_KOLON.items()] + ["var" if listede else "YOK"])
        burada_yok = sorted(no for v, no in gelen if (v, no) not in {(f["Satıcı VKN/TCKN"], f["Fatura no"]) for f in liste})
        if eksik_gelen:
            notlar.append(f"UYARI: {len(eksik_gelen)} fatura gelen e-arşiv listesinde YOK: {', '.join(eksik_gelen[:5])} — "
                          "gelen e-arşiv GİB sorgusunu tekrarlayın veya faturayı kontrol edin.")
        if burada_yok:
            notlar.append(f"Gelen listede olup burada olmayan {len(burada_yok)} fatura: {', '.join(burada_yok[:5])}.")
        if ii:
            notlar.append(f"ACİL: İPTAL/İTİRAZ durumlu {len(ii)} fatura: {', '.join(ii[:5])}.")
        if not satirlar:
            return _sonuc(sorgu, kapsam, "hata" if gib_sorun else "kayit_yok",
                          " ".join(notlar + ["Bu ay mükellef adına düzenlenen e-arşiv faturası yok."]), kolonlar)
        tutar_indis = [j for j, i in enumerate(ADINA_KOLON) if i in ADINA_TUTAR]
        toplam = [""] * len(kolonlar)
        toplam[1] = "TOPLAM"
        for j in tutar_indis:
            toplam[j] = _topla(s[j] for s in satirlar)
        notlar.append(f"{len(satirlar)} fatura." + ("" if eksik_gelen or burada_yok else " Gelen e-arşiv listesiyle birebir tutuyor."))
        if _okunamayan(satirlar, tutar_indis):
            notlar.append("UYARI: okunamayan tutar var.")
        return _sonuc(sorgu, kapsam, "hata" if gib_sorun else "veri", " ".join(notlar), kolonlar, satirlar, toplam)
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", " ".join(notlar + [str(e)]))


# ================================================================ Ek sorgular: iptal/itiraz, borç, alındı, tahsilat, evrak, bildirim, karşıt inceleme
class _TablolarOkuyucu(HTMLParser):
    """Her <table>'ı ayrı toplar (iç içe tablolar dahil); hücrelerin colspan değerini de saklar."""

    def __init__(self):
        super().__init__()
        self.tablolar, self._yigin = [], []
        self._satir, self._hucre, self._tur, self._colspan = None, [], None, 1

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self._yigin.append({"basliklar": [], "satirlar": []})
        elif not self._yigin:
            return
        elif tag == "tr":
            self._satir = []
        elif tag in ("td", "th"):
            self._tur, self._hucre = tag, []
            try:
                self._colspan = int(a.get("colspan") or 1)
            except ValueError:
                self._colspan = 1

    def handle_endtag(self, tag):
        if not self._yigin:
            return
        t = self._yigin[-1]
        if tag in ("td", "th") and self._tur and self._satir is not None:
            self._satir.append((self._tur, re.sub(r"\s+", " ", "".join(self._hucre)).strip(), self._colspan))
            self._tur = None
        elif tag == "tr" and self._satir is not None:
            if self._satir and all(x[0] == "th" for x in self._satir) and not t["satirlar"]:
                t["basliklar"] = [x[1] for x in self._satir]
            elif self._satir:
                t["satirlar"].append(self._satir)
            self._satir = None
        elif tag == "table":
            self.tablolar.append(self._yigin.pop())

    def handle_data(self, data):
        if self._tur:
            self._hucre.append(data)


def _html_tablosu(html):
    """En çok veri satırı olan tablo -> (kolonlar, satırlar, düz metin). Tek hücreli/tam colspan'lı ("kayıt yok") satırlar atılır."""
    o = _TablolarOkuyucu()
    o.feed(html or "")
    en_iyi = ([], [])
    for t in o.tablolar:
        genislik = len(t["basliklar"]) or max((len(s) for s in t["satirlar"]), default=0)
        veri = [[h for _, h, _ in s] for s in t["satirlar"]
                if len(s) > 1 and not any(c >= max(genislik, 2) for _, _, c in s)]
        if len(veri) > len(en_iyi[1]):
            en_iyi = (t["basliklar"], veri)
    return en_iyi[0], en_iyi[1], _html_metin(html)


def _tutar_hucresi(h):
    """'1.234,56' gibi Türkçe tutar hücresini sayıya çevirir; diğerleri metin kalır."""
    return _tr_sayi(h) if isinstance(h, str) and re.fullmatch(r"-?\d{1,3}(\.\d{3})*,\d{2}", h.strip()) else h


def _html_sonucu(sorgu, kapsam, html, bos_mesaj):
    kolonlar, satirlar, metin = _html_tablosu(html)
    satirlar = [[_tutar_hucresi(h) for h in s] for s in satirlar]
    if satirlar:
        n = max(len(s) for s in satirlar)
        kolonlar = (kolonlar + [""] * n)[:n] if kolonlar else [f"Kolon {i + 1}" for i in range(n)]
        return _sonuc(sorgu, kapsam, "veri", f"{len(satirlar)} kayıt.", kolonlar, satirlar)
    if _kayit_yok_mesaji(metin):
        return _sonuc(sorgu, kapsam, "kayit_yok", metin[:200] or bos_mesaj)
    return _sonuc(sorgu, kapsam, "hata", "Beklenen tablo gelmedi: " + (metin[:200] or "boş yanıt"))


def _ay_geri(ay, yil, n):
    for _ in range(n):
        ay, yil = (12, yil - 1) if ay == 1 else (ay - 1, yil)
    return ay, yil


def _alti_ay():
    """Bugünden geriye 6 takvim ayı: 5 ay önceki ayın 1'i .. bugün (gelen evrak/bildirim/karşıt inceleme)."""
    bit = date.today()
    a, y = _ay_geri(bit.month, bit.year, 5)
    return date(y, a, 1), bit


class PencereYok(RuntimeError):
    """Ekranın GİB giriş penceresi yerine tam panel sayfası geldi (ekran E-Mükellef tarafında çalışmıyor olabilir)."""


def _panel_sayfasi_mi(ham):
    return "Yönetim Paneli" in ham[:5000] and "<title" in ham[:5000].lower()


def _modal_giris(ctx, sayfa, mid):
    """Sayfadaki 'Sorgula' düğmesinin ilk isteği: E-Mükellef bu adımda firmanın GİB oturumunu açar."""
    r = _get(ctx, sayfa, f"{sayfa}/modal/giris?id={mid}")
    if r.status != 200:
        raise RuntimeError(f"GİB giriş penceresi: HTTP {r.status}")
    ham = r.text()
    if _panel_sayfasi_mi(ham):
        # 18.11.2026: gelen evraklarda sitenin kendi "Sorgula" düğmesi de pencere yerine ana sayfayı aldı (E-Mükellef tarafı).
        raise PencereYok("E-Mükellef bu ekranda GİB giriş penceresi yerine ana sayfayı döndürdü; ekran şu an çalışmıyor olabilir "
                         "(E-Mükellef'te elle deneyin veya daha sonra tekrar çalıştırın).")
    metin = _html_metin(re.sub(r"<script.*?</script>", " ", ham, flags=re.S | re.I))
    if "Başarıyla" not in metin and re.search(r"hata|başarısız|yapılama|güvenlik kodu", metin, re.I):
        raise RuntimeError("GİB girişi yapılamadı: " + metin[:150])
    return r


def _liste_dogrula(liste):
    if not isinstance(liste, list) or any(not isinstance(x, dict) for x in liste):
        raise RuntimeError("Kayıtlar beklenen yapıda değil (liste/sözlük).")
    return liste


def iptal_itiraz(ctx, mid, ay, yil):
    s_ay, s_yil = _sonraki_ay(ay, yil)
    sorgu = "E-Arşiv Portal İptal/İtiraz Talepleri"
    kapsam = f"{AYLAR[ay - 1]} {yil} ve {AYLAR[s_ay - 1]} {s_yil}"
    sayfa = "e_arsiv_portal_iptal_itiraz"
    tum, hatalar = [], []
    try:
        for a, y in ((ay, yil), (s_ay, s_yil)):
            try:
                j = _json_tekrarli(ctx, sayfa, sayfa + "/sorgula", {"mukellef_id": str(mid), "ay": f"{a:02d}", "yil": str(y)})
                m = _mesaj(j)
                if not j.get("success"):
                    if not _kayit_yok_mesaji(m):
                        hatalar.append(f"{AYLAR[a - 1]} {y}: {m or 'yanıt yok'}")
                        if re.search(r"aynı anda birden fazla giriş", m or "", re.I):
                            # GİB e-Arşiv Portal oturumu başka yerde açık: dakikalarca sürüyor, ikinci ay da reddedilir (21.12.2026)
                            hatalar.append("GİB e-Arşiv Portal oturumu başka yerde açık; diğer ay sorulmadı — birkaç dakika sonra tekrar deneyin")
                            break
                    continue
                liste = _tek_liste(j.get("data"))
                if liste is None:
                    hatalar.append(f"{AYLAR[a - 1]} {y}: yanıtta liste yok")
                    continue
                tum += _liste_dogrula(liste)
            except OturumYok:
                raise
            except Exception as e:
                hatalar.append(f"{AYLAR[a - 1]} {y}: {e}")
        kolonlar, satirlar = _genel_tablo(tum) if tum else ([], [])
        notlar = [f"ACİL: {len(satirlar)} iptal/itiraz talebi var — faturaları kontrol edin."] if satirlar else []
        if hatalar:
            return _sonuc(sorgu, kapsam, "hata", " ".join(notlar + ["Sorgulanamayan ay: " + "; ".join(hatalar)]), kolonlar, satirlar)
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", "İptal/itiraz talebi yok.")
        return _sonuc(sorgu, kapsam, "veri", " ".join(notlar), kolonlar, satirlar)
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


def vergi_borcu(ctx, mid):
    sorgu = "Vergi Borcu"
    kapsam = "Toplam borç (bugün itibarıyla)"
    sayfa = "vergi_borc_sorgula"
    try:
        # DİKKAT: formdaki "mukellef_gonder" (mail/SMS ile müşteriye gönderir) bilerek GÖNDERİLMEZ; yalnız bu iki alan gider.
        j = _json_tekrarli(ctx, sayfa, sayfa + "/sorgula", {"mukellef_id": str(mid), "borcturu": "toplam"})
        data = j.get("data") if isinstance(j.get("data"), dict) else {}
        if not j.get("success") or not isinstance(data.get("borc"), dict):
            m = _mesaj(j)
            if _kayit_yok_mesaji(m):
                return _sonuc(sorgu, kapsam, "kayit_yok", m)
            return _sonuc(sorgu, kapsam, "hata", m or "Beklenmeyen yanıt.")
        notlar = []
        if data.get("gonderim"):
            notlar.append("UYARI: E-Mükellef gönderim kaydı döndü; müşteriye bildirim gitmiş olabilir, kontrol edin.")
        toplam = data["borc"].get("toplam") or {}
        asil, gz, top = (_tr_sayi(toplam.get(k)) for k in ("toplam_vabsum", "toplam_gzsum", "toplam_borc"))
        kalemler = _liste_dogrula(data["borc"].get("data") or [])
        if kalemler:
            kolonlar, satirlar = _genel_tablo(kalemler)
            notlar.insert(0, f"Asıl borç {asil}, gecikme zammı {gz}, toplam {top}.")
            return _sonuc(sorgu, kapsam, "veri", " ".join(notlar), kolonlar, satirlar, top)
        if top:
            return _sonuc(sorgu, kapsam, "veri", " ".join(["Borç var (kalem ayrıntısı gelmedi)."] + notlar),
                          ["Asıl borç", "Gecikme zammı", "Toplam borç"], [[asil, gz, top]], top)
        return _sonuc(sorgu, kapsam, "kayit_yok" if not notlar else "hata", " ".join(["Vergi borcu yok."] + notlar))
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


def odeme_alindi(ctx, mid, ay, yil):
    s_ay, s_yil = _sonraki_ay(ay, yil)
    sorgu = "Ödeme / Alındı (tüm vergiler)"
    kapsam = f"Ödeme ayı {AYLAR[ay - 1]} {yil} ve {AYLAR[s_ay - 1]} {s_yil}"
    sayfa = "emukellef/gib_odeme_alindi_sorgula"
    kolonlar = ["Vergi", "Vergi dönemi", "Ödeme tarihi", "Tutar", "Belge no", "Ödeme türü", "Vergi dairesi"]
    satirlar, hatalar = [], []
    try:
        for a, y in ((ay, yil), (s_ay, s_yil)):
            try:
                # 09.12.2026: E-Mükellef parametreyi "id" yerine "mukellef_id" istiyor, liste de data.list'te geliyor.
                j = _json_tekrarli(ctx, sayfa, sayfa + "/sorgula",
                                   {"mukellef_id": str(mid), "ay": f"{a:02d}", "yil": str(y), "vergikodu": "hepsi"})
                data = j.get("data") if isinstance(j.get("data"), dict) else {}
                if not j.get("success"):
                    m = _mesaj(j)
                    if not (data.get("notfound") or _kayit_yok_mesaji(m)):
                        hatalar.append(f"{AYLAR[a - 1]} {y}: {m or 'yanıt yok'}")
                    continue
                liste = data["list"] if "list" in data else data.get("odemeleralindilar")
                if not isinstance(liste, list):
                    hatalar.append(f"{AYLAR[a - 1]} {y}: yanıtta ödeme listesi yok (yapı değişmiş olabilir)")
                    continue
                for o in _liste_dogrula(liste):
                    satir = [o.get("vergiTurleri") or o.get("vergiKodu"), o.get("vergiDonemFormatted"), o.get("odemeTarihi"),
                             _sayi(o.get("odemeMiktar")), o.get("belgeNo"), o.get("odemeTuru"), o.get("vergiDairesiAdi")]
                    satirlar.append(satir)          # tekilleştirme yok: ödeme yalnız kendi ödeme ayında görünür
            except OturumYok:
                raise
            except Exception as e:
                hatalar.append(f"{AYLAR[a - 1]} {y}: {e}")
        toplam = _topla(s[3] for s in satirlar) if satirlar else None
        if hatalar:
            return _sonuc(sorgu, kapsam, "hata", f"{len(satirlar)} ödeme alındı; sorgulanamayan ay: " + "; ".join(hatalar), kolonlar, satirlar, toplam)
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", "Bu aylarda ödeme yok.", kolonlar)
        return _sonuc(sorgu, kapsam, "veri", f"{len(satirlar)} ödeme (önceki dönem beyannamelerinin ödenip ödenmediğini buradan kontrol edin).",
                      kolonlar, satirlar, toplam)
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


def tahsilat(ctx, mid, ay, yil):
    b_ay, b_yil = _ay_geri(ay, yil, 1)
    s_ay, s_yil = _sonraki_ay(ay, yil)
    sorgu = "GİB Tahsilat Bilgileri"
    kapsam = f"{AYLAR[b_ay - 1]} {b_yil} - {AYLAR[s_ay - 1]} {s_yil}, tüm vergi daireleri"
    sayfa = "emukellef/gib_tahsilat_bilgileri"
    kolonlar, satirlar, hatalar, bos = None, [], [], 0
    try:
        _modal_giris(ctx, sayfa, mid)
        r = _get(ctx, sayfa, f"{sayfa}/modal/tahsilat_bilgisi?id={mid}")
        if r.status != 200:
            return _sonuc(sorgu, kapsam, "hata", f"Tahsilat penceresi: HTTP {r.status}")
        vdler = list(dict.fromkeys(re.findall(r"""<option[^>]*value=['"](\d{6})['"]""", r.text())))
        if not vdler:
            return _sonuc(sorgu, kapsam, "hata", "Firmanın vergi dairesi seçenekleri okunamadı.")
        for vd in vdler:
            try:
                h = _post(ctx, sayfa, f"{sayfa}/tahsilat_sorgula", {"id": str(mid), "vd": vd, "vergikodu": "hepsi",
                                                                     "basay": f"{b_ay:02d}", "basyil": str(b_yil),
                                                                     "bitay": f"{s_ay:02d}", "bityil": str(s_yil),
                                                                     "vergi_borcu_sorgula": "Sorgula"}).text()
                k, s, metin = _html_tablosu(h)
                if s:
                    n = max(len(x) for x in s)
                    kolonlar = kolonlar or (["Vergi dairesi"] + ((k + [""] * n)[:n] if k else [f"Kolon {i + 1}" for i in range(n)]))
                    satirlar += [[vd] + [_tutar_hucresi(h) for h in x] for x in s]
                elif _kayit_yok_mesaji(metin):
                    bos += 1
                else:
                    hatalar.append(f"VD {vd}: " + (metin[:100] or "boş yanıt"))
            except OturumYok:
                raise
            except Exception as e:
                hatalar.append(f"VD {vd}: {e}")
        if hatalar:
            return _sonuc(sorgu, kapsam, "hata", f"{len(satirlar)} satır alındı; sorgulanamayan: " + "; ".join(hatalar), kolonlar, satirlar)
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", f"Tahsilat yok ({len(vdler)} vergi dairesi sorgulandı).")
        return _sonuc(sorgu, kapsam, "veri", f"{len(satirlar)} tahsilat satırı ({len(vdler)} vergi dairesi).", kolonlar, satirlar)
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e), kolonlar, satirlar)





def bildirimler(ctx, mid):
    bas, bit = _alti_ay()
    sorgu = "GİB Bildirimlerim"
    kapsam = f"{bas:%d.%m.%Y} - {bit:%d.%m.%Y}"
    sayfa = "emukellef/gib_bildirimlerim"
    try:
        _modal_giris(ctx, sayfa, mid)
        j = _ham_json(_post(ctx, sayfa, f"{sayfa}/sorgula", {"mukellef_id": str(mid), "baslangic_tarihi": f"{bas:%d.%m.%Y}",
                                                             "bitis_tarihi": f"{bit:%d.%m.%Y}"}), "bildirim")
        # Yanıt "success": "no_action" olabilir; asıl içerik data.func[...].data içindeki HTML tablodur.
        func = ((j.get("data") or {}).get("func") or {}) if isinstance(j, dict) and isinstance(j.get("data"), dict) else {}
        html = next((v.get("data") for v in func.values() if isinstance(v, dict) and isinstance(v.get("data"), str)), None)
        if html is None:
            return _sonuc(sorgu, kapsam, "hata", "Beklenmeyen yanıt: " + (_mesaj(j)[:150] if isinstance(j, dict) else ""))
        return _html_sonucu(sorgu, kapsam, html, "Bildirim yok.")
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


def karsit_inceleme(ctx, mid):
    bas, bit = _alti_ay()
    sorgu = "Gelen Karşıt İnceleme Tutanakları"
    kapsam = f"{bas:%d.%m.%Y} - {bit:%d.%m.%Y}, tüm durumlar"
    sayfa = "emukellef/gelen_karsit_inceleme_tutanaklari"
    try:
        j = _json_tekrarli(ctx, sayfa, sayfa + "/sorgula", {"id": str(mid), "durum": "", "baslangic": f"{bas:%d.%m.%Y}",
                                                            "bitis": f"{bit:%d.%m.%Y}"})
        data = j.get("data") if isinstance(j.get("data"), dict) else {}
        if not j.get("success"):
            if data.get("code") == "notfound":
                return _sonuc(sorgu, kapsam, "kayit_yok", _mesaj(j) or "Kayıt yok.")
            return _sonuc(sorgu, kapsam, "hata", _mesaj(j) or "Beklenmeyen yanıt.")
        liste = _liste_dogrula(data.get("list"))
        kolonlar, satirlar = _genel_tablo(liste)
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", "Kayıt yok.", kolonlar)
        return _sonuc(sorgu, kapsam, "veri", f"ACİL: {len(satirlar)} karşıt inceleme tutanağı — cevap süresini kontrol edin.", kolonlar, satirlar)
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", str(e))


# ================================================================ E-tebligat
TEBLIGAT_TAMAM = ("notfound", "already-downloaded")
TEBLIGAT_YOK = re.compile(r"^\s*listelenecek tebligat bulunamad", re.I)     # kurumda hiç tebligat yok (hata değil)


def _tarih_zaman(metin):
    m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})(?:\s+(\d{2}):(\d{2}))?", str(metin or ""))
    if not m:
        return None
    try:
        return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)), int(m.group(4) or 0), int(m.group(5) or 0))
    except ValueError:                                 # 00.00.0000 gibi geçersiz tarih
        return None


def _tebligat_id(satir):
    """DataTables satırının ilk hücresindeki <input name="Sec[]" value="..."> değeri (tebligat ID'si); yoksa None."""
    if not isinstance(satir, (list, tuple)) or not satir:
        return None
    for etiket in re.findall(r"<input\b[^>]*>", str(satir[0]), re.I):
        if re.search(r"""name\s*=\s*['"]?Sec\[\]""", etiket, re.I):
            m = re.search(r"""value\s*=\s*['"]?([^'"\s>]+)""", etiket, re.I)
            if m:
                return m.group(1)
    return None


def imzali_pdf_cikar(bayt):
    """E-tebligat dosyası CMS/PKCS#7 imzalı pakettir; içindeki PDF'i (%PDF- .. son %%EOF) çıkarır, açılamazsa None."""
    if not bayt:
        return None
    if bayt[:5] == b"%PDF-":
        return bayt
    i, j = bayt.find(b"%PDF-"), bayt.rfind(b"%%EOF")
    if i < 0 or j <= i:
        return None
    pdf = bayt[i:j + 5]
    try:
        from pypdf import PdfReader
        if len(PdfReader(io.BytesIO(pdf)).pages) < 1:
            return None
    except Exception:
        return None
    return pdf


def etebligat(ctx, mid, guncelle=True, iptal=lambda: False):
    """E-tebligatlar: (isteğe bağlı) GİB/kurum sorgusu -> son 6 ayın listesi -> her tebligatın imzalı dosyası.
    Döner: (sonuç, belgeler[{zaman, teblig, aciklama, birim, bayt}])"""
    bas, bit = _alti_ay()
    sorgu = "E-Tebligatlar"
    kapsam = f"{bas:%d.%m.%Y} - {bit:%d.%m.%Y} (gönderim tarihi)"
    sayfa = "etebligat_toplu_sorgula"
    notlar, hatalar, belgeler = [], [], []
    try:
        if guncelle and not iptal():
            # DİKKAT: formdaki "mukellef_gonder" (mail/SMS ile müşteriye gönderir) bilerek GÖNDERİLMEZ.
            j = _json_tekrarli(ctx, sayfa, sayfa + "/gib_sorgula", {"mukellef_id": str(mid), "tarih_baslangic": f"{bas:%d.%m.%Y}",
                                                                    "tarih_bitis": f"{bit:%d.%m.%Y}"})
            data = j.get("data") if isinstance(j.get("data"), dict) else {}
            if data.get("gonder"):
                notlar.append("UYARI: E-Mükellef gönderim bilgisi döndü; müşteriye bildirim gitmiş olabilir, kontrol edin.")
            kurumlar = data.get("tebligatlar")
            if not isinstance(kurumlar, dict):
                hatalar.append("Kurum sorgusu: " + (_mesaj(j) or "beklenmeyen yanıt"))
            else:
                yeni = []
                for kurum, v in kurumlar.items():
                    d = v.get("data") if isinstance(v, dict) and isinstance(v.get("data"), dict) else {}
                    ad = d.get("kurum_adi") or kurum
                    if isinstance(v, dict) and v.get("success"):
                        yeni.append(f"{ad}: {_html_metin(d.get('msg')) or 'yeni tebligat indirildi'}")
                    elif d.get("error_code") not in TEBLIGAT_TAMAM and not TEBLIGAT_YOK.search(_html_metin(d.get("msg"))):
                        hatalar.append(f"{ad}: {_html_metin(d.get('msg')) or d.get('error_code') or 'hata'}")
                    # Yalnız "Listelenecek tebligat bulunamadı." (hiç tebligatı olmayan firma) hata sayılmaz; başka "bulunamadı"lar hatadır
                notlar.append("Kurum sorgusu: " + ("; ".join(yeni) if yeni else "yeni tebligat yok") + ".")
        satirlar_ham, gorulen = [], set()
        for yil in sorted({bas.year, bit.year}):
            # DİKKAT: okundu="" "tümü" DEĞİL, yalnız okunmuşları döndürüyor (Erenay 11/2026: 1 okunmuş, 17 okunmamış kaçtı).
            # Okunmamış (0) ve okunmuş (1) ayrı istenir, tebligat ID'siyle (ilk hücredeki Sec[] checkbox değeri) tekilleştirilir.
            for okundu in ("0", "1"):
                form = [("draw", "1"), ("start", "0"), ("length", "-1"), ("user_id[]", str(mid)), ("ay", "tum-aylar"), ("yil", str(yil)),
                        ("birimler", ""), ("okundu", okundu), ("aciklama", "")]
                for s in _tablo_json(_post(ctx, sayfa, sayfa + "/datatable", form), sayfa + "/datatable"):
                    kimlik = _tebligat_id(s)
                    if kimlik is not None:
                        if kimlik in gorulen:
                            continue
                        gorulen.add(kimlik)
                    satirlar_ham.append(s)              # ID okunamazsa tekilleştirmeden ekle (kaybolmasın)
        kolonlar = ["Birim", "Gönderim zamanı", "Tebliğ zamanı", "Açıklama", "İndirme"]
        satirlar, acil = [], []
        for s in satirlar_ham:
            if iptal():
                notlar.append("İndirme iptal edildi; bazı tebligatlar indirilmedi.")
                hatalar.append("iptal")
                break
            h = [str(x) for x in s]
            if len(h) < 7:
                raise RuntimeError("E-tebligat satırı beklenen yapıda değil.")
            gonderim, teblig = _tarih_zaman(_html_metin(h[3])), _tarih_zaman(_html_metin(h[4]))
            birim, aciklama = _html_metin(h[2]), _html_metin(h[5])
            if gonderim is None:                       # sessizce atlanmasın: hata olarak görünsün
                hatalar.append(f"gönderim tarihi okunamayan tebligat ({_html_metin(h[3]) or '-'}): {aciklama}")
                continue
            if not (bas <= gonderim.date() <= bit):
                continue
            m = re.search(r"""href=['"]([^'"]*goruntule[^'"]*)['"]""", " ".join(h))
            durum = "bağlantı yok"
            if m:
                adres = unescape(m.group(1))
                adres = adres if adres.startswith("http") else ADRES + (adres if adres.startswith("/") else "/" + adres)
                r = _get(ctx, sayfa, adres)
                b = r.body()
                if r.status == 200 and b:
                    belgeler.append({"zaman": gonderim, "teblig": teblig, "aciklama": aciklama, "birim": birim, "bayt": b})
                    durum = "indirildi"
                else:
                    durum = f"İNDİRİLEMEDİ (HTTP {r.status})"
            if durum != "indirildi":
                hatalar.append(f"{gonderim:%d.%m.%Y} {aciklama}: {durum}")
            yakin = teblig or gonderim
            if (date.today() - yakin.date()).days <= 30:
                acil.append(f"{yakin:%d.%m.%Y} {aciklama} ({birim})")
            satirlar.append([birim, f"{gonderim:%d.%m.%Y %H:%M}", f"{teblig:%d.%m.%Y %H:%M}" if teblig else "", aciklama, durum])
        if acil:
            notlar.insert(0, f"ACİL: son 30 günde {len(acil)} tebligat: " + "; ".join(acil[:5]) + " — okuyun ve süreleri takip edin.")
        if hatalar:
            return _sonuc(sorgu, kapsam, "hata", " ".join(notlar + [f"{len(satirlar)} tebligat. Sorun: " + "; ".join(hatalar[:5])]), kolonlar, satirlar), belgeler
        if not satirlar:
            return _sonuc(sorgu, kapsam, "kayit_yok", " ".join(notlar + ["Bu aralıkta e-tebligat yok."]), kolonlar), []
        return _sonuc(sorgu, kapsam, "veri", " ".join(notlar + [f"{len(satirlar)} tebligat."]), kolonlar, satirlar), belgeler
    except OturumYok:
        raise
    except Exception as e:
        return _sonuc(sorgu, kapsam, "hata", " ".join(notlar + [str(e)])), belgeler

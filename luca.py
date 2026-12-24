"""Luca işlemleri (salt okunur): firma/dönem seçimi; Defteri Kebir, Mizan, Bordro Dökümü (Excel Liste) ve Akıllı Entegrasyon listesi.

Firma seçimi Luca ekranındaki firma/dönem kutusuyla yapılır (kullanıcının yaptığı gibi).
Rapor, Luca'nın yeni rapor sistemi üzerinden doğrudan HTTP ile istenir, takip edilir ve indirilir.
"""
import base64
import calendar
import io
import json
import re
import threading
import time
import zipfile
from datetime import date, datetime
from urllib.parse import urlparse

LUCA_GIRIS = "https://agiris.luca.com.tr/LUCASSO/giris.erp"   # kullanıcının giriş adresi (auygs.../giris.do doğrudan açılınca hata verir)
HOST_DESENI = re.compile(r"auygs\d*\.luca\.com\.tr")   # programın tarayıcısında numarasız (auygs.), normal Chrome'da numaralı (auygs13.) geliyor
KEBIR_BASLIK_ILK = "KEB"          # ilk sütun "KEBİR HESAP"
KEBIR_SUTUN_SAYISI = 14           # scripts/luca_kebir_ozet.py bu kadar sütun bekler


YEREL_YARDIMCI_PORT = 15822      # Luca Bağlantı Merkezi (LucaProxy): robotla SGK işleri (e-Bildirge, E-SGK/e-Vizite) buraya istek atar


def yerel_ag_izni(ctx, host="auygs.luca.com.tr"):
    """Luca kökenine Chrome'un 'yerel ağ erişimi' iznini verir (09.12.2026). Chrome 142+ https sayfadan localhost'a isteği
    izin istemine bağlıyor; programın ekran dışı penceresinde istemi onaylayan olmadığından LucaProxy isteği askıda kalıyordu.
    İzin yalnız HOST_DESENI'ne uyan Luca kökenine verilir (joker yok); bağlam ömrünce geçerli, profile yazılmaz.
    Döner: 'verildi' | 'zaten' | 'luca dışı' | 'HATA ...'. Tarayıcı açılışını asla bozmaz."""
    host = (host or "").lower()
    if not HOST_DESENI.fullmatch(host):
        return "luca dışı"
    try:
        verilen = ctx.__dict__.setdefault("_yerel_ag_kokenleri", set())
    except Exception:
        verilen = set()
    if host in verilen:
        return "zaten"
    try:
        ctx.grant_permissions(["local-network-access"], origin=f"https://{host}")
        verilen.add(host)
        return "verildi"
    except Exception as e:
        return f"HATA {str(e).splitlines()[0][:160]}"


class LucaHatasi(Exception):
    pass


class RaporHazirlanamadi(LucaHatasi):
    """Luca rapor işini bitirdi ama dosya üretmedi (durum 999 'Rapor dosyası bulunamadı'). Bir firmada o rapor uzun süredir
    alınmamışsa İLK istek böyle biter, hemen ardından yapılan istek başarılı olur (20.11.2026'da canlıda doğrulandı)."""


class Iptal(LucaHatasi):
    """Kullanıcı durdurdu (hata sayılmaz)."""


class DonemYok(LucaHatasi):
    """Firmanın Luca dönem listesinde istenen ayı içeren mali dönem yok (ör. yeni yılın dönemi henüz açılmamış)."""


class LucaKilitli(LucaHatasi):
    """Luca ekranı zaman aşımıyla kilitlendi ('Zaman Aşımı - Parola Girişi' penceresi): oturum yeniden açılmalı."""


# Luca'nın ekran zamanlayıcısı (javascript/common.js, 21.12.2026'da okundu): sayaç frm3'te çalışır (timeout 1.790.000 ms ≈ 30 dk) ve
# yalnız frm3'te yeni sayfa açılınca ya da "Yenile" (loadXMLDoc(0)) ile sıfırlanır; programın arka plan istekleri (.jq) sıfırlamaz.
# 28. dakikada "Zaman Aşımı … Yenile" penceresi (#yenile_window), 30. dakikada "Zaman Aşımı - Parola Girişi" (#parola_yenile_window,
# #timeoutParola) çıkar ve bütün çerçeveler #overlaybase perdesiyle örtülür: firma kutusundaki "Tamam" tıklanamaz. Günlükteki
# "Frame.click: Timeout" (53 kez, hepsi '#overlaybase intercepts pointer events') ve ardından gelen "açık firma beklenenle aynı
# değil" hatalarının (190 kez) kökü buydu.
_ENGEL_JS = """() => {
    const gor = e => { if (!e) return false; const s = getComputedStyle(e);
        return s.display !== 'none' && s.visibility !== 'hidden' && e.getClientRects().length > 0; };
    if (gor(document.querySelector('#parola_yenile_window')) || gor(document.querySelector('#timeoutParola'))) return 'parola';
    if (gor(document.querySelector('#yenile_window')) || gor(document.querySelector('#yenile'))) return 'yenile';
    return gor(document.querySelector('#overlaybase')) ? 'katman' : '';
}"""
_ENGEL_ONCELIK = {"": 0, "katman": 1, "yenile": 2, "parola": 3}


def engel_bak(pg):
    """Luca penceresini örten bir şey var mı: '' (yok) | 'katman' (başka ekrandan kalan pencere perdesi) | 'yenile' (zaman aşımı
    uyarısı) | 'parola' (ekran kilitli, parola istiyor). Salt okunur; hiçbir değer okumaz."""
    durum = ""
    for fr in pg.frames:
        try:
            d = fr.evaluate(_ENGEL_JS)
        except Exception:
            continue
        if _ENGEL_ONCELIK.get(d, 0) > _ENGEL_ONCELIK[durum]:
            durum = d
    return durum


def oturum_yenile(pg, pencere=False):
    """Luca oturum süresini ve ekran sayacını uzatır (zaman aşımı penceresindeki 'Yenile' düğmesinin yaptığı istek:
    RenewSessionServlet, renew=true). Parola istemez, parola göndermez; parola penceresi açıkken ÇAĞRILMAZ.
    pencere=False (sessiz, canlı tutma): yalnız istek + sayaç sıfırlama; ekrandaki pencere/perdelere dokunmaz.
    pencere=True (uyarı penceresi açıkken): Luca'nın kendi loadXMLDoc(0) işlevi (perdeyi de kaldırır). -> çağrıldı mı."""
    fr = pg.frame(name="frm3")
    if fr is None:
        return False
    try:
        return bool(fr.evaluate("""pencere => {
            if (document.querySelector('#timeoutParola')) return false;
            if (pencere) {
                if (typeof loadXMLDoc !== 'function') return false;
                loadXMLDoc(0);
                const w = document.querySelector('#yenile_window');
                if (w && window.$j) $j(w).detach();
                return true;
            }
            if (typeof StartSessionTimerToDisplay !== 'function') return false;
            fetch('RenewSessionServlet', {method: 'POST', credentials: 'same-origin',
                  headers: {'Content-type': 'application/x-www-form-urlencoded'}, body: 'renew=true&'})
                .then(r => { if (r.ok && !document.querySelector('#timeoutParola')) StartSessionTimerToDisplay(); })
                .catch(() => {});
            return true;
        }""", bool(pencere)))
    except Exception:
        return False


def engel_kaldir(pg, gunluk=None):
    """Tıklamayı engelleyen Luca penceresini giderir. Zaman aşımı uyarısında 'Yenile' yapılır; başka ekrandan kalan perde Luca'nın
    kendi hideOverlay() işleviyle kaldırılır. Ekran parola istiyorsa (kilit) hiçbir şey atlanmaz: LucaKilitli. -> ilk durum."""
    d = engel_bak(pg)
    if d == "yenile":
        oturum_yenile(pg, pencere=True)
        time.sleep(1.5)
        if gunluk:
            gunluk("Luca: zaman aşımı uyarısı çıkmıştı, oturum süresi 'Yenile' ile uzatıldı.")
        d2 = engel_bak(pg)
        if d2 == "parola":
            d = d2
        elif d2 == "katman":
            d = "yenile+katman"
    if d == "parola":
        raise LucaKilitli("Luca ekranı zaman aşımıyla kilitlenmiş (parola istiyor); Luca'ya yeniden giriş gerekiyor.")
    if d in ("katman", "yenile+katman"):
        fr = pg.frame(name="frm3")
        try:
            if fr is not None:
                fr.evaluate("() => { if (typeof hideOverlay === 'function') hideOverlay(); }")
        except Exception:
            pass
        if engel_bak(pg) == "katman":               # hideOverlay yoksa / yarıda kaldıysa: perdeyi çerçeve çerçeve gizle
            for c in pg.frames:
                try:
                    c.evaluate("""() => { const o = document.querySelector('#overlaybase'); if (o) o.style.display = 'none';
                        document.querySelectorAll('select').forEach(s => { if (s.style.visibility === 'hidden') s.style.visibility = 'visible'; }); }""")
                except Exception:
                    pass
        if gunluk and d == "katman":
            gunluk("Luca: önceki ekrandan kalan pencere perdesi kaldırıldı.")
    return d


def luca_sayfasi(ctx):
    """Programın tarayıcısında açık Luca uygulama sayfasını bulur (yoksa None).
    Luca, ortak giriş ekranından ayrı bir pencerede açılır; o pencere de aynı tarayıcıya aittir."""
    adaylar = []
    for pg in ctx.pages:
        if pg.is_closed():
            continue
        if HOST_DESENI.fullmatch(urlparse(pg.url).hostname or ""):
            if pg.frame(name="frm4") is not None:
                return pg
            adaylar.append(pg)
    return adaylar[0] if adaylar else None


def sayfa_listesi(ctx):
    """Tanı için açık sekmelerin adresleri (sorgu dizesi olmadan)."""
    liste = []
    for pg in ctx.pages:
        if not pg.is_closed():
            u = urlparse(pg.url)
            liste.append(f"{u.hostname or u.scheme}{u.path}")
    return liste


# ================================================================ giriş (bilgileri kullanıcı programa girer; günlüğe yazılmaz)
GIRIS_HOST = "agiris.luca.com.tr"
PORTAL_YOLU = "/LUCASSO/main.erp"                 # girişten sonraki paket seçim ekranı
PAKET_SECICI = "[onclick*=\"'formTarget')\"]"      # "LUCA MALİ MÜŞAVİR PAKETİ" kutuları (logo + yazı; ikisi de aynı işi yapar)


def _giris_sayfasi(ctx):
    for pg in ctx.pages:
        if not pg.is_closed() and (urlparse(pg.url).hostname or "") == GIRIS_HOST:
            return pg
    return ctx.new_page()


def portal_sayfasi(ctx):
    """Girişten sonraki ortak ekran (paket seçimi) açıksa o sayfa, değilse None."""
    for pg in ctx.pages:
        if not pg.is_closed() and urlparse(pg.url).path.split(";")[0] == PORTAL_YOLU:
            return pg
    return None


# Luca'nın uyarı kutusu (eski SweetAlert2: .swal2-modal; yeni sürüm .swal2-popup). Görünürse metni (düğme yazıları hariç) döner.
_UYARI_JS = """() => {
    for (const s of ['.swal2-modal', '.swal2-popup', '.sweet-alert']) {
        const p = document.querySelector(s);
        if (p && (p.offsetWidth || p.offsetHeight)) {
            const parca = [...p.querySelectorAll('h2, .swal2-title, .swal2-content, .swal2-html-container, p')]
                .filter(e => e.offsetWidth || e.offsetHeight).map(e => e.innerText.replace(/\\s+/g, ' ').trim()).filter(Boolean);
            const t = (parca.length ? [...new Set(parca)].join(' — ') : p.innerText.replace(/\\s+/g, ' ').trim());
            if (t) return t;
        }
    }
    return '';
}"""


# Giriş sayfasının yapısı (değerler OKUNMAZ): görünür metin kutuları, resimler, çerçeveler, robot doğrulaması var mı.
_YAPI_JS = """() => {
    const gorunur = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
    const girdiler = [...document.querySelectorAll('input')]
        .filter(i => !['hidden', 'button', 'submit', 'checkbox', 'radio', 'image', 'reset'].includes(i.type) && gorunur(i))
        .map(i => ({name: i.name || '', id: i.id || '', type: i.type || '', dolu: !!i.value}));
    const resimler = [...document.images].filter(gorunur).map(i => ({src: (i.getAttribute('src') || '').split('?')[0].slice(-60), id: i.id || '',
                                                                     w: i.naturalWidth, h: i.naturalHeight}));
    const cerceveler = [...document.querySelectorAll('iframe')].map(f => (f.getAttribute('src') || '').slice(0, 70));
    const robot = !!document.querySelector('.g-recaptcha, .h-captcha, .cf-turnstile, [data-sitekey], iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"]');
    return {yeni: !window.__kdv_isaret, girdiler, resimler, cerceveler, robot,
            metin: (document.body ? document.body.innerText : '').replace(/\\s+/g, ' ').trim().slice(0, 400)};
}"""
BILINEN_ALANLAR = ("musteriNo", "kullaniciAdi", "parola")


# Sayfadaki görünür düğmeler (değer içermez: yalnız düğme yazısı ve çağırdığı işlev). Her adaya geçici bir numara özniteliği konur.
_DUGMELER_JS = """() => {
    const gorunur = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
    return [...document.querySelectorAll('input[type=button], input[type=submit], input[type=image], button, a[onclick], [onclick]')]
        .filter(gorunur).map((e, i) => {
            e.setAttribute('data-kdv-no', String(i));
            return {i: i, etiket: e.tagName, tur: (e.getAttribute('type') || '').toLowerCase(),
                    yazi: (e.value || e.innerText || e.getAttribute('alt') || e.getAttribute('title') || '').replace(/\\s+/g, ' ').trim().slice(0, 40),
                    onclick: (e.getAttribute('onclick') || '').replace(/\\s+/g, ' ').slice(0, 80), sinif: String(e.className || '').slice(0, 40),
                    formda: !!e.closest('form')};
        });
}"""
GONDER_YAZILARI = {"giris", "giris yap", "devam", "devam et", "dogrula", "onayla", "tamam", "gonder"}


def _duz(metin):
    return str(metin or "").replace("İ", "i").replace("I", "ı").lower().translate(str.maketrans("çğıöşü", "cgiosu")).strip()


def _dugme_puani(a):
    """Giriş formunu gönderen düğme olma olasılığı (sanal klavye tuşları ve bilgi bağlantıları dışlanır)."""
    o, y = _duz(a["onclick"]), _duz(a["yazi"])
    if o.startswith("login_") or "keypad" in a["sinif"].lower() or o.startswith(("opentarget", "swtalert")):
        return -1
    puan = 0
    if re.search(r"giris\w*\s*\(", o) or "submit(" in o:      # girisbtn() gibi bir işlev ya da formu gönderme ("giris.erp" bağlantısı sayılmaz)
        puan += 3
    if "location" in o:                             # başka sayfaya giden bağlantı (ör. "Luca Giriş Ekranı")
        puan -= 3
    if y in GONDER_YAZILARI:
        puan += 2
    if a["etiket"] == "INPUT" and a["tur"] in ("submit", "button") and a["formda"]:
        puan += 1
    if a["tur"] == "submit" or (a["etiket"] == "BUTTON" and a["formda"]):
        puan += 1
    return puan


def _gonder_dugmesi(pg):
    """(seçici | None, adayların değer içermeyen özeti)."""
    adaylar = pg.evaluate(_DUGMELER_JS)
    ozet = "; ".join(f"{a['etiket']}/{a['tur']} yazı={a['yazi']!r} işlev={a['onclick'][:45]!r} puan={_dugme_puani(a)}"
                     for a in adaylar if _dugme_puani(a) >= 0)[:900]
    en = max(adaylar, key=_dugme_puani, default=None)
    if en is None or _dugme_puani(en) < 2:
        return None, ozet
    return f"[data-kdv-no='{en['i']}']", ozet


def _ek_girdiler(yapi):
    """Üye no / kullanıcı adı / parola dışındaki görünür metin kutuları (güvenlik kodu ya da doğrulama kodu alanı)."""
    return [g for g in yapi["girdiler"] if g["id"] not in BILINEN_ALANLAR and g["name"] not in BILINEN_ALANLAR
            and g["type"] in ("text", "tel", "number", "")]


def _girdi_secici(g):
    return f"#{g['id']}" if g["id"] else f"input[name='{g['name']}']"


def _yapi_ozeti(yapi):
    """Tanı için sayfa yapısının değer içermeyen özeti."""
    return ("girdiler=" + ", ".join(f"{g['name'] or g['id']}:{g['type']}" for g in yapi["girdiler"])
            + "; resimler=" + ", ".join(f"{r['src']}({r['w']}x{r['h']})" for r in yapi["resimler"][:8])
            + "; çerçeveler=" + ", ".join(yapi["cerceveler"][:4]) + f"; robot={yapi['robot']}")


_SURE_YERI = threading.local()  # son giriş adımlarının süreleri [(ad, sn)] — tanı için (değer içermez); tarayici.py ayrıntı günlüğüne
                                 # yazar. İş parçacığına özel: Luca işçi havuzunda (luca_havuz.py) eşzamanlı girişler karışmasın.


def _sureler():
    l = getattr(_SURE_YERI, "liste", None)
    if l is None:
        l = _SURE_YERI.liste = []
    return l


def _sure(ad, t0):
    """Adımın süresini kaydeder; sonraki adım için yeni başlangıç zamanını döner."""
    simdi = time.perf_counter()
    _sureler().append((ad, simdi - t0))
    return simdi


def sure_ozeti():
    """Son girişin adım süreleri (okununca sıfırlanır)."""
    ozet = ", ".join(f"{ad} {sn:.1f} sn" for ad, sn in _sureler())
    del _sureler()[:]
    return ozet


# Güvenlik kodu resmi: görünür ve yüklenmiş captcha resmini işaretler, DOĞAL boyutunda PNG olarak verir (sayfada küçültülmüş olabilir).
# Resmin adresi yeniden İSTENMEZ: her istek yeni kod üretir, ekrandaki geçersizleşir. '' = resim hazır değil, 'oge' = canvas okunamadı.
_CAPTCHA_JS = """() => {
    const i = [...document.images].find(r => /captcha/i.test((r.getAttribute('src') || '') + ' ' + r.id) && r.getClientRects().length
                                             && r.complete && r.naturalWidth >= 80 && r.naturalHeight >= 25);
    if (!i) return '';
    i.setAttribute('data-kdv-captcha', '1');
    try {
        const c = document.createElement('canvas');
        c.width = i.naturalWidth; c.height = i.naturalHeight;
        const x = c.getContext('2d');
        x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height);
        x.drawImage(i, 0, 0);
        return c.toDataURL('image/png');
    } catch (e) { return 'oge'; }
}"""


def _captcha_resmi(pg, bekle_sn=3):
    """Yalnız güvenlik kodu resmi (PNG); bekle_sn içinde yüklenmezse ya da alınamazsa b"". Program kodu ÇÖZMEZ, resim kullanıcıya gösterilir."""
    son = time.time() + bekle_sn
    while True:
        try:
            r = pg.evaluate(_CAPTCHA_JS)
            if r.startswith("data:image/png;base64,"):
                return base64.b64decode(r.split(",", 1)[1])
            if r == "oge":
                return pg.locator("[data-kdv-captcha]").first.screenshot(timeout=3000)
        except Exception:
            pass                                    # sayfa geçiş hâlinde olabilir: süre dolana kadar yeniden bakılır
        if time.time() >= son:
            return b""
        pg.wait_for_timeout(200)


def _dogrulama_goruntusu(pg, girdi, iki_asamali=False):
    """Luca'nın istediği doğrulamanın görüntüsü (PNG): güvenlik kodunun kendi resmi (23.12.2026: çevresiyle çekilince pencerede
    okunmuyordu); resim yoksa giriş formu; form yoksa/çok büyükse kod kutusunun çevresi; alınamazsa b"".
    Hiçbir adım uzun beklemez. 27.11.2026: iki aşamalı doğrulama sayfasında 'girisForm' adlı form YOK; zaman aşımı verilmeyen
    bounding_box() onu 30 sn bekliyordu (her Luca girişi yarım dakika gecikiyordu)."""
    if not iki_asamali:                             # Authenticator ekranında resim yok
        resim = _captcha_resmi(pg)
        if resim:
            return resim
    try:
        form = pg.locator("form[name=girisForm]").first
        if form.count():                            # count() beklemez
            kutu = form.bounding_box(timeout=1500)
            if kutu and 150 <= kutu["width"] <= 760 and 80 <= kutu["height"] <= 620:
                return form.screenshot(timeout=5000)
    except Exception:
        pass
    k = None
    try:
        k = pg.locator(_girdi_secici(girdi)).first.bounding_box(timeout=1500)
    except Exception:
        pass
    k = k or {"x": 300, "y": 300, "width": 200, "height": 30}
    boyut = pg.viewport_size or {"width": 1280, "height": 900}
    x, y = max(0, k["x"] - 300), max(0, k["y"] - 220)
    try:
        return pg.screenshot(clip={"x": x, "y": y, "width": min(720, boyut["width"] - x), "height": min(340, boyut["height"] - y)},
                             timeout=5000)
    except Exception:
        return b""                                  # görüntü alınamadı: kod adımı yine de sürer (arayüz bunu bildirir)


def _gonder_ve_bekle(pg, gizli, bekle_sn, kod_girdisi=None):
    """Formu gönderir (GİRİŞ düğmesi; bulunamazsa kod kutusunda Enter) ve sonucu bekler
    -> ('tamam', '') | ('dogrulama', {resim, mesaj, yapi}) | ('robot', mesaj) | ('hata', mesaj) | ('belirsiz', mesaj)."""
    uyarilar = []
    dinle = lambda d: (uyarilar.append(d.message), d.dismiss())      # noqa: E731  (alert pencereleri)
    pg.on("dialog", dinle)
    t0 = time.perf_counter()
    try:
        pg.evaluate("() => { window.__kdv_isaret = 1; }")           # sayfanın yeniden yüklendiğini anlamak için
        dugme, dugmeler = _gonder_dugmesi(pg)
        if dugme:
            _tikla(pg, dugme, "Luca giriş düğmesi")
        elif kod_girdisi:                           # düğme tanınamadı: kod kutusunda Enter (kullanıcının yapacağı gibi)
            pg.locator(kod_girdisi).first.press("Enter")
        else:
            raise LucaHatasi("Luca giriş düğmesi sayfada bulunamadı. Görülen düğmeler: " + (dugmeler or "yok"))
        son = time.time() + bekle_sn
        yapi = None
        while time.time() < son:
            pg.wait_for_timeout(400)
            try:
                if urlparse(pg.url).path.split(";")[0] == PORTAL_YOLU:
                    return "tamam", ""
                metin = pg.evaluate(_UYARI_JS)
                yapi = pg.evaluate(_YAPI_JS)
            except Exception:
                continue                             # sayfa geçiş hâlinde
            if metin:
                return "hata", _ayikla(metin, gizli)[:300]
            if uyarilar:
                return "hata", _ayikla(uyarilar[-1], gizli)[:300]
            if not yapi["yeni"]:
                continue                             # form henüz gönderilmedi / yanıt gelmedi
            if yapi["robot"]:
                return "robot", "Luca bu girişte tarayıcıda robot doğrulaması istiyor; 'Tarayıcıda elle giriş yap' ile girin."
            ek = _ek_girdiler(yapi)
            if ek:                                   # Luca ek doğrulama istiyor (güvenlik kodu / doğrulama kodu)
                mesaj = _ayikla(yapi["metin"], gizli)
                yerler = [x for x in (mesaj.find("İki aşamalı"), mesaj.find("Captcha"), mesaj.find("Güvenlik"), mesaj.find("doğrulama")) if x >= 0]
                i = min(yerler) if yerler else 0
                try:
                    dugme_ozeti = _gonder_dugmesi(pg)[1]
                except Exception:
                    dugme_ozeti = "okunamadı"
                # Authenticator (TOTP) ekranı mı: "İki Aşamalı Doğrulama ... Authenticator ... 6 haneli" + tek kutu, captcha yok.
                # Belirsizse False: kod kullanıcıdan istenir (program kendiliğinden kod göndermez).
                metin_duz = _duz(yapi["metin"])
                iki_asamali = (len(ek) == 1 and "iki asamali dogrulama" in metin_duz and "authenticator" in metin_duz
                               and "captcha" not in (ek[0]["id"] + ek[0]["name"]).lower()
                               and not any("captcha" in (r["src"] + r["id"]).lower() for r in yapi["resimler"]))
                tg = time.perf_counter()
                resim = _dogrulama_goruntusu(pg, ek[0], iki_asamali)      # güvenlik kodu resminin yüklenmesini bekler
                _sure("doğrulama görüntüsü", tg)
                return "dogrulama", {"resim": resim, "mesaj": mesaj[i:i + 220], "iki_asamali": iki_asamali,
                                     "yapi": f"{_yapi_ozeti(yapi)}; kod kutusu={_girdi_secici(ek[0])}; düğmeler: {dugme_ozeti}"}
        tani = ""
        try:
            yapi = yapi or pg.evaluate(_YAPI_JS)
            tani = (f"kalınan sayfa: {urlparse(pg.url).path.split(';')[0]} — {pg.title()[:60]}; ekranda: {_ayikla(yapi['metin'], gizli)[:200]!r}; "
                    f"yapı: {_yapi_ozeti(yapi)}; düğmeler: {dugmeler}")
        except Exception:
            tani = "sayfa okunamadı"
        return "belirsiz", f"Luca girişinin sonucu anlaşılamadı ({tani}). 'Tarayıcıda elle giriş' ile deneyin."
    finally:
        _sure("gönderim ve sonuç (toplam)", t0)
        try:
            pg.remove_listener("dialog", dinle)
        except Exception:
            pass


def _bilgileri_yaz(pg, musteri_no, kullanici, parola, yalniz_bos=False):
    for secici, deger in (("#musteriNo", musteri_no), ("#kullaniciAdi", kullanici), ("#parola", parola)):
        kutu = pg.locator(secici).first
        if not kutu.count() or not kutu.is_visible():
            continue
        if yalniz_bos and kutu.input_value():
            continue
        _klavyeyle_yaz(kutu, deger)


def _klavyeyle_yaz(kutu, deger):
    """Kutuyu temizleyip değeri tuş tuş yazar (kullanıcının yazması gibi: keydown/keypress/input/keyup olayları oluşur)."""
    kutu.click()
    kutu.fill("")
    kutu.press_sequentially(str(deger), delay=35)
    if kutu.input_value() != str(deger):           # sanal klavye vb. araya girdiyse doğrudan yazılır
        kutu.fill(str(deger))


def giris_yap(ctx, musteri_no, kullanici, parola, bekle_sn=45):
    """Luca ortak giriş formunu doldurup gönderir.
    Döner: ('tamam', '') | ('dogrulama', {resim: PNG, mesaj}) | ('robot', mesaj) | ('hata', mesaj) | ('belirsiz', mesaj).
    'dogrulama': Luca ek kod istiyor (iki aşamalı doğrulama kapalıysa güvenlik kodu). Program kodu ÇÖZMEZ; resim kullanıcıya
    gösterilir, yazdığı kod giris_kod() ile gönderilir. Parola ve diğer bilgiler hiçbir yere yazılmaz; hata metninden de ayıklanır."""
    del _sureler()[:]
    t = time.perf_counter()
    pg = _giris_sayfasi(ctx)
    pg.goto(LUCA_GIRIS, timeout=60_000)
    if urlparse(pg.url).path.split(";")[0] == PORTAL_YOLU:      # oturum zaten açık
        return "tamam", ""
    try:
        pg.wait_for_selector("#musteriNo", state="visible", timeout=30_000)
    except Exception:
        return "belirsiz", "Luca giriş sayfası beklenen yapıda açılmadı."
    t = _sure("giriş sayfası", t)
    _bilgileri_yaz(pg, musteri_no, kullanici, parola)
    _sure("bilgileri yazma", t)
    return _gonder_ve_bekle(pg, (musteri_no, kullanici, parola), bekle_sn)


def giris_kod(ctx, musteri_no, kullanici, parola, kod, bekle_sn=45, yeniden_baslat=True):
    """Luca'nın istediği kodu (kullanıcının yazdığı) forma yazıp gönderir; dönüş giris_yap ile aynıdır.
    yeniden_baslat=False (otomatik giriş): form başa döndüyse parola yeniden gönderilmez, 'belirsiz' döner."""
    pg = _giris_sayfasi(ctx)
    if urlparse(pg.url).path.split(";")[0] == PORTAL_YOLU:
        return "tamam", ""
    try:
        yapi = pg.evaluate(_YAPI_JS)
    except Exception:
        yapi = None
    ek = _ek_girdiler(yapi) if yapi else []
    if not ek:                                       # form başa dönmüş: baştan başlanır (yeni kod istenir)
        if not yeniden_baslat:
            return "belirsiz", "Luca doğrulama formu başa döndü"
        return giris_yap(ctx, musteri_no, kullanici, parola, bekle_sn)
    if not pg.url.startswith(LUCA_GIRIS.split("/LUCASSO/")[0] + "/"):
        raise LucaHatasi("Luca giriş sayfası beklenen adreste değil; kod gönderilmedi.")
    del _sureler()[:]
    t = time.perf_counter()
    _bilgileri_yaz(pg, musteri_no, kullanici, parola, yalniz_bos=True)
    _klavyeyle_yaz(pg.locator(_girdi_secici(ek[0])).first, kod)
    _sure("kod yazma", t)
    return _gonder_ve_bekle(pg, (musteri_no, kullanici, parola, kod), bekle_sn, kod_girdisi=_girdi_secici(ek[0]))


def _tikla(pg, secici, ad):
    """Öğeye tıklar. Aynı işi yapan birden çok öğe varsa (logo + yazı) sırayla dener; öğe başka bir öğenin altında kalıyor ya da
    sürekli hareket ediyorsa (Playwright tıklamayı güvenli bulmaz) öğenin KENDİ tıklama olayını tetikler (kullanıcının tıklamasıyla aynı işlev)."""
    kutular = pg.locator(secici)
    n = kutular.count()
    if not n:
        raise LucaHatasi(f"{ad} sayfada bulunamadı.")
    for i in range(min(n, 4)):
        try:
            kutular.nth(i).click(timeout=4000)
            return "tıklandı"
        except Exception:
            continue
    try:
        kutular.first.dispatch_event("click")
        return "olay tetiklendi"
    except Exception as e:
        raise LucaHatasi(f"{ad} tıklanamadı: {str(e).splitlines()[0][:150]}")


def _ayikla(metin, gizliler):
    for g in gizliler:
        if g and len(str(g)) >= 3:
            metin = metin.replace(str(g), "•••")
    return metin


def _pencere_ozeti(ctx):
    """Tanı: açık pencerelerin adresi, başlığı, çerçeveleri ve ekrandaki ilk metin (giriş bilgisi içermez)."""
    ozet = []
    for pg in ctx.pages:
        if pg.is_closed():
            continue
        u = urlparse(pg.url)
        try:
            b = pg.evaluate("""() => ({baslik: document.title || '', metin: (document.body ? document.body.innerText : '').replace(/\\s+/g, ' ').trim().slice(0, 140),
                                       cerceve: [...document.querySelectorAll('frame, iframe')].map(f => f.name || f.id || '?').slice(0, 12)})""")
        except Exception:
            b = {"baslik": "?", "metin": "okunamadı", "cerceve": []}
        ozet.append(f"{u.hostname or u.scheme}{u.path.split(';')[0]} [başlık {b['baslik'][:40]!r}; çerçeveler {','.join(b['cerceve']) or 'yok'}; ekranda {b['metin']!r}]")
    return " || ".join(ozet) or "açık pencere yok"


def sso_tanisi(istek):
    """ssoGiris.do isteğinin DEĞER İÇERMEYEN özeti: yöntem, form alan adları ve değer uzunlukları, başlıklardan referer/origin yolu."""
    from urllib.parse import parse_qsl
    try:
        alanlar = parse_qsl(istek.post_data or "", keep_blank_values=True)
    except Exception:
        alanlar = []
    b = istek.headers
    return (f"{istek.method}; alanlar=" + (", ".join(f"{a}:{len(v)}" for a, v in alanlar) or "yok")
            + f"; referer={urlparse(b.get('referer', '')).hostname}{urlparse(b.get('referer', '')).path.split(';')[0]}"
            + f"; origin={b.get('origin', '-')}; çerez={'var' if b.get('cookie') else 'yok/görünmüyor'}")


def _sayfa_metni(r):
    """Hata yanıtının görünür metni (kısa; giriş bilgisi içermez)."""
    try:
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", r.text())).strip()[:300]
    except Exception as e:
        return f"okunamadı ({type(e).__name__})"


def _uygulama_hazir(ctx):
    pg = luca_sayfasi(ctx)
    if pg is None:
        return None
    fr = pg.frame(name="frm4")
    try:
        return pg if fr is not None and fr.query_selector("select[name=SirketCombo]") else None
    except Exception:
        return None


def uygulama_ac(ctx, deneme_sayisi=3, bekle_sn=25, gunluk=lambda m: None):
    """Ortak ekranda 'LUCA MALİ MÜŞAVİR PAKETİ'ni açar (yeni pencere) ve firma kutulu uygulama sayfasını döner.
    Luca penceresi bazen boş açılır (kullanıcı da elle kullanırken görüyor); o zaman pencere kapatılıp kutuya yeniden tıklanır."""
    pg = _uygulama_hazir(ctx)
    if pg is not None:
        return pg
    portal = portal_sayfasi(ctx)
    if portal is None:
        raise LucaHatasi("Luca'ya giriş yapılmamış (ortak giriş ekranı açık değil).")
    uyari = portal.evaluate(_UYARI_JS)
    if uyari:                                       # ortak ekranda Luca'nın bir uyarısı açık: kullanıcı görmeli, program kapatmaz
        raise LucaHatasi(f"Luca ortak ekranında bir uyarı var: {uyari[:220]!r}. 'Tarayıcıda elle giriş yap' ile açıp uyarıyı kapatın.")
    try:                                            # ortak ekran tam yüklenmeden tıklanmasın (kullanıcı da yüklenince tıklar)
        portal.wait_for_load_state("load", timeout=15_000)
    except Exception:
        pass
    portal.wait_for_timeout(1500)
    durum = ""
    yanitlar = []                                   # tanı: Luca sunucusunun sayfa yanıtları (durum kodu, yönlendirme, boyut; içerik yazılmaz)

    def yanit(r):
        try:
            if r.request.resource_type != "document" or not (urlparse(r.url).hostname or "").endswith("luca.com.tr"):
                return
            b = r.headers
            konum = f" -> {urlparse(b['location']).path.split(';')[0]}" if b.get("location") else ""
            yanitlar.append(f"{r.request.method} {urlparse(r.url).path.split(';')[0]}: {r.status}{konum} [{b.get('content-type', '?')[:24]}, {b.get('content-length', '?')} bayt]")
            if "ssoGiris" in r.url:
                yanitlar.append("ssoGiris isteği: " + sso_tanisi(r.request) + (" | hata sayfası: " + _sayfa_metni(r) if r.status >= 400 else ""))
        except Exception:
            pass

    def basarisiz(r):
        try:
            if r.resource_type == "document":
                yanitlar.append(f"BAŞARISIZ {r.method} {urlparse(r.url).path.split(';')[0]}: {r.failure}")
        except Exception:
            pass
    ctx.on("response", yanit)
    ctx.on("requestfailed", basarisiz)
    try:
        for deneme in range(1, deneme_sayisi + 1):
            onceki = [p for p in ctx.pages if not p.is_closed()]
            del yanitlar[:]
            nasil = _tikla(portal, PAKET_SECICI, "'LUCA MALİ MÜŞAVİR PAKETİ' kutusu")
            son = time.time() + bekle_sn
            while time.time() < son:
                portal.wait_for_timeout(500)         # gerçek çağrı: yeni pencere olayları işlenir
                pg = _uygulama_hazir(ctx)
                if pg is not None:
                    return pg
            durum = _pencere_ozeti(ctx)
            ek = []
            for yeni_pg in [p for p in ctx.pages if not p.is_closed() and p not in onceki]:
                try:
                    ek.append(str(yeni_pg.evaluate("""() => ({hazir: document.readyState, html: document.documentElement ? document.documentElement.outerHTML.length : 0,
                        betik: document.scripts.length, dis: window.outerWidth + 'x' + window.outerHeight, ic: window.innerWidth + 'x' + window.innerHeight,
                        acan: !!window.opener, ad: window.name})""")))
                except Exception as e:
                    ek.append("okunamadı: " + str(e).splitlines()[0][:80])
            gunluk(f"Luca paketi {deneme}. denemede {bekle_sn} sn içinde açılmadı ({nasil}). Pencereler: {durum}. "
                   f"Sunucu yanıtları: {'; '.join(yanitlar) or 'yok'}. Yeni pencere: {' | '.join(ek) or 'yok'}")
            if any("ssoGiris.do: 500" in y for y in yanitlar):
                # 27.11.2026: giriş kutuları fill() ile doldurulunca giriş kabul ediliyor ama paket açılışı (ssoGiris.do) 500 veriyordu;
                # tuş tuş yazınca (_klavyeyle_yaz) düzeldi. Yine olursa yeniden denemek işe yaramaz: ayrıntı günlükte.
                raise LucaHatasi("Luca paketi açılmadı (Luca sunucusu ssoGiris hatası verdi; ayrıntı günlükte). Açık pencerede Luca'dan çıkış "
                                 "yapıp 'Tarayıcıda elle giriş yap' ile girin.")
            for yeni_pg in [p for p in ctx.pages if not p.is_closed() and p not in onceki]:      # bu denemede açılan boş/yarım pencere
                try:
                    yeni_pg.close()
                except Exception:
                    pass
            if portal.is_closed() or urlparse(portal.url).path.split(";")[0] != PORTAL_YOLU:
                break                                # ortak ekran gitti: yeniden denemenin anlamı yok
    finally:
        for olay, isleyici in (("response", yanit), ("requestfailed", basarisiz)):
            try:
                ctx.remove_listener(olay, isleyici)
            except Exception:
                pass
    raise LucaHatasi(f"Luca uygulaması {deneme_sayisi} denemede açılmadı (ayrıntı günlükte). Son görülen: {durum[:300]}")


def firma_listesi(pg):
    """Luca firma kutusundaki firmalar: [(sirket_id, ad)]."""
    fr = _cerceve(pg, "frm4")
    return [(str(v), str(t)) for v, t in fr.evaluate(
        "() => Array.from(document.querySelector('select[name=SirketCombo]').options).map(o => [o.value, o.text.trim()])")
            if v and str(v) != "0" and str(t).strip()]


def _cerceve(pg, ad, bekle_sn=15):
    son = time.time() + bekle_sn
    while time.time() < son:
        fr = pg.frame(name=ad)
        if fr is not None:
            try:
                if fr.query_selector("select[name=SirketCombo]") or ad != "frm4":
                    return fr
            except Exception:
                pass
        time.sleep(0.5)
    raise LucaHatasi(f"Luca ekranında '{ad}' çerçevesi bulunamadı (Luca ana sayfası açık mı?).")


def secili_firma(pg):
    fr = _cerceve(pg, "frm4")
    return fr.evaluate("""() => {
        const s = document.querySelector('select[name=SirketCombo]'), d = document.querySelector('select[name=DonemCombo]');
        return {sirket_id: s.value, sirket: s.options[s.selectedIndex] ? s.options[s.selectedIndex].text.trim() : '',
                donem_id: d.value, donem: d.options[d.selectedIndex] ? d.options[d.selectedIndex].text.trim() : '',
                // kutu değiştirilmiş ama 'Tamam'la onaylanmamış: kutudaki firma Luca'da açık DEĞİL (21.12.2026)
                bekleyen: Array.from(document.querySelectorAll('button')).some(
                    b => (b.innerText || '').trim() === 'Tamam' && b.offsetParent !== null)};
    }""")


def _taban(pg):
    return f"https://{urlparse(pg.url).hostname}/Luca/"


def _baslik(pg, sayfa="luca.do", json_mu=False):
    b = {"X-Requested-With": "XMLHttpRequest", "Referer": _taban(pg) + sayfa,
         "Origin": f"https://{urlparse(pg.url).hostname}"}
    if json_mu:
        b["Content-Type"] = "application/json"
    return b


def _json_post(ctx, pg, yol, veri, sayfa="raporKebir.do", zaman_ms=120_000):
    r = ctx.request.post(_taban(pg) + yol, data=json.dumps(veri, ensure_ascii=False),
                         headers=_baslik(pg, sayfa, json_mu=True), timeout=zaman_ms)
    if r.status != 200:
        raise LucaHatasi(f"{yol}: HTTP {r.status}")
    try:
        return r.json()
    except Exception:
        raise LucaHatasi(f"{yol}: JSON yerine başka yanıt geldi (Luca oturumu düşmüş olabilir).")


def donem_bilgisi(ctx, pg, sirket_id, donem_id, zaman_ms=120_000):
    d = _json_post(ctx, pg, "genel/donem_getir.jq", {"donem_id": str(donem_id), "sirket_id": str(sirket_id)}, "luca.do", zaman_ms)
    if not isinstance(d, dict) or str(d.get("sirket_id")) != str(sirket_id) or str(d.get("donem_id")) != str(donem_id):
        raise LucaHatasi("Luca dönem bilgisi beklenen firma/dönemle eşleşmedi.")
    return d


def oturum_var_mi(ctx):
    """Luca sayfası açık ve kimlik isteyen bir JSON adresi cevap veriyorsa True."""
    pg = luca_sayfasi(ctx)
    if pg is None:
        return False, "Luca uygulama penceresi bulunamadı"
    try:
        if engel_bak(pg) == "parola":               # ekran kilitli: .jq istekleri cevap verse de firma değiştirilemez (21.12.2026)
            return False, "Luca ekranı zaman aşımıyla kilitlenmiş (parola istiyor)"
    except Exception:
        pass
    try:
        s = secili_firma(pg)
    except Exception as e:
        return False, f"Luca penceresi bulundu ({urlparse(pg.url).hostname}{urlparse(pg.url).path}) ama firma kutusu okunamadı: {str(e).splitlines()[0][:150]}"
    try:
        donem_bilgisi(ctx, pg, s["sirket_id"], s["donem_id"])
    except Exception as e:
        return False, f"Luca penceresi ve firma ({s['sirket']}) bulundu ama Luca sorgusu cevap vermedi: {str(e).splitlines()[0][:150]}"
    oturum_yenile(pg)                               # ekran sayacı arka plan istekleriyle sıfırlanmaz: Luca'nın 'Yenile'si
    return True, f"{urlparse(pg.url).hostname} — açık firma: {s['sirket']}"


def _tarih(t):
    return datetime.strptime(t.strip(), "%d/%m/%Y").date()


def donem_sec(secenekler, ay_bas, ay_son):
    """(değer, 'gg/aa/yyyy - gg/aa/yyyy') seçeneklerinden KDV ayıyla ÖRTÜŞEN mali dönem -> (değer, metin, ay başını içeriyor mu)
    ya da None. Mali dönem yıl başından başlamayabilir (yeni firma: Kirman 15.10.2026–31.12.2026). Birden çok örtüşen varsa
    ay başını içeren, yoksa ayla örtüşmesi en büyük olan seçilir."""
    aday = []
    for deger, metin in secenekler:
        try:
            b, e = [_tarih(x) for x in str(metin).split(" - ")]
        except ValueError:
            continue
        if b <= ay_son and e >= ay_bas:
            aday.append((b <= ay_bas <= e, (min(e, ay_son) - max(b, ay_bas)).days, str(deger), str(metin)))
    if not aday:
        return None
    en = max(aday, key=lambda a: (a[0], a[1]))
    return en[2], en[3], en[0]


def firma_sec(pg, sirket_id, yil, ay, gunluk, iptal=lambda: False):
    """Luca'da firmayı ve KDV ayıyla örtüşen mali dönemi seçer; seçili dönem kimliğini döner."""
    ay_bas, ay_son = date(yil, ay, 1), date(yil, ay, calendar.monthrange(yil, ay)[1])
    if engel_bak(pg) == "parola":                   # kilitli ekranda "zaten açık" kısa yolu da güvenilmez
        raise LucaKilitli("Luca ekranı zaman aşımıyla kilitlenmiş (parola istiyor); Luca'ya yeniden giriş gerekiyor.")
    s = secili_firma(pg)
    if s["sirket_id"] == str(sirket_id) and not s.get("bekleyen"):
        acik = donem_sec([(s["donem_id"], s["donem"])], ay_bas, ay_son)
        if acik and acik[2]:                        # açık dönem ayın başını içeriyor (ay ortasında değişen dönemde listeden seçilir)
            gunluk(f"Luca: firma zaten açık ({s['sirket']}, {s['donem']}).")
            return s["donem_id"]
    fr = _cerceve(pg, "frm4")
    if not fr.query_selector(f"select[name=SirketCombo] option[value='{sirket_id}']"):
        raise LucaHatasi(f"Luca firma listesinde {sirket_id} numaralı firma yok.")
    engel_kaldir(pg, gunluk)                        # zaman aşımı uyarısı / kalan perde: kutu ve 'Tamam' tıklanabilsin
    try:
        return _firma_degistir(pg, fr, sirket_id, yil, ay, ay_bas, ay_son, gunluk, iptal)
    except Exception:
        _firma_vazgec(fr)                           # kutu yeni firmada, oturum eskisinde kalmasın
        raise


def _firma_vazgec(fr):
    """Yarıda kalan firma değişikliğini geri alır (kutudaki 'Vazgeç'); en iyi çaba, hata vermez."""
    try:
        vz = fr.locator("button:visible", has_text=re.compile(r"^\s*Vazgeç\s*$"))
        if vz.count() == 1:
            vz.first.evaluate("b => b.click()")
    except Exception:
        pass


def _firma_degistir(pg, fr, sirket_id, yil, ay, ay_bas, ay_son, gunluk, iptal):
    fr.select_option("select[name=SirketCombo]", str(sirket_id))      # change olayı: dönem listesi yenilenir
    donem_id, donem_metni = None, None
    son = time.time() + 15
    while time.time() < son and donem_id is None:
        secenekler = fr.evaluate("() => Array.from(document.querySelector('select[name=DonemCombo]').options).map(o => [o.value, o.text.trim()])")
        bulunan = donem_sec(secenekler, ay_bas, ay_son)
        if bulunan:
            donem_id, donem_metni = bulunan[0], bulunan[1]
        if donem_id is None:
            time.sleep(0.5)
    if donem_id is None:
        raise DonemYok(f"Luca'da {ay:02d}/{yil} ayını içeren mali dönem bulunamadı.")
    fr.select_option("select[name=DonemCombo]", donem_id)
    if iptal():
        raise Iptal("İptal edildi.")
    _firma_tamam_tikla(fr, gunluk)
    son = time.time() + 45
    while time.time() < son:
        time.sleep(0.4)
        try:
            s = secili_firma(pg)
        except Exception:
            continue
        if s["sirket_id"] == str(sirket_id) and s["donem_id"] == str(donem_id) and not s.get("bekleyen"):
            gunluk(f"Luca: firma açıldı ({s['sirket']}, {s['donem']}).")
            return donem_id
    raise LucaHatasi("Luca'da firma değişimi doğrulanamadı (45 sn).")


def _firma_tamam_tikla(fr, gunluk):
    """Firma kutusundaki değişikliği 'Tamam'la onaylar. Başka ekrandan kalan bir uyarı penceresi tıklamayı engellerse
    (21.12.2026: Frame.click zaman aşımı, kutu yeni firmada kalıp firma açılmamıştı) düğme hâlâ görünür ve değişiklik
    beklemedeyse JS ile tıklanır. Tamam yoksa hata verilir (eski 'ilk düğmeye bas' davranışı pencere büyütmeye basabiliyordu)."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    tm = fr.locator("button:visible", has_text=re.compile(r"^\s*Tamam\s*$"))
    try:
        tm.first.wait_for(state="visible", timeout=10_000)
    except PlaywrightTimeout:
        raise LucaHatasi("Luca firma kutusunda 'Tamam' düğmesi çıkmadı; firma değiştirilemedi.")
    if tm.count() != 1:
        raise LucaHatasi(f"Luca firma kutusunda {tm.count()} 'Tamam' düğmesi var; hangisine basılacağı belirsiz, firma değiştirilmedi.")
    try:
        tm.first.click(timeout=10_000)
        return
    except PlaywrightTimeout:
        pass
    engel_kaldir(fr.page, gunluk)                   # kilitliyse LucaKilitli (kilit JS tıklamasıyla atlanmaz)
    try:
        tm.first.click(timeout=5_000)
        return
    except PlaywrightTimeout:
        pass
    if tm.count() == 1 and tm.first.is_visible() and tm.first.is_enabled():
        gunluk("Luca: firma 'Tamam' düğmesi başka bir pencereyle engellendi; JS ile tıklanıyor.")
        tm.first.evaluate("b => b.click()")
        return
    raise LucaHatasi("Luca firma 'Tamam' düğmesine tıklanamadı (engelleyen pencere olabilir); firma değiştirilemedi.")


def _kebir_formu():
    return {"hesap_bas": "", "hesap_bit": "", "tarih_bas": "", "tarih_bit": "", "fis_birlestir": "0",
            "fis_tipi": None, "fis_kodu": None, "sayfa_atla": "0", "bakiye_goster": "1", "aciklama_tur": "1",
            "hesap_goster": "1", "fis_no_goster": "1", "madde_no_goster": "1", "evrak_no_goster": "1",
            "evrak_tarihi_goster": "1", "fis_tarihi_goster": "1", "siralama_tipi": "2", "ay_toplam_goster": "0",
            "kebir_toplam_goster": "1", "genel_toplam_goster": "0", "alanlar": "1", "doviz": ["tl"],
            "sistem_doviz_sembol": "TL", "tarih_yazdir": "H", "sayfa_numarasi_yazdir": "H", "report_type": "LIST",
            "font": "Calibri", "alt_bilgi_yazdir": "H"}


def xlsx_satirlari(bayt):
    """Luca'nın 'Excel Liste' dosyasının ilk sayfasındaki satırlar (dosyadaki boyut bilgisi yanlış olduğundan sıfırlanır)."""
    import xlsx_oku
    return xlsx_oku.satirlar(bayt)                  # tek geçiş: hücre özeti de saklanır (kayıtta dosya yeniden okunmaz)


def kebir_xlsx_kontrol(bayt, satirlar=None):
    """Geçerli xlsx mi ve beklenen başlık yapısında mı? Uyarı listesi döner (boş = sorun yok).
    satirlar: dosya zaten okunduysa (xlsx_satirlari) verilir; büyük kebir ikinci kez okunmaz."""
    uyarilar = []
    try:
        with zipfile.ZipFile(io.BytesIO(bayt)) as z:
            if "xl/workbook.xml" not in z.namelist():
                return ["İndirilen dosya Excel (xlsx) değil."]
        if satirlar is None:
            satirlar = xlsx_satirlari(bayt)
        ilk = satirlar[0] if satirlar else []
        dolu = [v for v in ilk if v not in (None, "")]
        if not dolu or not str(dolu[0]).upper().startswith(KEBIR_BASLIK_ILK):
            uyarilar.append(f"İlk satır beklenen kebir başlığı değil: {str(dolu[:3])[:80]}")
        if len(ilk) != KEBIR_SUTUN_SAYISI:
            uyarilar.append(f"Sütun sayısı {len(ilk)} (beklenen {KEBIR_SUTUN_SAYISI}); kebir özet betiği okuyamayabilir.")
    except Exception as e:
        uyarilar.append(f"Excel dosyası açılamadı: {e}")
    return uyarilar


# ================================================================ yeni rapor sistemi (jasper.jq): ortak akış
def _musteri_id(pg):
    """Menü bağlantılarındaki müşteri (büro) numarası; rapor sayfaları bu parametreyle açılır."""
    fr = _cerceve(pg, "frm2")
    m = re.search(r"c_musteri_id=(\d+)", fr.content())
    if not m:
        raise LucaHatasi("Luca menüsünde müşteri numarası bulunamadı.")
    return m.group(1)


def _acik_firma_dogrula(pg, sirket_id, donem_id):
    s = secili_firma(pg)
    if s.get("bekleyen"):
        raise LucaHatasi("Luca'da onaylanmamış firma değişikliği var (firma kutusu 'Tamam' bekliyor); işlem durduruldu.")
    if s["sirket_id"] != str(sirket_id) or s["donem_id"] != str(donem_id):
        raise LucaHatasi("Luca'da açık firma/dönem değişmiş; işlem durduruldu (tarayıcıda firmayı değiştirmeyin).")
    return s


def rapor_formu(pg, sayfa, degisiklik=None, js_duzenle=None):
    """Rapor ekranını Luca'nın içerik çerçevesinde açar ve varsayılan parametreleri Luca'nın kendi form2json'u ile okur.
    degisiklik: {alan adı: değer} ekranda ayarlanır. js_duzenle: sayfadaki düzenleme işlevinin adı (örn. bordroda
    'Luca.rapor_form_duzenle'). Böylece Luca ekrana yeni alan eklese de istek ekranla aynı kalır."""
    fr = _cerceve(pg, "frm3")
    fr.goto(_taban(pg) + sayfa + ("&" if "?" in sayfa else "?") + "c_musteri_id=" + _musteri_id(pg), timeout=60_000)
    fr = _cerceve(pg, "frm3")
    try:
        fr.wait_for_selector(".yeni-rapor-paremetreleri", state="attached", timeout=20_000)
    except Exception:
        raise LucaHatasi(f"Luca rapor ekranı ({sayfa}) beklenen yapıda açılmadı.")
    form = fr.evaluate(
        """([d, duzenle]) => {
            if (typeof form2json !== 'function') return null;
            for (const k in d) {
                const e = document.querySelector('.yeni-rapor-paremetreleri [name="' + k + '"]');
                if (!e) return {__eksik: k};
                e.value = d[k];
                if (e.value !== String(d[k])) return {__eksik: k + '=' + d[k]};
            }
            let f = form2json('.yeni-rapor-paremetreleri');
            if (duzenle) {
                const fn = duzenle.split('.').reduce((o, a) => o && o[a], window);
                if (typeof fn !== 'function') return {__eksik: duzenle};
                f = fn(f) || f;
            }
            return f;
        }""", [degisiklik or {}, js_duzenle])
    if not isinstance(form, dict):
        raise LucaHatasi(f"Luca rapor ekranında ({sayfa}) parametreler okunamadı.")
    if "__eksik" in form:
        raise LucaHatasi(f"Luca rapor ekranında ({sayfa}) beklenen alan/değer yok: {form['__eksik']}")
    return form


def _listeye_cevir(form, alanlar):
    """Ekranın yaptığı dönüşüm: 'Tümü'/boş -> None, virgüllü metin -> liste; döviz boşsa ['tl']."""
    for k in alanlar:
        v = form.get(k)
        form[k] = None if v in (None, "", "Tümü") else (v.split(",") if isinstance(v, str) else v)
    d = form.get("doviz")
    form["doviz"] = ["tl"] if not d or (isinstance(d, str) and not d.strip()) else (d.split(",") if isinstance(d, str) else d)
    return form


# "Dosya üretilmedi" durumunda rapor yeniden istenir. Canlı ölçüm (20.11.2026, 9 firma): ilk istekten 3-40 sn sonra hazır oluyor;
# programda 45 sn sonra da hazır olmayan görüldü. Toplam bekleme ~3 dakika.
# Denemeler arasındaki bekleme. 21.12.2026 günlük ölçümü (366 kebir): %27'si ilk istekte boş dönüyor, hazır olma anı 6–80 sn
# arasında dağınık; eski aralıklarda (… 15, 20, 20) hazır olan rapor ortalama 8–10 sn boşuna bekleniyordu.
RAPOR_ARA_SN = (2, 4, 6, 8, 8, 10, 10, 10, 12, 12, 15, 15, 20, 30, 30)
RAPOR_DENEME = len(RAPOR_ARA_SN) + 1


RAPOR_TOPLAM_SN = 900          # bir raporun tüm denemeleri dahil üst süresi (11.12.2026: tek rapor 11 deneme x 300 sn = 55 dk sürebiliyordu)


def rapor_al(ctx, pg, sirket_id, donem_id, rapor_tur, sayfa, form, gunluk, iptal=lambda: False, zaman_asimi_sn=300, ad="rapor",
             toplam_sn=RAPOR_TOPLAM_SN):
    """Luca yeni rapor sistemi: isteği gönderir, hazır olmasını bekler, dosyayı indirir. (bayt, dönem bilgisi) döner.
    Luca işi dosya üretmeden bitirirse (RaporHazirlanamadi) rapor yeniden istenir: firmada o rapor uzun süredir alınmamışsa
    ilk istek böyle bitiyor, sonraki başarılı oluyor. Tüm denemeler, bekleme ve indirme toplam_sn ile sınırlıdır (tek bitiş zamanı)."""
    bitis = time.monotonic() + toplam_sn
    for deneme in range(1, RAPOR_DENEME + 1):
        kalan = bitis - time.monotonic()
        if kalan <= 5:
            raise LucaHatasi(f"{ad}: {toplam_sn} sn içinde alınamadı ({deneme - 1} deneme).")
        try:
            return _rapor_iste(ctx, pg, sirket_id, donem_id, rapor_tur, sayfa, form, gunluk, iptal, min(zaman_asimi_sn, kalan), ad,
                               bitis=bitis)
        except RaporHazirlanamadi:
            if deneme == RAPOR_DENEME:
                raise
            gunluk(f"Luca: {ad} henüz hazırlanamadı (firmada bu rapor uzun süredir alınmadıysa ilk istekler boş döner, "
                   f"1 dakikayı bulabilir); yeniden isteniyor ({deneme + 1}/{RAPOR_DENEME})…")
            son = min(time.monotonic() + RAPOR_ARA_SN[deneme - 1], bitis)
            while time.monotonic() < son:
                if iptal():
                    raise Iptal("İptal edildi.")
                time.sleep(0.5)


def _kalan_ms(bitis, ust_ms):
    """İstek zaman aşımı: ust_ms ile raporun tek bitiş zamanına kalan sürenin küçüğü (en az 5 sn)."""
    if bitis is None:
        return ust_ms
    kalan = bitis - time.monotonic()
    if kalan <= 0:
        raise LucaHatasi("rapor için ayrılan toplam süre doldu.")
    return max(5_000, min(ust_ms, int(kalan * 1000)))


def _rapor_iste(ctx, pg, sirket_id, donem_id, rapor_tur, sayfa, form, gunluk, iptal=lambda: False, zaman_asimi_sn=300, ad="rapor",
                bitis=None):
    """Tek rapor isteği (bkz. rapor_al). E-posta ile gönderme seçenekleri HİÇBİR ZAMAN kullanılmaz (email_gonder boş bırakılır).
    bitis: rapor_al'ın tek bitiş zamanı (time.monotonic); tüm HTTP istekleri ona kalan süreyle sınırlanır."""
    _acik_firma_dogrula(pg, sirket_id, donem_id)
    takip_govde = {"donem_id": str(donem_id), "params": {"raporTur": rapor_tur}}
    donem = donem_bilgisi(ctx, pg, sirket_id, donem_id, zaman_ms=_kalan_ms(bitis, 120_000))
    # İstekten ÖNCEKİ rapor kaydı: yeni raporu eskisinden ayırmanın tek yolu (başlangıç zamanı). Okunamazsa devam edilmez;
    # yoksa önceki (başka tarih aralıklı) hazır rapor "yeni" sanılıp indirilebilir.
    onceki = None
    for deneme in range(3):
        try:
            onceki = _json_post(ctx, pg, "genel/rapor_takip.jq", takip_govde, sayfa, zaman_ms=_kalan_ms(bitis, 120_000)) or {}
            break
        except LucaHatasi:
            time.sleep(1)
    if onceki is None:
        raise LucaHatasi(f"{ad}: Luca rapor durumu okunamadı; rapor istenmedi.")
    form = dict(form)
    form.update({"donem_id": str(donem_id), "sirket_id": str(sirket_id), "tur": rapor_tur, "email_hesap": None, "email_gonder": ""})
    form.pop("email_to", None)
    form.pop("mesaj", None)
    donem_metin = dict(donem)
    donem_metin["donem"] = str(donem_metin.get("donem", ""))
    istek = {"donem_id": str(donem_id),
             "donem": json.dumps(donem_metin, ensure_ascii=False, separators=(",", ":")),
             "form": json.dumps(form, ensure_ascii=False, separators=(",", ":"))}
    r = ctx.request.post(_taban(pg) + "jasper.jq?rapor_tur=" + rapor_tur, data=json.dumps(istek, ensure_ascii=False),
                         headers=_baslik(pg, sayfa, json_mu=True), timeout=_kalan_ms(bitis, 120_000))
    if r.status != 200:
        raise LucaHatasi(f"{ad}: rapor isteği HTTP {r.status}")
    try:
        cevap = r.json()
    except Exception:
        raise LucaHatasi(f"{ad}: rapor isteğine JSON yerine başka yanıt geldi (Luca oturumu düşmüş olabilir).")
    if not isinstance(cevap, dict) or not cevap.get("success"):
        raise LucaHatasi(f"{ad}: Luca rapor isteğini kabul etmedi: " + str((cevap or {}).get("error") or cevap)[:200])
    gunluk(f"Luca: {ad} istendi, hazırlanıyor…")
    son = time.time() + zaman_asimi_sn
    son_aciklama = ""
    hata_basi = None                                # hata durumunun ilk görüldüğü an (kesintisiz sürüyorsa)
    yoklama = 0
    while True:
        if iptal():
            try:
                _json_post(ctx, pg, "genel/rapor_sonlandir.jq", takip_govde, sayfa)
            except Exception:
                pass
            raise Iptal("İptal edildi.")
        if time.time() > son:
            raise LucaHatasi(f"{ad} {zaman_asimi_sn} sn içinde hazırlanmadı (son durum: {son_aciklama}).")
        yoklama += 1
        time.sleep(0.7 if yoklama <= 3 else 1.5)    # küçük raporlar 1–2 sn'de hazır: ilk yoklamalar sık, sonrası eski aralıkta
        t = _json_post(ctx, pg, "genel/rapor_takip.jq", takip_govde, sayfa, zaman_ms=_kalan_ms(bitis, 120_000)) or {}
        aciklama = t.get("durumAciklama") or ""
        durum = t.get("durum")
        yeni = t.get("baslangicTarihi") and t.get("baslangicTarihi") != onceki.get("baslangicTarihi")
        if durum == 150 and yeni:
            if aciklama != son_aciklama:
                gunluk("Luca: " + aciklama)
            break
        if yeni and durum not in (100, 150, None):   # yalnız bizim isteğimizin durumu değerlendirilir
            # İş bitmiş (bitiş zamanı var) ve dosya yoksa beklemenin anlamı yok: rapor yeniden istenir (rapor_al).
            # Bitiş zamanı yoksa durum geçici olabilir: 20 saniye kesintisiz sürerse kesin sayılır.
            hata_basi = hata_basi or time.time()
            if t.get("bitisTarihi") or time.time() - hata_basi >= 20:
                raise (RaporHazirlanamadi if durum == 999 else LucaHatasi)(f"{ad}: Luca rapor hatası (durum {durum}): {aciklama}")
            continue
        hata_basi = None
        if aciklama != son_aciklama:
            gunluk("Luca: " + aciklama)
            son_aciklama = aciklama
    r = ctx.request.post(_taban(pg) + "genel/rapor_indir.jq",
                         form={"donem_id": str(donem_id), "filename": f"{rapor_tur}_{donem.get('kisa_ad', '')}", "raporTur": rapor_tur},
                         headers={"Referer": _taban(pg) + sayfa}, timeout=_kalan_ms(bitis, 180_000))
    bayt = r.body()
    if r.status != 200 or not bayt.startswith(b"PK"):
        raise LucaHatasi(f"{ad} indirilemedi (HTTP {r.status}, {len(bayt)} bayt).")
    return bayt, donem


# ================================================================ raporlar
def kebir_indir(ctx, pg, sirket_id, donem_id, gunluk, iptal=lambda: False, zaman_asimi_sn=300):
    """Açık firma ve mali dönemin tüm yıl Defteri Kebir'i (Excel Liste). (bayt, dönem bilgisi) döner."""
    return rapor_al(ctx, pg, sirket_id, donem_id, "defteri_kebir", "raporKebir.do", _kebir_formu(), gunluk, iptal, zaman_asimi_sn,
                    ad="Defteri Kebir")


def mizan_indir(ctx, pg, sirket_id, donem_id, bas, bit, gunluk, iptal=lambda: False, zaman_asimi_sn=300):
    """bas/bit: date. Tarih aralığı mizanı (Excel Liste; borç, alacak, borç/alacak bakiyesi). (bayt, dönem bilgisi) döner."""
    form = rapor_formu(pg, "raporMizanHazirla.do", {"tarih_ilk": f"{bas:%d/%m/%Y}", "tarih_son": f"{bit:%d/%m/%Y}",
                                                     "ay": "", "report_type": "LIST"})
    _listeye_cevir(form, ("fis_tipi", "fis_kodu", "hesap_tipi"))
    return rapor_al(ctx, pg, sirket_id, donem_id, "mizan", "raporMizanHazirla.do", form, gunluk, iptal, zaman_asimi_sn, ad="Mizan")


def hesap_plani_indir(ctx, pg, sirket_id, donem_id, gunluk, iptal=lambda: False, zaman_asimi_sn=300):
    """Firmanın o dönemde kullandığı hesap planı (Raporlar > Genel Raporlar > Hesap Planı Listesi; Excel Liste).
    Bakiye sütunları istenmez: dosya yalnız hesap planı değişince değişsin (her indirmede yeni kopya oluşmasın).
    (bayt, dönem bilgisi) döner."""
    form = rapor_formu(pg, "raporMuhasebeHesapKarti.do", {"report_type": "LIST", "bakiye_goster": "0"})
    _listeye_cevir(form, ("hesap_tipi",))
    return rapor_al(ctx, pg, sirket_id, donem_id, "hesap_plani_listesi", "raporMuhasebeHesapKarti.do", form, gunluk, iptal,
                    zaman_asimi_sn, ad="Hesap Planı")


def bordro_indir(ctx, pg, sirket_id, donem_id, ay, yil, gunluk, iptal=lambda: False, zaman_asimi_sn=300):
    """Aylık Bordro Dökümü (Excel Liste). (bayt, dönem bilgisi) döner. Bordro yoksa Luca hata/boş rapor verebilir."""
    form = rapor_formu(pg, "raporPersonelSonucAction.do", {"ay": str(ay), "yil": str(yil), "report_type": "LIST"},
                       js_duzenle="Luca.rapor_form_duzenle")
    return rapor_al(ctx, pg, sirket_id, donem_id, "bordro", "raporPersonelSonucAction.do", form, gunluk, iptal, zaman_asimi_sn,
                    ad="Bordro Dökümü")


# ================================================================ Akıllı Entegrasyon (yalnız LİSTE okunur)
# DİKKAT: bu ekrandaki kaydet/sil/fiş kes/muhasebeleştir/iptal kaydet adresleri (gib530/fatura_kaydet.jq, fis_kes.jq, ...)
# programdan ASLA çağrılmaz; yalnız gib530/fatura_list.jq (liste) kullanılır.
AE_TURLERI = {"alis": ("ortak_fatura_alis", "1"), "satis": ("ortak_fatura_satis", "2"),
              # GİB e-SMM (serbest meslek makbuzu) ekranları (kullanıcı kararı 12.12.2026); gelirGider = ekranın global `tur` değişkeni
              "esmm_alis": ("gib_esmm_alis", "1"), "esmm_satis": ("gib_esmm_satis", "2")}


def akilli_entegrasyon_listesi(ctx, pg, sirket_id, yon, bas, bit, iptal=lambda: False):
    """yon: 'alis' | 'satis'; bas/bit: date (belge tarihi). Luca'nın Akıllı Entegrasyon deposundaki belgeler:
    [{belge_tarihi, ettn, belge_numarasi, alici_vkn_tckn, alici_unvan_ad_soyad, onay_durumu, fis_no, iptal_itiraz,
      iptal_itiraz_durumu, belge_turu, entegrasyon_tur, mukerrer_sayisi, ...}]. Luca'ya henüz getirilmemiş belgeler burada yoktur."""
    tur, gelir_gider = AE_TURLERI[yon]
    s = secili_firma(pg)
    if s["sirket_id"] != str(sirket_id) or s.get("bekleyen"):
        raise LucaHatasi("Luca'da açık firma değişmiş; işlem durduruldu.")
    tum, ilk_belge, bitti = [], None, False
    for sayfa_no in range(1, 51):
        if iptal():
            raise Iptal("İptal edildi.")
        veri = {"sayfaNo": sayfa_no, "baslangic": f"{bas:%d/%m/%Y}", "bitis": f"{bit:%d/%m/%Y}", "vkn": "", "belgeNo": "", "unvan": "",
                "entegrasyonTur": "", "muhasebelesmis": "-1", "belgeTuru": "", "tur": tur, "gelirGider": gelir_gider, "sinif": 1,
                "sirket_id": str(sirket_id)}
        j = _json_post(ctx, pg, "gib530/fatura_list.jq", veri, "gib530.do?tur=" + tur)
        if not isinstance(j, list):
            raise LucaHatasi("Akıllı Entegrasyon listesi beklenen yapıda değil: " + str(j)[:200])
        if not j:
            bitti = True
            break
        anahtar = (j[0].get("ettn"), j[0].get("belge_numarasi"))
        if anahtar == ilk_belge:                   # sayfalama yoksa aynı sayfa döner: dur
            bitti = True
            break
        if ilk_belge is None:
            ilk_belge = anahtar
        tum.extend(j)
    if not bitti:                                  # kesilmiş liste eksiksiz sayılmasın
        raise LucaHatasi("Akıllı Entegrasyon listesi 50 sayfayı aştı; liste tamamlanamadı.")
    return tum


# ================================================================ Akıllı Entegrasyon: belge XML'i (kullanıcı kararı 23.11.2026)
# E-Mükellef'te GİB fatura sorgusu yapılamayan firmada (müşavir sözleşmesi/yetkisi yok) fatura XML'leri buradan alınır.
# Ekrandaki "göster" simgesinin yaptığı istek kullanılır (javascript/gib530.js goster(obj, 'view')): POST gib530/<entegrasyon türü>.jq,
# islem='view' -> UBL fatura XML'i. SALT OKUNUR; Luca'da kayıt değişmez. Yalnız GİB e-Belge türleri (e-fatura / e-arşiv).
# GİB e-Belge kullanıcı kodu/şifresi ekranın kendi kutularından SAYFA İÇİNDE okunur; Python'a, günlüğe, sonuca ALINMAZ.
AE_BELGE_TURLERI = {("alis", "efatura"): "gib_efatura_alis", ("satis", "efatura"): "gib_efatura_satis",
                    ("alis", "earsiv"): "gib_ebelge_alis", ("satis", "earsiv"): "gib_ebelge_satis"}
# GİB e-SMM ekranları (12.12.2026): ekran, GİB'den Getir, ünvan sorgula, detay ve muhasebeleştirme için; fatura yedeği (XML 'view') için DEĞİL
AE_ESMM_TURLERI = {"alis": "gib_esmm_alis", "satis": "gib_esmm_satis"}
AE_EKRAN_TURLERI = frozenset(AE_BELGE_TURLERI.values()) | frozenset(AE_ESMM_TURLERI.values())
# GİB'den Getir'de "o gün belge yok" mesajları (hata sayılmaz). JS'e verilir (RegExp, 'i'); Python re ile de aynı anlamda çalışır.
AE_BOS_GUN_DESENLERI = (r"aralığında[\s\S]{0,80}?(fatura|belge)\s+bulun(amad|mamakta)",      # e-fatura / e-arşiv (11.12.2026)
                        r"(adına|için)\s+E-?Serbest\s+Meslek\s+Makbuzu\s+bulunmamaktadır")   # e-SMM alış 'adına', satış 'için' (12.12.2026)
_AE_ISLEVLER = ("session", "prepareAjaxData")
_AE_DEGISKENLER = ("menu_tur",)


def ae_belge_ekrani(pg, sirket_id, donem_id, tur, bekle_sn=30):
    """Akıllı Entegrasyon > GİB e-Belge ekranını (tur: AE_BELGE_TURLERI değeri) içerik çerçevesinde açar; çerçeveyi döndürür.
    Ekran türü, firma ve dönem doğrulanır; GİB e-Belge kullanıcı bilgisi ekranda yoksa LucaHatasi."""
    if tur not in AE_EKRAN_TURLERI:
        raise LucaHatasi(f"Desteklenmeyen Akıllı Entegrasyon türü: {tur}")
    fr = _cerceve(pg, "frm3")
    fr.goto(_taban(pg) + "gib530.do?tur=" + tur + "&c_musteri_id=" + _musteri_id(pg), timeout=60_000)
    son, eksik = time.time() + bekle_sn, None
    while time.time() < son:
        fr = _cerceve(pg, "frm3")
        try:
            eksik = fr.evaluate("""(adlar) => adlar.filter(a => { try { return typeof eval(a) === 'undefined'; } catch (e) { return true; } })""",
                                list(_AE_ISLEVLER + _AE_DEGISKENLER))
        except Exception:
            eksik = None                            # sayfa geçiş hâlinde
        if eksik == []:
            break
        time.sleep(0.5)
    else:
        raise LucaHatasi("Luca Akıllı Entegrasyon ekranı beklenen yapıda açılmadı" + (f" (eksik: {', '.join(eksik)})" if eksik else "") + ".")
    ae_belge_ekrani_dogrula(fr, sirket_id, donem_id, tur)
    return fr


def ae_belge_ekrani_dogrula(fr, sirket_id, donem_id, tur):
    """İstekten hemen önce: ekran türü + firma + dönem beklenenle aynı mı, GİB e-Belge kullanıcı bilgisi dolu mu (değerler okunmaz)."""
    d = fr.evaluate("""() => {
        const k = document.querySelector('#gib_kullanici_adi'), s = document.querySelector('#gib_sifre');
        return {tur: String(menu_tur), sirket: String(session('SIRKET_ID')), donem: String(session('DONEM_ID')),
                kullanici: !!(k && k.value), sifre: !!(s && s.value)};
    }""")
    if d["tur"] != tur:
        raise LucaHatasi(f"Luca'da beklenen ekran ({tur}) yerine başka ekran açık ({d['tur']}).")
    if d["sirket"] != str(sirket_id) or d["donem"] != str(donem_id):
        raise LucaHatasi("Luca Akıllı Entegrasyon ekranında açık firma/dönem beklenenle aynı değil; işlem durduruldu.")
    if not d["kullanici"] or not d["sifre"]:
        raise LucaHatasi("Luca'da bu firma için GİB e-Belge kullanıcı adı/şifresi tanımlı değil (Akıllı Entegrasyon > GİB e-Belge ekranı); "
                         "belge görüntülenemez.")


def ae_belge_xml(fr, belge, tur, sirket_id, donem_id):
    """Tek belgenin XML'i (özgün baytlarıyla). belge: akilli_entegrasyon_listesi satırı; tur: ekranın türü (belgenin entegrasyon türü
    aynı olmalı). İstekten hemen önce ekran türü + firma + dönem sayfa içinde yeniden doğrulanır. Döner: (bayt | None, hata metni). Hata metni kısa ve arındırılmıştır (GİB kullanıcı bilgisi içermez); ham yanıt taşınmaz.
    Luca oturumu düşmüşse (JSON/XML yerine giriş sayfası) LucaHatasi."""
    if str(belge.get("entegrasyon_tur") or "") != tur:
        return None, "belgenin kaynağı bu ekranla aynı değil"
    r = fr.evaluate("""async ([belge, tur, sirket, donem]) => {
        const ku = document.querySelector('#gib_kullanici_adi'), si = document.querySelector('#gib_sifre');
        const gizli = [ku && ku.value, si && si.value].filter(x => x && x.length >= 3);
        const temiz = (m) => { let t = String(m == null ? '' : m); for (const g of gizli) t = t.split(g).join('•••'); return t.slice(0, 160); };
        const out = {durum: 0, xml: null, hata: null, oturum: true};
        try {
            if (String(menu_tur) !== tur || String(session('SIRKET_ID')) !== sirket || String(session('DONEM_ID')) !== donem) {
                out.hata = 'Luca ekranı/firma/dönem değişmiş'; out.degisti = true; return out;
            }
            const data = {islem: 'view', gibKullaniciKodu: ku ? ku.value : '', gibSifre: si ? si.value : '',
                          bayiNo: belge.bayi_no || belge.bayiNo, onayDurumu: belge.onay_durumu || belge.onayDurumu, ettn: belge.ettn,
                          belgeTuru: belge.belge_turu || belge.belgeTuru,
                          belgeNumarasi: belge.belge_numarasi || belge.belgeNumarasi || belge.evrak_no,
                          entegrator: belge.entegrator, url: belge.url, _u: 'ea530:view'};
            const kes = new AbortController();
            const sayac = setTimeout(() => kes.abort(), 90000);     // yanıt gelmezse işçi kilitlenmesin
            const res = await fetch('gib530/' + tur + '.jq?t=' + Date.now(), {
                method: 'POST', credentials: 'same-origin', redirect: 'error', signal: kes.signal,
                headers: {'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'},
                body: prepareAjaxData(data, tur)});
            out.durum = res.status;
            const buf = new Uint8Array(await res.arrayBuffer());
            clearTimeout(sayac);
            const bas = new TextDecoder('utf-8').decode(buf.slice(0, 600)).replace(/^\\uFEFF/, '').trimStart();
            if (res.status !== 200) { out.hata = 'HTTP ' + res.status; return out; }
            if (bas.startsWith('{') || bas.startsWith('[')) {       // HTTP 200 ile dönen hata yanıtı (JSON)
                let j = null;
                try { j = JSON.parse(new TextDecoder('utf-8').decode(buf)); } catch (e) {}
                out.hata = temiz((j && (j.error || j.warning || j.message)) || 'beklenmeyen JSON yanıtı');
                return out;
            }
            if (/^<(!doctype\\s+html|html)/i.test(bas)) { out.oturum = false; out.hata = 'HTML yanıtı (oturum düşmüş olabilir)'; return out; }
            if (!bas.startsWith('<')) { out.hata = 'XML olmayan yanıt'; return out; }
            let s = '';
            for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
            out.xml = btoa(s);
        } catch (e) {
            out.hata = temiz(e && e.name === 'AbortError' ? 'Luca 90 sn içinde yanıt vermedi' : 'istek yapılamadı: ' + (e && e.name ? e.name : 'hata'));
        }
        return out;
    }""", [belge, tur, str(sirket_id), str(donem_id)])
    if r.get("degisti"):
        raise LucaHatasi("Luca'da açık ekran/firma/dönem değişmiş; belge indirme durduruldu (tarayıcıda Luca'ya dokunmayın).")
    if not r.get("oturum", True):
        raise LucaHatasi("Luca belge isteğine HTML yanıt verdi (Luca oturumu düşmüş olabilir).")
    if r.get("xml"):
        try:
            return base64.b64decode(r["xml"]), ""
        except Exception:
            return None, "yanıt çözülemedi"
    return None, str(r.get("hata") or "boş yanıt")[:160]


def ae_varsayilan_xslt(fr):
    """Luca'nın varsayılan fatura görünüm şablonu (XML'de gömülü şablon yoksa PDF için). Metin ya da None."""
    try:
        return fr.evaluate("""async () => {
            const kes = new AbortController();
            setTimeout(() => kes.abort(), 30000);
            const res = await fetch('gib530/get_default_xslt.jq', {method: 'POST', credentials: 'same-origin', redirect: 'error',
                                                                   signal: kes.signal, headers: {'X-Requested-With': 'XMLHttpRequest'}});
            if (res.status !== 200) return null;
            const j = await res.json();
            return j && typeof j.data === 'string' && j.data.indexOf('<') >= 0 ? j.data : null;
        }""")
    except Exception:
        return None


# ---------------------------------------------------------------- Akıllı Entegrasyon: "GİB'den Getir" (kullanıcı kararı 23.11.2026)
# Fatura yedeğinde belgeler listelenmeden önce ekranın KENDİ indir() işlevi çağrılır (javascript/gib530.js): GİB e-Belge gün gün
# sorgulanır, bulunan belgeler Luca'nın Akıllı Entegrasyon LİSTESİNE kaydedilir (gib530/fatura_kaydet.jq; kayıtlı belge yeniden
# eklenmez, "sistemde kayıtlıdır" uyarısı döner). MUHASEBE FİŞİ KESİLMEZ. Yalnız dört GİB e-Belge türü (AE_BELGE_TURLERI).
# Tarih aralığı ekrandaki pencere yerine ekranın `indirTarih` değişkeniyle verilir; Luca 31 günden uzun aralığı reddeder.
_AE_GETIR_ISLEVLER = ("indir", "fatura_kaydet", "gib_ebelge_alis")
AYNI_HATA_ESIGI = 5                                 # kaydetme aşamasında art arda aynı hatayı veren belge sayısı (ae_getir)


def ae_getir_baslat(fr, tur, sirket_id, donem_id, bas, bit):
    """Ekranın indir() işlevini bas–bit (date) aralığı için BAŞLATIR ve hemen döner; ilerleme ae_getir_durum ile izlenir.
    Döner: çalıştırma kimliği. Ekran/firma/dönem beklenen değilse ya da ekran işlevleri yoksa LucaHatasi."""
    r = fr.evaluate("""([tur, sirket, donem, bas, bit, adlar, bosDesen]) => {
        const bosGun = bosDesen.map(p => new RegExp(p, 'i'));
        const eksik = adlar.filter(a => { try { return typeof eval(a) !== 'function'; } catch (e) { return true; } });
        if (eksik.length || typeof Luca === 'undefined' || typeof Luca.board !== 'function') return {hata: 'ekran', eksik: eksik};
        if (String(menu_tur) !== tur || String(session('SIRKET_ID')) !== sirket || String(session('DONEM_ID')) !== donem) return {hata: 'degisti'};
        if (window.__kdvGetir && !window.__kdvGetir.bitti) return {hata: 'suruyor'};
        const ku = document.querySelector('#gib_kullanici_adi'), si = document.querySelector('#gib_sifre');
        const gizli = [ku && ku.value, si && si.value].filter(x => x && x.length >= 3);
        const temiz = (m) => { let t = String(m == null ? '' : m).replace(/<[^>]*>/g, ' '); for (const g of gizli) t = t.split(g).join('•••'); return t.trim().slice(0, 240); };
        const gun = (t) => { const x = /(\\d{2})\\/(\\d{2})\\/(\\d{4})/.exec(t || ''); return x ? x[3] + x[2] + x[1] : ''; };
        const basG = gun(bas), bitG = gun(bit);
        const d = {kimlik: String(Date.now()) + Math.random().toString(16).slice(2, 8), bitti: false, adim: 0, bulunan: null,
                   kaydedilen: 0, kayitli: 0, hata: 0, bos_gun: 0, hatalar: [], kesildi: false, son: '',
                   ayni_hata: 0, hata_norm: '', son_hata: ''};
        // art arda AYNI hata (belge no / ETTN / adres / sayı içeren sözcükler atılarak karşılaştırılır); kayıt olunca sıfırlanır
        const hataNorm = (m) => temiz(m).replace(/\\S*[\\d\\/]\\S*/g, '#').replace(/\\s+/g, ' ');
        window.__kdvGetir = d;
        const asilBoard = Luca.board, asilTarih = (typeof indirTarih === 'undefined') ? null : indirTarih;
        const geri = () => { if (Luca.board === sarili) Luca.board = asilBoard; try { indirTarih = asilTarih; } catch (e) {} };
        const sarili = function (m, t) {
            try {
                if (window.__kdvGetir === d && !d.bitti && m !== '<') {
                    const s = String(m == null ? '' : m);
                    d.adim++;
                    d.son = temiz(s).replace(/[0-9A-Za-z]{3}20\\d{11}/g, 'belge');
                    const ok = s.match(/\\[OK\\]\\s*(\\d+)\\s*adet/);
                    if (ok) d.bulunan = parseInt(ok[1], 10);
                    if (s.indexOf('İşlem kesildi') >= 0) d.kesildi = true;
                    if (t === 'success' && !ok) { if (/kaydedildi/i.test(s)) { d.kaydedilen++; d.ayni_hata = 0; } }
                    else if (t === 'warning') { if (/kayıtlı/i.test(s)) { d.kayitli++; d.ayni_hata = 0; } }
                    else if (t === 'error') {
                        // Ekranın gün gün döngüsü bitiş gününden bir SONRAKİ günü de sorguluyor; aralık dışındaki günün hatası sayılmaz
                        const sg = /Sorgulama Tarihi/i.test(s) ? gun(s) : '';
                        // boş gün: "aralığında fatura bulunamadı" / e-arşivde "aralığında … E-Arşiv Fatura bulunmamaktadır" (11.12.2026)
                        // e-SMM: "… adına E-Serbest Meslek Makbuzu bulunmamaktadır" (12.12.2026); desenler AE_BOS_GUN_DESENLERI
                        if (bosGun.some(r => r.test(s)) || (sg && (sg < basG || sg > bitG))) d.bos_gun++;
                        else {
                            d.hata++; if (d.hatalar.length < 5) d.hatalar.push(temiz(s));
                            const hn = hataNorm(s);
                            d.ayni_hata = (hn === d.hata_norm) ? d.ayni_hata + 1 : 1;
                            d.hata_norm = hn; d.son_hata = temiz(s);
                        }
                    }
                }
            } catch (e) {}
            return asilBoard.apply(this, arguments);
        };
        Luca.board = sarili;
        d.geri = geri;
        try {
            indirTarih = {baslangic: bas, bitis: bit};
            indir(tur, null, null, false, function () { if (window.__kdvGetir === d) { d.bitti = true; } geri(); });
        } catch (e) {
            d.bitti = true; d.hata++; d.hatalar.push('getirme başlatılamadı');
            geri();
        }
        return {hata: null, kimlik: d.kimlik};
    }""", [tur, str(sirket_id), str(donem_id), f"{bas:%d/%m/%Y}", f"{bit:%d/%m/%Y}", list(_AE_GETIR_ISLEVLER),
          list(AE_BOS_GUN_DESENLERI)])
    if r.get("hata") == "ekran":
        raise LucaHatasi("Luca Akıllı Entegrasyon ekranında 'GİB'den Getir' işlevleri bulunamadı" +
                         (f" (eksik: {', '.join(r.get('eksik') or [])})" if r.get("eksik") else "") + ".")
    if r.get("hata") == "degisti":
        raise LucaHatasi("Luca'da açık ekran/firma/dönem beklenenle aynı değil; 'GİB'den Getir' başlatılmadı.")
    if r.get("hata") == "suruyor":
        raise LucaHatasi("Luca'da süren bir 'GİB'den Getir' işlemi var; yenisi başlatılmadı.")
    return r["kimlik"]


def ae_getir_durum(fr, kimlik, tur, sirket_id, donem_id):
    """Süren getirmenin durumu: {bitti, adim, bulunan, kaydedilen, kayitli, hata, bos_gun, hatalar, kesildi, son, ayni_hata,
    son_hata} ya da
    {kayip: True} (ekran yenilenmiş / başka çalıştırma) / {degisti: True} (firma, dönem ya da ekran değişmiş)."""
    try:
        return fr.evaluate("""([kimlik, tur, sirket, donem]) => {
            const d = window.__kdvGetir;
            if (!d || d.kimlik !== kimlik) return {kayip: true};
            let degisti = false;
            try { degisti = String(menu_tur) !== tur || String(session('SIRKET_ID')) !== sirket || String(session('DONEM_ID')) !== donem; } catch (e) { degisti = true; }
            return {bitti: d.bitti, adim: d.adim, bulunan: d.bulunan, kaydedilen: d.kaydedilen, kayitli: d.kayitli, hata: d.hata,
                    bos_gun: d.bos_gun, hatalar: d.hatalar.slice(), kesildi: d.kesildi, son: d.son, degisti: degisti,
                    ayni_hata: d.ayni_hata || 0, son_hata: d.son_hata || ''};
        }""", [kimlik, tur, str(sirket_id), str(donem_id)])
    except Exception:
        return {"kayip": True}


def ae_getir_kes(pg, fr):
    """Süren getirme zincirini keser: ekranın sarmalı geri alınır ve içerik çerçevesi yeniden yüklenir (bekleyen istekler bırakılır).
    Sunucuya ulaşmış kayıt istekleri tamamlanmış olabilir; Luca'ya o ana kadar kaydedilen belgeler kalır."""
    try:
        fr.evaluate("() => { const d = window.__kdvGetir; if (d) { d.bitti = true; if (d.geri) d.geri(); } }")
    except Exception:
        pass
    try:
        _cerceve(pg, "frm3").goto("about:blank", timeout=15_000)
    except Exception:
        pass


def ae_getir(pg, fr, tur, sirket_id, donem_id, bas, bit, gunluk, iptal=lambda: False, durgun_sn=300, toplam_sn=2700, ad=""):
    """bas–bit aralığı için 'GİB'den Getir' yapar ve bitmesini bekler. Döner: {tamam, kaydedilen, kayitli, bulunan, hata, hatalar, not}.
    İptal istenirse zincir kesilir ve Iptal yükseltilir. tamam=False ise 'not' nedeni söyler (kısmi kayıt olmuş olabilir).
    Süre/durgunluk nedeniyle kesilen getirmede dönüşte "kesildi_sure": True (çağıran sonucu saklar, yeniden başlatmaz).
    Kaydetme aşamasında (belge sayısı belli olduktan sonra) ilerleme = kaydedilen + zaten kayıtlı sayısıdır (25.12.2026): Luca
    GİB'den indiremediği her belge için hata mesajı basıp zinciri sürdürdüğünden mesaj sayısı ilerleme SAYILMAZ; durgun_sn boyunca
    hiçbir belge kaydedilmez ve art arda en az AYNI_HATA_ESIGI belge aynı hatayı verirse (GİB servisi yanıt vermiyor) zincir kesilir.
    24.12.2026: bir firmanın giden e-arşivinde 129 belgenin hiçbiri kaydedilemeden 45 dk beklendi."""
    kimlik = ae_getir_baslat(fr, tur, sirket_id, donem_id, bas, bit)
    basla = son_degisim = time.time()
    son_adim, son_gunluk = -1, time.time()
    yarar, son_yarar = None, None                   # kaydetme aşaması: kaydedilen + kayıtlı toplamı ve son değiştiği an
    d = {}
    while True:
        time.sleep(2)
        d = ae_getir_durum(fr, kimlik, tur, sirket_id, donem_id)
        simdi = time.time()
        if iptal():
            ae_getir_kes(pg, fr)
            raise Iptal("İptal edildi (Luca'ya o ana kadar getirilen belgeler Luca'da kalır).")
        if d.get("kayip") or d.get("degisti"):
            ae_getir_kes(pg, fr)
            return {"tamam": False, "kaydedilen": 0, "kayitli": 0, "bulunan": None, "hata": 0, "hatalar": [],
                    "not": "Luca ekranı/firma/dönem getirme sırasında değişti; işlem kesildi (kısmi kayıt olmuş olabilir)."}
        if d.get("bitti"):
            break
        if d["adim"] != son_adim:
            son_adim, son_degisim = d["adim"], simdi
        if d.get("bulunan") is not None and d["kaydedilen"] + d["kayitli"] != yarar:
            yarar, son_yarar = d["kaydedilen"] + d["kayitli"], simdi
        if simdi - son_gunluk >= 30:
            son_gunluk = simdi
            gunluk(f"  {ad}GİB'den getiriliyor ({bas:%d.%m}–{bit:%d.%m.%Y}): {d['kaydedilen']} yeni, {d['kayitli']} zaten kayıtlı"
                   + (f", {d['bulunan']} belge bulundu" if d.get("bulunan") is not None else " (GİB sorgulanıyor)")
                   + (f", {d['hata']} hata" if d.get("hata") else "") + "…")
        ayni_hata = d.get("ayni_hata") or 0
        kayit_yok = son_yarar is not None and simdi - son_yarar > durgun_sn and ayni_hata >= AYNI_HATA_ESIGI
        if simdi - son_degisim > durgun_sn or simdi - basla > toplam_sn or kayit_yok:
            ae_getir_kes(pg, fr)
            if simdi - son_degisim > durgun_sn:
                neden = f"{durgun_sn // 60} dk ilerleme olmadı"
            elif kayit_yok:
                neden = f"{durgun_sn // 60} dk'dır hiçbir belge kaydedemedi (art arda {ayni_hata} belge aynı hatayı verdi)"
            else:
                neden = f"{toplam_sn // 60} dk içinde bitmedi"
            son_hata = str(d.get("son_hata") or "").strip()
            return {"tamam": False, "kaydedilen": d.get("kaydedilen", 0), "kayitli": d.get("kayitli", 0), "bulunan": d.get("bulunan"),
                    "hata": d.get("hata", 0), "hatalar": d.get("hatalar") or [], "kesildi_sure": True,
                    "not": f"Luca 'GİB'den Getir' {neden}; işlem kesildi (kısmi kayıt olmuş olabilir)."
                           + (f" {d.get('hata', 0)} belge hata verdi; son hata: {son_hata[:160]}" if son_hata else "")}
    sonuc = {"tamam": True, "kaydedilen": d["kaydedilen"], "kayitli": d["kayitli"], "bulunan": d.get("bulunan"), "hata": d["hata"],
             "hatalar": d.get("hatalar") or [], "not": ""}
    if d.get("bulunan") is None and d.get("bos_gun") and not d["hata"] and not d.get("kesildi"):
        sonuc["bulunan"] = d["bulunan"] = 0         # her gün "belge yok" döndü: sorgu tamam, belge yok (e-arşivde [OK] satırı gelmiyor)
    if d.get("kesildi") or d["hata"] or d.get("bulunan") is None:
        sonuc["tamam"] = False
        sonuc["not"] = ("Luca 'GİB'den Getir' hata verdi" + (" ve işlemi kesti" if d.get("kesildi") else "")
                        + (": " + "; ".join(sonuc["hatalar"][:3]) if sonuc["hatalar"] else
                           (" (GİB sorgusu tamamlanmadı)." if d.get("bulunan") is None else ".")))
    return sonuc


# ================================================================ UTTS akaryakıt giderleri (kullanıcı kararı 19.11.2026)
# Akıllı Entegrasyon > GİB e-Belge > UTTS Akaryakıt Giderleri ekranının KENDİ işlevleri kullanılır (javascript/gib530Akaryakit.js):
#  - "GİB'den getir" (uttsFisGetir): akaryakit_plaka_liste -> her hafta x her kayıtlı plaka akaryakit_getir -> gelen her fiş için
#    akaryakit_kaydet. Fiş yalnız Luca'nın UTTS LİSTESİNE eklenir; MUHASEBE FİŞİ KESİLMEZ. Luca aralığın aynı ay içinde olmasını ister.
#    Çift kaydı önlemek için Luca'da zaten olan ETTN'ler kaydedilmez.
#  - "Ünvan sorgula" (gib530.js unvan_sorgula): cariAdresSorgulamaAction.do?islem=seciliSorgula (GİB) -> gib530/unvan_kaydet.jq;
#    yalnız ünvanı BOŞ UTTS kayıtlarına istasyon ünvanı yazılır (tur='utts').
#  - Excel (excel_utts): gib530/akaryakit_excel.jq -> gib530/excel.jq?uid=
# ASLA çağrılmaz: akaryakit_fis_kes.jq, akaryakit_sil.jq, akaryakit_plaka_tanim.jq, cari_hesap_olustur.jq, muhasebeleştir işlevleri.
UTTS_SAYFA = "gib530.do?tur=utts"
_UTTS_ISLEVLER = ("fetchData", "handleOkcResponse", "plakaUniqueMap", "haftalikAraliklar", "session")
_UTTS_DEGISKENLER = ("muhasebeciVkn", "sinif", "menu_tur")


def utts_ekrani(pg, sirket_id, bekle_sn=30):
    """UTTS ekranını Luca'nın içerik çerçevesinde açar; ekranın işlevleri/değişkenleri yüklenince çerçeveyi döndürür."""
    fr = _cerceve(pg, "frm3")
    fr.goto(_taban(pg) + UTTS_SAYFA + "&c_musteri_id=" + _musteri_id(pg), timeout=60_000)
    son, eksik = time.time() + bekle_sn, None
    while time.time() < son:
        fr = _cerceve(pg, "frm3")
        try:
            eksik = fr.evaluate("""(adlar) => adlar.filter(a => { try { return typeof eval(a) === 'undefined'; } catch (e) { return true; } })""",
                                list(_UTTS_ISLEVLER + _UTTS_DEGISKENLER))
        except Exception:
            eksik = None                            # sayfa geçiş hâlinde
        if eksik == []:
            break
        time.sleep(0.5)
    else:
        raise LucaHatasi("Luca UTTS ekranı beklenen yapıda açılmadı" + (f" (eksik: {', '.join(eksik)})" if eksik else "") + ".")
    durum = fr.evaluate("() => ({tur: menu_tur, sirket: String(session('SIRKET_ID')), sinif: String(sinif)})")
    if durum["tur"] != "utts":
        raise LucaHatasi(f"Luca UTTS yerine başka ekran açıldı ({durum['tur']}).")
    if durum["sirket"] != str(sirket_id):
        raise LucaHatasi("Luca UTTS ekranında açık firma beklenen firma değil; işlem durduruldu.")
    return fr


def utts_plakalar(fr):
    """Luca'da UTTS için kayıtlı plakalar: [{plaka, binekMi}] (ekranın plakaUniqueMap'iyle)."""
    r = fr.evaluate("""async () => {
        const res = await fetchData("gib530/akaryakit_plaka_liste.jq?t=" + Date.now(),
                                    {sirket_id: session("SIRKET_ID"), donem_id: session("DONEM_ID"), params: {firmaSinif: sinif}});
        if (!res || res.error) return {hata: (res && res.error) || "boş yanıt"};
        return {liste: plakaUniqueMap(res.list || []).map(p => ({plaka: p.plaka, binekMi: p.binekMi}))};
    }""")
    if r.get("hata"):
        raise LucaHatasi("UTTS plaka listesi alınamadı: " + str(r["hata"])[:200])
    return r["liste"]


def utts_haftalar(fr, bas, bit):
    """Luca'nın kendi haftalık bölmesi (aralık aynı ay içinde olmalı): [{start, end}] (YYYY-AA-GG)."""
    h = fr.evaluate("([a, b]) => haftalikAraliklar(a, b)", [f"{bas:%Y-%m-%d}", f"{bit:%Y-%m-%d}"])
    if not h:
        raise LucaHatasi(f"UTTS tarih aralığı Luca'ca kabul edilmedi ({bas:%d.%m.%Y} - {bit:%d.%m.%Y}; aynı ay içinde olmalı).")
    return h


def utts_getir(fr, plaka, binek_mi, bas_iso, bit_iso, mevcut_ettn):
    """Bir plaka + bir hafta için GİB'den UTTS fişlerini getirir ve Luca'nın kendi işleviyle (handleOkcResponse) Luca'ya kaydeder.
    Luca'da zaten olan ETTN'ler kaydedilmez. Döner: {hata, basari, gelen, atlanan, kaydedilen, kayit_hatalari, ettnler}"""
    return fr.evaluate("""async ([plaka, binekMi, bas, bit, mevcut]) => {
        let mv, mt;
        try { mv = mukellefVkn; } catch (e) {}
        try { mt = mukellefTckn; } catch (e) {}
        const out = {hata: null, basari: null, gelen: 0, atlanan: 0, kaydedilen: 0, kayit_hatalari: [], ettnler: []};
        const res = await fetchData("gib530/akaryakit_getir.jq?t=" + Date.now(),
            {plaka: plaka, donemBaslangicTarihi: bas, donemBitisTarihi: bit, muhasebeciVkn: muhasebeciVkn, mukellefVknTckn: mv ? mv : mt});
        if (!res) { out.hata = "boş yanıt"; return out; }
        out.hata = res.error || null;
        out.basari = res.success || null;
        if (!res.success || !res.data || !res.data.fileList) return out;
        const NS = "http://earsiv.efatura.gov.tr", gorulen = new Set(mevcut), yeni = [];
        for (const x of res.data.fileList) {
            out.gelen++;
            let ettn = "";
            try {
                const d = new DOMParser().parseFromString(x, "application/xml");
                const f = d.getElementsByTagNameNS(NS, "pompaYazarKasaFis")[0];
                ettn = ((f && f.getElementsByTagNameNS(NS, "ETTN")[0]) || {}).textContent || "";
                ettn = ettn.trim();
            } catch (e) {}
            if (ettn && gorulen.has(ettn)) { out.atlanan++; continue; }
            if (ettn) gorulen.add(ettn);            // aynı yanıtta iki kez gelmesin; "mevcut"a yalnız kaydedilince eklenir
            yeni.push(x);
        }
        if (!yeni.length) return out;
        const asil = fetchData;
        fetchData = async (u, v) => {
            const r = await asil(u, v);
            if (String(u).indexOf("akaryakit_kaydet") >= 0) {
                const e = v && v.params ? v.params.ettn : "";
                if (!r || typeof r !== "object") out.kayit_hatalari.push((e || "?") + ": boş yanıt");
                else if (r.error) out.kayit_hatalari.push((e || "?") + ": " + r.error);
                else if (r.warning) out.kayit_hatalari.push((e || "?") + ": " + r.warning);
                else { out.kaydedilen++; if (e) out.ettnler.push(e); }   // ekran da hata yoksa kaydedilmiş sayar
            }
            return r;
        };
        try {
            await handleOkcResponse(Object.assign({}, res, {data: Object.assign({}, res.data, {fileList: yeni})}), binekMi);
        } catch (e) {
            out.kayit_hatalari.push("fiş işlenemedi: " + e);
        } finally {
            fetchData = asil;
        }
        return out;
    }""", [plaka, binek_mi, bas_iso, bit_iso, sorted(mevcut_ettn)])


def utts_liste(fr, bas, bit):
    """Luca'nın UTTS listesi (belge tarihi aralığı): [{ettn, uttsFisNo, mukellefVknTckn, mukellefUnvan, plaka, aracTipi, satisTipi,
    odemeTipi, belgeTarihi, odemeTutar, yakitAdi, miktar, birimTutar, matrah, vergiTutari, vergiOrani, toplamTutar, fisNo, fisId, ...}]"""
    r = fr.evaluate("""async ([bas, bit]) => {
        const tum = []; let ilk = null;
        for (let no = 1; no <= 50; no++) {
            const res = await fetchData("gib530/akaryakit_liste.jq?t=" + Date.now(),
                {params: {sayfaNo: no, sinif: sinif, baslangic: bas, bitis: bit}, donem_id: session("DONEM_ID")});
            if (!res || !res.success) return {hata: (res && res.error) || "Hata oluştu."};
            const l = res.list || [];
            if (!l.length) return {liste: tum};
            const a = (l[0].ettn || "") + "#" + (l[0].uttsFisNo || "");
            if (a === ilk) return {liste: tum};          // sayfalama yoksa aynı sayfa döner
            if (ilk === null) ilk = a;
            tum.push(...l);
        }
        return {hata: "UTTS listesi 50 sayfayı aştı; liste tamamlanamadı."};
    }""", [f"{bas:%d/%m/%Y}", f"{bit:%d/%m/%Y}"])
    if r.get("hata"):
        raise LucaHatasi("UTTS listesi alınamadı: " + str(r["hata"])[:200])
    return r["liste"]


def utts_unvan_sorgula(fr, sirket_id, kayitlar):
    """Ekranın 'Ünvan sorgula' işlemi, yalnız ünvanı BOŞ kayıtlar için: GİB'den ünvan (cariAdresSorgulamaAction) + unvan_kaydet.
    Döner: {yazilan, bulunamayan: [vkn], hatalar: [metin]}"""
    istek = [{"belgeNumarasi": str(k.get("uttsFisNo") or ""), "ettn": str(k.get("ettn") or ""), "aliciVknTckn": str(k.get("mukellefVknTckn") or "").strip(),
              "belgeTarihi": str(k.get("belgeTarihi") or "")} for k in kayitlar if not str(k.get("mukellefUnvan") or "").strip()]
    istek = [x for x in istek if x["aliciVknTckn"]]
    return _unvan_sorgula(fr, sirket_id, istek, "utts")


def _unvan_sorgula(fr, sirket_id, istek, tur, kontrol=None):
    """Ekranın 'Ünvan sorgula' akışı (gib530.js unvan_sorgula): VKN başına bir GİB sorgusu (cariAdresSorgulamaAction) ve bulunan
    ünvan gib530/unvan_kaydet.jq ile kayda yazılır. istek: [{belgeNumarasi, ettn, aliciVknTckn, belgeTarihi}]. kontrol: (menu_tur,
    sirket, donem) verilirse her yazımdan önce ekranın hâlâ o ekran/firma/dönem olduğu doğrulanır. Döner: {yazilan, bulunamayan, hatalar}"""
    if not istek:
        return {"yazilan": 0, "bulunamayan": [], "hatalar": []}
    r = fr.evaluate("""async ([liste, sid, tur, kontrol]) => {
        const out = {yazilan: 0, bulunamayan: [], hatalar: [], degisti: false}, unvanlar = {};
        const bekle = ms => new Promise(r => setTimeout(r, ms));
        const ayni = () => { if (!kontrol) return true;
            try { return String(menu_tur) === kontrol[0] && String(session('SIRKET_ID')) === kontrol[1] && String(session('DONEM_ID')) === kontrol[2]; }
            catch (e) { return false; } };
        const sorgula = vkn => new Promise((tamam, hata) => $j.ajax({
            url: "cariAdresSorgulamaAction.do?islem=seciliSorgula&tcNo=" + vkn + "&sirketId=" + sid + "&r=" + Math.random(),
            success: tamam, error: (x, s, e) => hata(e || s)}));
        for (const k of liste) {
            if (!ayni()) { out.degisti = true; return out; }
            let unvan = unvanlar[k.aliciVknTckn];
            if (unvan === undefined) {
                try {
                    const ret = await sorgula(k.aliciVknTckn);
                    const res = eval("(" + String(ret).replace(/\\r?\\n/g, " ").replace(/\\s+/g, " ") + ")");   // ekranın yaptığı gibi
                    if (res.hata && res.hata !== "null") { out.hatalar.push(k.aliciVknTckn + ": " + res.hata); unvan = ""; }
                    else unvan = (res.unvan || "").trim();
                } catch (e) { out.hatalar.push(k.aliciVknTckn + ": " + e); unvan = ""; }
                if (/^\\?+$/.test(unvan)) unvan = "";
                unvanlar[k.aliciVknTckn] = unvan;
                if (!unvan && out.bulunamayan.indexOf(k.aliciVknTckn) < 0) out.bulunamayan.push(k.aliciVknTckn);
            }
            if (!unvan) continue;
            if (!ayni()) { out.degisti = true; return out; }
            const r = await fetchData("gib530/unvan_kaydet.jq", Object.assign({}, k, {sirket_id: sid, tur: tur, aliciUnvanAdSoyad: unvan}));
            if (r && r.success) out.yazilan++;
            else out.hatalar.push(k.belgeNumarasi + ": " + ((r && (r.error || r.warning)) || "belirsiz yanıt"));
            await bekle(300);
        }
        return out;
    }""", [istek, str(sirket_id), tur, list(kontrol) if kontrol else None])
    if r.pop("degisti", False):
        raise LucaHatasi("Luca'da açık ekran/firma/dönem ünvan sorgulama sırasında değişti; işlem durduruldu.")
    return r


def _unvansiz(b):
    u = str(b.get("alici_unvan_ad_soyad") or "").strip()
    return not u or bool(re.fullmatch(r"\?+", u))


def ae_unvan_sorgula(fr, tur, sirket_id, donem_id, liste, vkn_izinli=None):
    """e-SMM (ve QR) ekranlarındaki 'Unvan Sorgula' karşılığı: yalnız ünvanı '?????' ya da boş, VKN'si dolu satırlar için GİB'den ünvan
    sorgulanır ve Luca kaydına yazılır (unvan_kaydet.jq; kullanıcı kararı 12.12.2026). vkn_izinli: verilirse yalnız bu kümedeki
    (ör. makbuz detayında karşı taraf olarak doğrulanmış) belge no'lar işlenir. Döner: {yazilan, bulunamayan, hatalar}"""
    if tur not in AE_ESMM_TURLERI.values():
        raise LucaHatasi(f"Ünvan sorgulama bu ekran için açılmadı: {tur}")
    istek = []
    for b in liste:
        vkn = str(b.get("alici_vkn_tckn") or "").strip()
        no = str(b.get("belge_numarasi") or "")
        if not vkn or not _unvansiz(b) or str(b.get("entegrasyon_tur") or tur) != tur:
            continue
        if vkn_izinli is not None and no not in vkn_izinli:
            continue
        istek.append({"belgeNumarasi": no, "ettn": str(b.get("ettn") or ""), "aliciVknTckn": vkn, "belgeTarihi": str(b.get("belge_tarihi") or "")})
    return _unvan_sorgula(fr, sirket_id, istek, tur, kontrol=(tur, str(sirket_id), str(donem_id)))


def ae_esmm_detay(fr, belge, tur, sirket_id, donem_id):
    """Tek e-SMM makbuzunun ayrıntısı (ekranın muhasebeleştirmede yaptığı 'detail' isteği; SALT OKUNUR, Luca'da kayıt değişmez).
    GİB e-Belge kullanıcı bilgisi sayfa içinde okunur, Python'a alınmaz. Döner: (detay | None, hata metni).
    detay: {belgeNumarasi, belgeTarihi, toplam, stopaj, kdv{oran_: tutar}, vergi{kod: tutar}, matrah, musteri{vkn,unvan},
    tedarikci{vkn,unvan}, satirlar[{aciklama, tutar, kdvOran, kdvTutar, tevkifatTutar, tevkifatOran}], paraBirimi, kur}"""
    if tur not in AE_ESMM_TURLERI.values():
        return None, "e-SMM ekranı değil"
    if str(belge.get("entegrasyon_tur") or "") != tur:
        return None, "belgenin kaynağı bu ekranla aynı değil"
    r = fr.evaluate("""async ([belge, tur, sirket, donem]) => {
        const ku = document.querySelector('#gib_kullanici_adi'), si = document.querySelector('#gib_sifre');
        const gizli = [ku && ku.value, si && si.value].filter(x => x && x.length >= 3);
        const temiz = (m) => { let t = String(m == null ? '' : m).replace(/<[^>]*>/g, ' '); for (const g of gizli) t = t.split(g).join('•••'); return t.trim().slice(0, 160); };
        const out = {detay: null, hata: null, oturum: true};
        try {
            if (String(menu_tur) !== tur || String(session('SIRKET_ID')) !== sirket || String(session('DONEM_ID')) !== donem) {
                out.hata = 'Luca ekranı/firma/dönem değişmiş'; out.degisti = true; return out;
            }
            const no = belge.belge_numarasi || '';
            const data = {islem: 'detail', tevkifatAyristir: null, gibKullaniciKodu: ku ? ku.value : '', gibSifre: si ? si.value : '',
                          ettn: [belge.ettn, belge.onay_durumu, belge.belge_turu, belge.bayi_no, belge.entegrator, no].map(x => x == null ? '' : x).join(':'),
                          url: belge.url || ' ', belgeNumarasi: no};
            const kes = new AbortController();
            const sayac = setTimeout(() => kes.abort(), 90000);
            const res = await fetch('gib530/' + tur + '.jq?t=' + Date.now(), {
                method: 'POST', credentials: 'same-origin', redirect: 'error', signal: kes.signal,
                headers: {'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'}, body: prepareAjaxData(data, tur)});
            const metin = await res.text();
            clearTimeout(sayac);
            if (res.status !== 200) { out.hata = 'HTTP ' + res.status; return out; }
            const bas = metin.replace(/^\\uFEFF/, '').trimStart();
            if (/^<(!doctype\\s+html|html)/i.test(bas)) { out.oturum = false; out.hata = 'HTML yanıtı (oturum düşmüş olabilir)'; return out; }
            let j = null;
            try { j = JSON.parse(bas); } catch (e) { out.hata = 'JSON olmayan yanıt'; return out; }
            const d = j && j.data && j.data[0];
            if (!d) { out.hata = temiz((j && (j.error || j.warning || j.message)) || 'detay boş'); return out; }
            const kisi = x => x ? {vkn: String(x.vkn || x.vknTckn || '').trim(), unvan: String(x.unvan || '').trim()} : {vkn: '', unvan: ''};
            out.detay = {belgeNumarasi: d.belgeNumarasi, belgeTarihi: d.belgeTarihi, toplam: d.toplam, stopaj: d.stopaj, kdv: d.kdv || {},
                         vergi: d.vergi || {}, matrah: d.matrah || {}, tevkifat: d.tevkifat || {}, paraBirimi: d.paraBirimi, kur: d.kur,
                         musteri: kisi(d.musteri), tedarikci: kisi(d.tedarikci),
                         satirlar: (d.satirlar || []).map(x => ({aciklama: String(x.aciklama || '').slice(0, 200), tutar: x.tutar, kdvOran: x.kdvOran,
                                                                 kdvTutar: x.kdvTutar, tevkifatTutar: x.tevkifatTutar, tevkifatOran: x.tevkifatOran}))};
        } catch (e) {
            out.hata = temiz(e && e.name === 'AbortError' ? 'Luca 90 sn içinde yanıt vermedi' : 'istek yapılamadı: ' + (e && e.name ? e.name : 'hata'));
        }
        return out;
    }""", [belge, tur, str(sirket_id), str(donem_id)])
    if r.get("degisti"):
        raise LucaHatasi("Luca'da açık ekran/firma/dönem değişmiş; e-SMM detay sorgusu durduruldu.")
    if not r.get("oturum", True):
        raise LucaHatasi("Luca e-SMM detay isteğine HTML yanıt verdi (Luca oturumu düşmüş olabilir).")
    return r.get("detay"), str(r.get("hata") or "")[:160]


def utts_excel(ctx, pg, kayitlar):
    """Ekranın Excel çıktısı (excel_utts ile aynı alanlar). Döner: dosya baytları."""
    alanlar = ("ettn", "uttsFisNo", "mukellefVknTckn", "muhasebeciVkn", "plaka", "satisTipi", "odemeTipi", "belgeTarihi", "odemeTutar",
               "birimTutar", "miktar", "yakitAdi", "matrah", "vergiTutari", "vergiOrani", "toplamTutar")
    veri = []
    for k in kayitlar:
        x = {a: k.get(a) for a in alanlar}
        x["aracTipi"] = "Binek" if str(k.get("aracTipi")) == "1" else "Diğer"
        x["mukellefUnvan"] = k.get("mukellefUnvan") or ""
        veri.append(x)
    r = _json_post(ctx, pg, "gib530/akaryakit_excel.jq", {"data": veri}, UTTS_SAYFA)
    if not isinstance(r, dict) or not r.get("uid"):
        raise LucaHatasi("UTTS Excel hazırlanamadı: " + str((r or {}).get("warning") or (r or {}).get("error") or r)[:200])
    d = ctx.request.get(_taban(pg) + "gib530/excel.jq?uid=" + str(r["uid"]), headers=_baslik(pg, UTTS_SAYFA), timeout=120_000)
    if d.status != 200 or not d.body():
        raise LucaHatasi(f"UTTS Excel indirilemedi (HTTP {d.status}).")
    return d.body()

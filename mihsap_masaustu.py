"""Mihsap Desktop (Electron masaüstü uygulaması) üzerinden entegratör listesi (mihsap_ent) — SALT OKUNUR.

Neden (10.12.2026): Paraşüt, Türmob, Nettefatura, E-Mikro, Pavo gibi entegratörlerin fatura listesini Mihsap artık yalnız masaüstü
uygulamasından çekiyor (uygulama portala bu bilgisayardan bağlanır); app.mihsap.com'daki entegratör ekranı bu yüzden kullanılamıyor.

Yöntem: uygulama hata ayıklama portuyla (yalnız 127.0.0.1) açılır, Playwright connect_over_cdp ile uygulamanın KENDİ penceresi sürülür:
  "Mükellef listesini yenile" (tam liste) -> #/entegrator/<mükellef>/<unvan> (kullanıcı listesi) -> entegratör satırına çift tık
  (uygulama kayıtlı bilgiyle portala bağlanır) -> Alış E-Fatura / Satış E-Fatura / E-Arşiv sekmesi -> tarih -> Sorgula.
Sonuç, uygulamanın kendi yazdığı sessionStorage önbelleğinden (TableDataAlis[:<id>] …) yalnız gerekli alanlarla okunur. Program
token okumaz, kendi API çağrısı yapmaz; entegratör kullanıcı/şifresini taşıyan yanıtlardan yalnız id/program/ad alınır.

Kurallar:
- Basılan yerler yalnız: "Mükellef listesini yenile", entegratör satırı (çift tık), sekme adları, tarih kutuları, "Sorgula",
  Mihsap'ın duyuru penceresinin × düğmesi ve yalnız "Tamam" düğmeli bilgi/hata kutuları. Yükle / Talimatı Kaldır / Sil / Düzenle'ye basılmaz.
- Mihsap API'sinde /api/entegrator/ altında yalnız bilinen okuma uçları geçer; gerisi (pasifEt, saveUser, yükleme…) kesilir.
- MFA / firma seçimi gibi elle işlem isteyen pencere çıkarsa dokunulmaz, pencere kullanıcıya bırakılır.
- Uygulama zorla kapatılmaz; portsuz açıksa yalnız kullanıcı onayıyla (ayar ya da Ayarlar menüsü) nazikçe kapatılıp portla açılır.
- Okunan parçalar (entegratör × sekme × aralık) 30 dk saklanır: tekrar denemede yalnız eksik parçalar sorgulanır, bulunan iptal kaybolmaz.
"""
import json
import os
import re
import subprocess
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import emukellef
import luca
import mihsap
import sistem

EXE = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / "mihsap-desktop" / "Mihsap Desktop.exe"
SUREC_ADI = "Mihsap Desktop.exe"
KULLANICI_VERISI = Path(os.environ.get("APPDATA", str(Path.home()))) / "Mihsap Desktop"
PORT = 9333
ANA_SAYFA = "app://mihsap/index.html"
API_HOST = re.compile(r"^https://([a-z0-9-]+\.)*mihsap\.com(:443)?/")
# login/<id>: Mihsap sunucusunun entegratöre (Nilvera, e-Logo…) bağlanması — kayıt değiştirmez, HTTP tipli listeler için gerekli
ENT_IZINLI_GET = re.compile(r"^/api/entegrator/(userList/\d+|login/\d+/[^/]+|entegratorListesi|alisFaturaListesi|satisFaturaListesiEfatura|"
                            r"satisFaturaListesiEarsiv|dahaOnceAktarilmisList/[\w/-]+)$")
IZINLI_POST = {"/api/uploadFilesList", "/api/mali-musavir/all-faturas", "/api/ui/listeBilgisi"}
# (sekme adı, sessionStorage anahtarı, HTTP yolundaki uç, yön)
SEKMELER = [("Alış E-Fatura", "TableDataAlis", "alisFaturaListesi", "alis"),
            ("Satış E-Fatura", "TableDataSatis", "satisFaturaListesiEfatura", "satis"),
            ("E-Arşiv", "TableDataEarsiv", "satisFaturaListesiEarsiv", "satis")]
ALANLAR = ["belgeNumarasi", "ettn", "belgeTarihi", "durum", "toplamTutar", "paraBirimi", "aktarilmisMi", "aliciVknTckn",
           "aliciUnvanAdSoyad", "saticiVknTckn", "saticiUnvanAdSoyad"]
OKU_JS = """([k, al]) => { const s = sessionStorage.getItem(k); if (s === null) return {yok: true};
  let v; try { v = JSON.parse(s); } catch (e) { return {hata: 'JSON değil'}; }
  if (!Array.isArray(v)) return {hata: 'liste değil (' + typeof v + ')'};
  return {satirlar: v.map(r => Object.fromEntries(al.map(a => [a, r ? r[a] ?? null : null])))}; }"""
TEKRAR_UYARISI = re.compile(r"zaten sorgu|tekrar sorgu|bekley", re.I)
BILGI_KUTUSU = ".ant-modal-confirm:visible"
ONBELLEK_SURE = 30 * 60
_ONBELLEK = {}                                  # (vkn, ay, yil) -> {"zaman": t, "parca": {(uid, sekme, bas, bit): [satırlar]}}
KILIT = sistem.veri_klasoru() / "mihsap_masaustu.kilit"


class MasaustuHatasi(mihsap.MihsapHatasi):
    """Sorgu hatası (sonuç 'hata' olur, otomatik tekrar denenebilir)."""


# Entegratör portalının giriş bilgisi/yetki hataları: beklemekle düzelmez; her deneme portala yanlış şifreyle yeniden giriş demektir
# (21.12.2026: günlükte süresi dolmuş TÜRMOB şifresi ve hatalı şifre üçer kez denenmişti).
KALICI = re.compile(r"şifre\w*\s+süresi\s+dolmuş|kullanıcı adı/şifre|giriş başarısız|gerekli yetkiniz yok", re.I)
PORTAL_DUSTU = re.compile(r"portal oturumu (düşmüş|başka mükellefe ait)", re.I)


class MasaustuEngel(Exception):
    """Mihsap Desktop kullanılamıyor (kapalı / portsuz / giriş yok / elle işlem gerekli): bu çalıştırmada yeniden denenmez."""


# ================================================================ süreç ve port
def _json_al(yol, port, sure=2):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{yol}", timeout=sure) as r:
        return json.loads(r.read().decode("utf-8"))


def surec_var_mi():
    try:
        c = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {SUREC_ADI}", "/NH", "/FO", "CSV"], capture_output=True, text=True,
                           timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return SUREC_ADI.lower() in (c.stdout or "").lower()
    except (OSError, subprocess.SubprocessError):
        return False


def _port_dogrula(port):
    """Port bu bilgisayarda Mihsap Desktop'a ait ve ana pencere görünüyorsa True."""
    try:
        if "MihsapDesktop/" not in str(_json_al("/json/version", port).get("User-Agent", "")):
            return False
        return any(t.get("type") == "page" and str(t.get("url", "")).startswith(ANA_SAYFA) for t in _json_al("/json/list", port))
    except (OSError, ValueError):
        return False


def _dosyadaki_port():
    try:
        return int((KULLANICI_VERISI / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()[0].strip())
    except (OSError, ValueError, IndexError):
        return None


def durum():
    """{'durum': 'kurulu_degil'|'kapali'|'portsuz'|'portlu', 'port': int|None}"""
    if not EXE.exists():
        return {"durum": "kurulu_degil", "port": None}
    if not surec_var_mi():
        return {"durum": "kapali", "port": None}
    for port in dict.fromkeys(p for p in (_dosyadaki_port(), PORT) if p):
        if _port_dogrula(port):
            return {"durum": "portlu", "port": port}
    return {"durum": "portsuz", "port": None}


class _Kilit:
    """Program ile komut aracı aynı anda uygulamayı başlatmasın (süreçler arası basit kilit)."""

    def __enter__(self):
        KILIT.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(60):
            try:
                os.close(os.open(KILIT, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except FileExistsError:
                try:
                    if time.time() - KILIT.stat().st_mtime > 180:       # bayat kilit
                        KILIT.unlink()
                        continue
                except OSError:
                    pass
                time.sleep(1)
        raise MasaustuEngel("Mihsap Desktop başka bir işlem tarafından başlatılıyor")

    def __exit__(self, *a):
        try:
            KILIT.unlink()
        except OSError:
            pass
        return False


def _nazik_kapat(gunluk):
    """Pencereyi kapat komutuyla kapatır (zorla sonlandırma YOK). Kapanmazsa MasaustuEngel."""
    gunluk("Mihsap Desktop kapatılıyor (portla yeniden açılacak)…")
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-Process -Name 'Mihsap Desktop' -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | "
                    "ForEach-Object { [void]$_.CloseMainWindow() }"],
                   capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(25):
        time.sleep(1)
        if not surec_var_mi():
            return
    raise MasaustuEngel("Mihsap Desktop kapanmadı (açık bir iş ya da soru penceresi olabilir); uygulamayı elle kapatın, program portla açar")


def hazirla(gunluk, yeniden=False):
    """Mihsap Desktop'u portlu hale getirir. Döner: None (hazır) ya da engel nedeni (metin).
    Kapalıysa portla açar; portsuz açıksa yalnız yeniden=True ise nazikçe kapatıp portla açar."""
    if not sistem.WINDOWS:
        return sistem.yalniz_windows("Mihsap Desktop")
    d = durum()
    if d["durum"] == "portlu":
        return None
    if d["durum"] == "kurulu_degil":
        return "Mihsap Desktop bu bilgisayarda kurulu değil"
    try:
        with _Kilit():
            d = durum()
            if d["durum"] == "portlu":
                return None
            if d["durum"] == "portsuz":
                if not yeniden:
                    return ("Mihsap Desktop bağlantı portu olmadan açık (Ayarlar → 'Mihsap Desktop'u portla yeniden başlat' ya da "
                            "uygulamayı kapatın, program portla açar)")
                _nazik_kapat(gunluk)
            gunluk("Mihsap Desktop bağlantı portuyla açılıyor…")
            subprocess.Popen([str(EXE), f"--remote-debugging-port={PORT}", "--remote-debugging-address=127.0.0.1"],
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                             close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(60):
                time.sleep(1)
                if _port_dogrula(PORT):
                    gunluk("Mihsap Desktop açıldı (port yalnız bu bilgisayardan erişilebilir, uygulama kapanınca kapanır).")
                    return None
            return "Mihsap Desktop açıldı ama bağlantı portu görünmedi (60 sn)"
    except MasaustuEngel as e:
        return str(e)


# ================================================================ sayfa, koruma
def _ana_sayfa(browser):
    sayfalar = [pg for c in browser.contexts for pg in c.pages if not pg.is_closed() and pg.url.startswith(ANA_SAYFA)]
    if len(sayfalar) != 1:
        raise MasaustuHatasi(f"Mihsap Desktop ana penceresi bulunamadı ({len(sayfalar)} pencere)")
    return sayfalar[0]


def _kisalt(yol):
    """Günlük için uç adı: sayısal kimlikten sonrası atılır (kimlik/tarih/gövde yazılmaz)."""
    return re.sub(r"/\d+.*$", "/…", yol)


class _Koruma:
    """Yalnız ana sayfada (pg.route): /api/entegrator/ altında izinli GET'ler dışı kesilir; diğer yazma istekleri günlüğe yazılır."""

    def __init__(self, pg, gunluk):
        self.pg, self.gunluk, self.kesilen, self.gecen = pg, gunluk, [], []

    def _yakala(self, route, request):
        yol = urlparse(request.url).path
        m = request.method
        if yol.startswith("/api/entegrator/"):
            if m in ("GET", "HEAD", "OPTIONS") and ENT_IZINLI_GET.match(yol):
                return route.continue_()
            kisa = _kisalt(yol)
            self.kesilen.append(f"{m} {kisa}")
            self.gunluk(f"Mihsap Desktop: salt okunur koruma bir isteği kesti ({m} {kisa}).")
            return route.abort()
        if m not in ("GET", "HEAD", "OPTIONS") and yol not in IZINLI_POST:
            self.gecen.append(f"{m} {_kisalt(yol)}")
        return route.continue_()

    def __enter__(self):
        self.pg.route(API_HOST, self._yakala)
        return self

    def __exit__(self, *a):
        try:
            self.pg.unroute(API_HOST, self._yakala)
        except Exception:
            pass
        return False


def _yol(r):
    return urlparse(r.url).path


def _bilgi_kutusu(pg):
    """Görünür bilgi/hata kutusunun metni ('' yoksa). Yan etkisiz."""
    try:
        k = pg.locator(BILGI_KUTUSU).first
        return " ".join(k.inner_text(timeout=2000).replace("Tamam", "").split())[:200] if k.count() else ""
    except Exception:
        return ""


def _bilgi_kapat(pg):
    """Yalnız tek düğmesi 'Tamam' olan bilgi/hata kutusunu kapatır."""
    try:
        k = pg.locator(BILGI_KUTUSU).first
        dugmeler = k.locator("button")
        if dugmeler.count() == 1 and dugmeler.first.inner_text(timeout=2000).strip() in ("Tamam", "OK"):
            dugmeler.first.click()
            pg.wait_for_timeout(400)
            return True
    except Exception:
        pass
    return False


def _elle_pencere(pg):
    """Bilgi kutusu dışında görünür pencere (MFA, firma seçimi…) varsa başlığı/metni, yoksa ''. Mihsap'ın duyuru penceresi elle işlem
    istemez: × ile kapatılır (kapatılamazsa engel sayılır)."""
    mihsap.duyuru_kapat(pg)
    try:
        for i in range(pg.locator(".ant-modal-wrap:visible").count()):
            w = pg.locator(".ant-modal-wrap:visible").nth(i)
            if not w.locator(".ant-modal-confirm").count():
                return " ".join(w.inner_text(timeout=2000).split())[:120] or "pencere"
    except Exception:
        pass
    return ""


def _giris_ekrani(pg):
    try:
        return pg.locator('input[placeholder="Şifre"]:visible').count() > 0 and pg.locator("aside .ant-menu").count() == 0
    except Exception:
        return False


def _bekle(pg, iptal, saniye):
    son = time.time() + saniye
    while time.time() < son:
        mihsap._iptal_bak(iptal)
        pg.wait_for_timeout(500)


def _hash(pg):
    return pg.evaluate("() => location.hash")


def _hash_git(pg, h):
    pg.evaluate("h => { location.hash = h; }", h)


# ================================================================ mükellef ve entegratör kullanıcıları
def _mukellef(pg, vkn):
    dugme = pg.locator('button[aria-label="Mükellef listesini yenile"]').first
    if not dugme.count():
        raise MasaustuHatasi("Mihsap Desktop arayüzü değişmiş ('Mükellef listesini yenile' yok)")

    def kosul(r):
        return (r.request.method == "GET" and API_HOST.match(r.url) and _yol(r) == "/api/mali-musavir/getMukellefler"
                and not parse_qs(urlparse(r.url).query))
    j = mihsap._yanit(pg, kosul, lambda: dugme.click())
    for m in (j.get("sonucValue") or []):
        if vkn and vkn in (str(m.get("vergiNo") or "").strip(), str(m.get("vkn") or "").strip()):
            return {"id": m.get("id"), "firmaUnvan": m.get("firmaUnvan") or ""}
    return None


def _kullanici_hash(m):
    return f"#/entegrator/{m['id']}/{quote(m['firmaUnvan'], safe='')}"


def _kullanicilar(pg, m):
    mid = str(m["id"])

    def git():
        if _hash(pg).startswith(f"#/entegrator/{mid}/"):
            _hash_git(pg, "#/")
            pg.wait_for_timeout(500)
        _hash_git(pg, _kullanici_hash(m))
    j = mihsap._yanit(pg, lambda r: API_HOST.match(r.url) and _yol(r) == f"/api/entegrator/userList/{mid}", git)
    liste = []
    for u in (j.get("sonucValue") or []):
        if u.get("id") is not None:
            liste.append({"id": str(u.get("id")), "program": u.get("entegratorProgram") or "", "ad": u.get("entegratorAdi") or ""})
    del j                                           # entegratör kullanıcı/şifre içerir: tutulmaz
    adlar = [u["ad"] for u in liste]
    for u in liste:                                 # aynı adlı iki entegratör kaydı: sütunda ayrışsın
        if adlar.count(u["ad"]) > 1:
            u["ad"] = f"{u['ad']} #{u['id']}"
    return liste


def _fatura_ekrani(pg, m, u, iptal):
    """Kullanıcı listesinden entegratör satırına çift tıklayıp fatura ekranını açar. Döner: None (açıldı) ya da sorun metni.
    Elle işlem penceresi çıkarsa MasaustuEngel."""
    mid = str(m["id"])
    if not _hash(pg).startswith(_kullanici_hash(m)):
        _hash_git(pg, _kullanici_hash(m))
    satir = pg.locator(f'tr[data-row-key="{u["id"]}"]').first
    try:
        satir.wait_for(state="visible", timeout=30000)
    except Exception:
        raise MasaustuHatasi(f"{u['ad']}: entegratör satırı Mihsap Desktop'ta görünmedi") from None
    satir.dblclick()
    son = time.time() + 120
    while time.time() < son:
        mihsap._iptal_bak(iptal)
        h = _hash(pg)
        parca = h.split("/")
        if (h.startswith("#/taxpayers/entegratorFatura/") and len(parca) >= 7 and parca[4] == mid and parca[5] == u["id"]
                and pg.locator(".ant-tabs-tab-btn:visible").count()):
            return None
        metin = _bilgi_kutusu(pg)
        if metin:
            _bilgi_kapat(pg)
            return f"{u['ad']}: bağlanılamadı (Mihsap: {metin})"
        elle = _elle_pencere(pg)
        if elle:
            raise MasaustuEngel(f"Mihsap Desktop'ta {u['ad']} bağlantısı elle işlem istiyor ({elle[:60]}); pencere açık bırakıldı")
        if _giris_ekrani(pg):
            raise MasaustuEngel("Mihsap Desktop'ta oturum kapalı (uygulamada giriş yapın)")
        pg.wait_for_timeout(500)
    return f"{u['ad']}: entegratör ekranı 120 sn'de açılmadı"


# ================================================================ sekme sorgusu
def _tarih_dogru(pg, yer_tutucu, deger):
    try:
        return pg.locator(f'input[placeholder="{yer_tutucu}"]:visible').first.input_value(timeout=3000) == deger
    except Exception:
        return False


def _sekme_sorgu(pg, u, sekme, anahtar, uc, yon, vkn, bas, bit, iptal, gunluk):
    """Açık fatura ekranında tek sekme × tek aralık -> satırlar (liste). Okunamazsa MasaustuHatasi."""
    etiket = f"{u['ad']} {sekme} {bas:%d.%m}–{bit:%d.%m}"
    for a, b in (("Bitiş Tarihi", bit), ("Başlangıç Tarihi", bas), ("Bitiş Tarihi", bit)):   # önce bitiş: başlangıç > bitiş olmasın
        mihsap._tarih_yaz(pg, a, f"{b:%d.%m.%Y}")
    if not (_tarih_dogru(pg, "Başlangıç Tarihi", f"{bas:%d.%m.%Y}") and _tarih_dogru(pg, "Bitiş Tarihi", f"{bit:%d.%m.%Y}")):
        raise MasaustuHatasi(f"{etiket}: tarih aralığı ayarlanamadı")
    uid_anahtar, duz_anahtar = f"{anahtar}:{u['id']}", anahtar
    for deneme in (1, 2):
        pg.evaluate("ks => ks.forEach(k => sessionStorage.removeItem(k))", [uid_anahtar, duz_anahtar])
        yanitlar = []

        def dinle(r):
            if API_HOST.match(r.url) and _yol(r) == f"/api/entegrator/{uc}":
                q = parse_qs(urlparse(r.url).query)
                if (q.get("userInfoId") == [u["id"]] and q.get("baslangicTarihi") == [f"{bas:%Y%m%d}"]
                        and q.get("bitisTarihi") == [f"{bit:%Y%m%d}"]):
                    yanitlar.append(r)
        pg.on("response", dinle)
        try:
            pg.locator("button:visible", has_text="Sorgula").first.click()
            son = time.time() + 180
            okunan = None
            while time.time() < son:
                mihsap._iptal_bak(iptal)
                for r in yanitlar:
                    if r.status in (401, 403):
                        raise MasaustuEngel(f"Mihsap Desktop oturumu düştü (HTTP {r.status})")
                o = pg.evaluate(OKU_JS, [uid_anahtar, ALANLAR])
                if o.get("yok") and any(r.status == 200 for r in yanitlar):
                    o = pg.evaluate(OKU_JS, [duz_anahtar, ALANLAR])          # HTTP yolu: düz anahtar, yalnız bu isteğin yanıtı gelince
                if not o.get("yok"):
                    if o.get("hata"):
                        raise MasaustuHatasi(f"{etiket}: Mihsap önbelleği okunamadı ({o['hata']})")
                    okunan = o["satirlar"]
                    break
                metin = _bilgi_kutusu(pg)
                if metin:
                    _bilgi_kapat(pg)
                    if deneme == 1 and TEKRAR_UYARISI.search(metin):
                        gunluk(f"Mihsap Desktop: {etiket}: '{metin[:80]}' — 65 sn sonra bir kez daha denenecek.")
                        break
                    raise MasaustuHatasi(f"{etiket}: Mihsap: {metin}")
                elle = _elle_pencere(pg)
                if elle:
                    raise MasaustuEngel(f"Mihsap Desktop'ta {u['ad']} sorgusu elle işlem istiyor ({elle[:60]}); pencere açık bırakıldı")
                if _giris_ekrani(pg):
                    raise MasaustuEngel("Mihsap Desktop'ta oturum kapalı (uygulamada giriş yapın)")
                pg.wait_for_timeout(400)
            else:
                raise MasaustuHatasi(f"{etiket}: 180 sn'de sonuç gelmedi")
        finally:
            pg.remove_listener("response", dinle)
        if okunan is not None:
            break
        _bekle(pg, iptal, 65)
    else:
        raise MasaustuHatasi(f"{etiket}: Mihsap aynı aralığı tekrar sorgulatmadı")
    for r in yanitlar:                              # HTTP yolu: sayfalı yanıt tamamı değildir
        try:
            v = (r.json() or {}).get("sonucValue")
            if isinstance(v, dict) and not v.get("last", True):
                raise MasaustuHatasi(f"{etiket}: liste sayfalı geldi; tamamı okunamadı")
        except MasaustuHatasi:
            raise
        except Exception:
            pass
    satirlar = []
    for x in okunan:
        t = _tarih(x.get("belgeTarihi"))
        if t is None:
            raise MasaustuHatasi(f"{etiket}: tarihi okunamayan satır ({x.get('belgeNumarasi')})") from None
        if not (bas <= t <= bit):
            raise MasaustuHatasi(f"{etiket}: aralık dışı satır göründü ({x.get('belgeNumarasi')} {t:%d.%m.%Y}); sonuç kullanılmadı")
        taraf = x.get("aliciVknTckn") if yon == "alis" else x.get("saticiVknTckn")
        if taraf and str(taraf).strip() != vkn:
            raise MasaustuHatasi(f"{etiket}: listede başka mükellefin faturası göründü; sonuç kullanılmadı")
        karsi_vkn = x.get("saticiVknTckn") if yon == "alis" else x.get("aliciVknTckn")
        karsi = x.get("saticiUnvanAdSoyad") if yon == "alis" else x.get("aliciUnvanAdSoyad")
        tutar = x.get("toplamTutar")
        try:
            tutar = float(tutar)
        except (TypeError, ValueError):
            tutar = ""
        satirlar.append([sekme, u["ad"], x.get("belgeNumarasi") or "", x.get("ettn") or "", f"{t:%d.%m.%Y}", karsi_vkn or "", karsi or "",
                         tutar, x.get("paraBirimi") or "", x.get("durum") or "", "Evet" if x.get("aktarilmisMi") else "Hayır"])
    return satirlar


def _tarih(v):
    """Belge tarihi: yerel yol GG.AA.YYYY, HTTP yolu (Nilvera, e-Logo) GG-AA-YYYY; ISO da kabul edilir."""
    v = str(v or "").strip()[:10]
    for bicim in ("%d.%m.%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(v, bicim).date()
        except ValueError:
            pass
    return None


# ================================================================ çalıştırma
def _onbellek(vkn, ay, yil):
    k = (vkn, ay, yil)
    o = _ONBELLEK.get(k)
    if not o or time.time() - o["zaman"] > ONBELLEK_SURE:
        o = _ONBELLEK[k] = {"zaman": time.time(), "parca": {}}
    return o["parca"]


def calistir(p, f, ay, yil, gunluk, iptal=lambda: False):
    """mihsap_ent -> sonuç sözlüğü (emukellef._sonuc biçimi). Elle işlem gerekirse sonuçta '_md_engel' anahtarı olur (tarayici.py
    bu hizmeti çalıştırma boyunca durdurur); uygulama hiç kullanılamıyorsa MasaustuEngel."""
    ad = mihsap.AD["mihsap_ent"]
    if not sistem.WINDOWS:
        return emukellef.calistirilmadi(ad, sistem.yalniz_windows("Mihsap Desktop entegratör listesi"))
    vkn = mihsap.vkn_bul(f)
    if not vkn:
        return emukellef.calistirilmadi(ad, "Firmanın VKN'si bulunamadı (E-Mükellef mükellef listesi)")
    d = durum()
    if d["durum"] != "portlu":
        raise MasaustuEngel({"kapali": "Mihsap Desktop kapalı", "kurulu_degil": "Mihsap Desktop kurulu değil"}.get(
            d["durum"], "Mihsap Desktop bağlantı portu olmadan açık"))
    try:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{d['port']}", timeout=20000)
    except Exception as e:
        raise MasaustuEngel(f"Mihsap Desktop'a bağlanılamadı ({type(e).__name__})") from None
    try:
        pg = _ana_sayfa(browser)
        try:
            return _sorgu(pg, f, vkn, ay, yil, gunluk, iptal)
        except mihsap.MihsapOturumYok as e:       # web Mihsap oturumu değil: masaüstü engeli
            raise MasaustuEngel(f"Mihsap Desktop'ta oturum yok ({str(e)[:80]})") from None
    finally:
        try:
            browser.close()                         # yalnız bağlantıyı keser; uygulama açık kalır
        except Exception:
            pass


def _sorgu(pg, f, vkn, ay, yil, gunluk, iptal):
    if _giris_ekrani(pg) or not pg.locator("aside .ant-menu").count():
        raise MasaustuEngel("Mihsap Desktop'ta oturum açık değil (uygulamada giriş yapın)")
    if _elle_pencere(pg) or _bilgi_kutusu(pg):
        raise MasaustuEngel("Mihsap Desktop'ta açık bir pencere var; kapatıp tekrar deneyin")
    gunluk("Mihsap Desktop: entegratör listesi sorgulanıyor (sorgu bitene kadar uygulama penceresine dokunmayın)…")
    baslangic = _hash(pg)
    parca = _onbellek(vkn, ay, yil)
    araliklar = mihsap.ent_araliklari(ay, yil)
    sorunlar, eksik, md_engel = [], [], None
    with _Koruma(pg, gunluk) as koruma, mihsap.DuyuruBekcisi(pg):
        m = _mukellef(pg, vkn)
        if m is None:
            return emukellef.calistirilmadi(mihsap.AD["mihsap_ent"], f"Mihsap'ta bu VKN ({vkn}) ile mükellef yok")
        kullanicilar = _kullanicilar(pg, m)
        if not kullanicilar:
            return mihsap.ent_sonucu([], [], "", ay, yil)
        for u in kullanicilar:
            gerekli = [(u["id"], s[0], b, e) for s in SEKMELER for b, e in araliklar]
            if all(k in parca for k in gerekli) or md_engel:
                continue
            mihsap._iptal_bak(iptal)
            try:
                sorun = _fatura_ekrani(pg, m, u, iptal)
            except MasaustuEngel as e:
                md_engel = str(e)
                continue
            if sorun:
                sorunlar.append(sorun)
                continue
            portal_dustu = False
            for sekme, anahtar, uc, yon in SEKMELER:
                if md_engel or portal_dustu:
                    break
                if all((u["id"], sekme, b, e) in parca for b, e in araliklar):
                    continue
                dugme = pg.locator(".ant-tabs-tab-btn:visible", has_text=re.compile(rf"^\s*{re.escape(sekme)}\s*$")).first
                try:                                # ekran yeni açıldı: sekmeler çizilmeden "bu liste yok" denmesin (boş liste
                    dugme.wait_for(state="visible", timeout=5000)      # 30 dk önbelleğe giriyordu, 21.12.2026)
                except Exception:
                    pass
                if not dugme.count():
                    sorunlar.append(f"{u['ad']}: '{sekme}' sekmesi yok")
                    for b, e in araliklar:
                        parca[(u["id"], sekme, b, e)] = []      # entegratörde bu liste yok (ör. yalnız e-arşiv kullanan)
                    continue
                dugme.click()
                pg.wait_for_timeout(700)
                for b, e in araliklar:
                    if (u["id"], sekme, b, e) in parca:
                        continue
                    try:
                        parca[(u["id"], sekme, b, e)] = _sekme_sorgu(pg, u, sekme, anahtar, uc, yon, vkn, b, e, iptal, gunluk)
                    except MasaustuEngel as x:
                        md_engel = str(x)
                        break
                    except MasaustuHatasi as x:
                        sorunlar.append(str(x))
                        if PORTAL_DUSTU.search(str(x)):     # entegratör portal oturumu yok: kalan listeler de aynı hatayı verir
                            portal_dustu = True
                            break
                    except luca.Iptal:
                        raise
                    except Exception as x:          # Playwright zaman aşımı vb.: bu parça eksik kalır, diğerleri sürer
                        sorunlar.append(f"{u['ad']} {sekme} {b:%d.%m}–{e:%d.%m}: {type(x).__name__}")
        if not md_engel:
            try:
                _hash_git(pg, baslangic if baslangic and "entegratorFatura" not in baslangic else "#/entegrator")
            except Exception:
                pass
    satirlar = []
    for u in kullanicilar:
        for sekme, *_ in SEKMELER:
            for b, e in araliklar:
                k = (u["id"], sekme, b, e)
                if k in parca:
                    satirlar += parca[k]
                else:
                    eksik.append(f"{u['ad']} {sekme} {b:%d.%m}–{e:%d.%m}")
    if md_engel:
        sorunlar.insert(0, md_engel)
    s = mihsap.ent_sonucu(kullanicilar, satirlar, "; ".join(sorunlar), ay, yil, eksik)
    if koruma.kesilen:
        s["mesaj"] += f" (Salt okunur koruma {len(koruma.kesilen)} isteği kesti: {', '.join(koruma.kesilen[:3])}.)"
    if koruma.gecen:
        gunluk(f"Mihsap Desktop: uygulamanın kendi {len(koruma.gecen)} yazma isteği geçti ({', '.join(sorted(set(koruma.gecen))[:3])}).")
    if md_engel:
        s["_md_engel"] = md_engel
    if s.get("durum") == "hata" and sorunlar and not md_engel and all(KALICI.search(x) for x in sorunlar):
        s["kalici"] = True                          # otomatik tekrar yok: yanlış şifreyle yeniden deneme portal hesabını kilitleyebilir
        s["mesaj"] += " (Entegratör giriş bilgisi düzeltilmeden tekrar denenmez.)"
    return s

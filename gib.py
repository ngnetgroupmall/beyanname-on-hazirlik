# -*- coding: utf-8 -*-
"""GİB Dijital Vergi Dairesi / İnternet Vergi Dairesi: firma adına giriş ve ihracat Gümrük Çıkış Beyannamesi (GÇB) sorgusu.

Akış (komut.py luca gcb --firma … --ay … --yil …; luca_islem.py 'gcb' işlemi):
  1. Firmanın GİB kullanıcı kodu ve şifresi Luca'dan okunur: Beyannameler > Toplu Beyanname > GİB ŞİRKET sekmesi
     (editGibSirketGirisAction.do?b=topluBeyan; satır başına Kullanıcı Adı / Parola / Şifre). Dijital VD girişi "Kullanıcı Adı" + "Şifre"
     (6 hane) ile yapılır; "Parola" eski e-Beyanname parolasıdır, kullanılmaz.
  2. https://dijital.gib.gov.tr/portal/login açılır, kullanıcı kodu ve şifre doldurulur.
  3. GİB girişte RESİMLİ DOĞRULAMA KODU ister. Program bu kodu ÇÖZMEZ ve atlatmaz: resim küçük bir pencerede kullanıcıya
     gösterilir, kullanıcı yazar (firma başına tek kod). Kullanıcı yoksa (gözetimsiz çalışma) iş "doğrulama kodu girilmedi" ile biter.
  4. Portaldan İnternet Vergi Dairesi'ne geçilir; Mükellef Dosyası > Gümrük Çıkış Beyannameleri sorgusu (kapanış tarihi =
     istenen ay) yapılır, liste firma klasörüne yazılır (KDV\\YYYY-AA\\01_Kaynaklar\\GIB).
  5. İş bitince GİB çerezleri silinir (çıkış) ve GİB sekmeleri kapatılır.

GİZLİLİK KURALLARI (bu modülde her değişiklikte korunur):
  - Kullanıcı kodu / şifre yalnız bellekte tutulur; günlüğe, sonuç dosyasına, ekran görüntüsüne, istisna metnine YAZILMAZ.
  - Luca ekranı şifreleri gösterecek şekilde AÇILMAZ: bilgi sayfa içi istekle okunur, yalnız istenen firmanın satırı alınır.
  - Şifre hatalı yanıtında YENİDEN DENENMEZ (hesap kilitlenmesin); yalnız doğrulama kodu hatasında kod yeniden sorulur.
"""
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

GIRIS = "https://dijital.gib.gov.tr/portal/login"
GIB_HOST = re.compile(r"(^|\.)gib\.gov\.tr$")
LUCA_EKRAN = "editGibSirketGirisAction.do?b=topluBeyan"
KOD_DENEME = 3                      # doğrulama kodu en çok kaç kez sorulur
KOD_BEKLEME_SN = 180                # kullanıcının kodu yazması için süre


class GibHatasi(Exception):
    """GİB işi yapılamadı (metin kullanıcıya gösterilir; giriş bilgisi İÇERMEZ)."""


# ================================================================ 1. Luca'dan firma GİB bilgisi
_LUCA_OKU_JS = """async p => {
    const satir = d => {
        const kutu = [...d.querySelectorAll('input.sirket-id')].find(i => i.getAttribute('sirketid') === p.sid);
        if (!kutu) return {durum: 'satir_yok', satir: d.querySelectorAll('input.sirket-id').length};
        const al = ad => { const e = d.getElementById(ad + '_' + p.sid); return e ? String(e.value || e.getAttribute('value') || '').trim() : null; };
        return {durum: 'tamam', vergino: (kutu.getAttribute('vergino') || '').trim(), tckn: (kutu.getAttribute('tckimlikno') || '').trim(),
                kullanici: al('KULLANICI_ADI'), sifre: al('SIFRE')};
    };
    if (p.canli) return satir(document);
    const r = await fetch(p.adres, {credentials: 'same-origin'});
    if (!r.ok) return {durum: 'http', kod: r.status};
    const html = new TextDecoder('iso-8859-9').decode(await r.arrayBuffer());
    return satir(new DOMParser().parseFromString(html, 'text/html'));
}"""


def luca_gib_bilgisi(luca_pg, sirket_id, vkn=None, gunluk=lambda m: None):
    """Luca GİB ŞİRKET ekranından firmanın GİB kullanıcı kodu + şifresi. -> {"kullanici", "sifre"} (yalnız bellekte kullanılır).
    Ekrandaki TÜM firmaların bilgisi sayfa içinde kalır; Python'a yalnız istenen firmanın satırı gelir. vkn verilirse satırın
    vergi/TC kimlik numarasıyla karşılaştırılır (başka firmanın bilgisiyle giriş yapılmasın)."""
    import luca
    fr = luca_pg.frame(name="frm3") or luca_pg.frame(name="frm4")
    if fr is None:
        raise GibHatasi("Luca penceresi açık değil; GİB bilgisi okunamadı.")
    adres = luca._taban(luca_pg) + LUCA_EKRAN + "&c_musteri_id=" + luca._musteri_id(luca_pg)
    sid = str(sirket_id)
    try:
        s = fr.evaluate(_LUCA_OKU_JS, {"sid": sid, "adres": adres, "canli": False})
    except Exception as e:
        raise GibHatasi(f"Luca GİB ŞİRKET ekranı okunamadı ({type(e).__name__}).") from None
    if s.get("durum") == "tamam" and not (s.get("kullanici") and s.get("sifre")):
        # Değerler sayfa açıldıktan sonra dolduruluyorsa: ekran frm3'te gerçekten açılıp okunur, sonra hemen kapatılır
        f3 = luca_pg.frame(name="frm3")
        if f3 is not None:
            onceki = f3.url
            try:
                f3.goto(adres, timeout=60_000)
                f3.wait_for_selector("input.sirket-id", state="attached", timeout=30_000)
                time.sleep(1)
                s2 = f3.evaluate(_LUCA_OKU_JS, {"sid": sid, "canli": True})
                if s2.get("durum") == "tamam" and s2.get("kullanici") and s2.get("sifre"):
                    s = s2
            except Exception:
                pass
            finally:
                try:                                # şifreli ekran pencerede kalmasın
                    f3.goto(onceki if onceki and LUCA_EKRAN.split("?")[0] not in onceki else "about:blank", timeout=30_000)
                except Exception:
                    pass
    if s.get("durum") == "http":
        raise GibHatasi(f"Luca GİB ŞİRKET ekranı açılmadı (HTTP {s.get('kod')}).")
    if s.get("durum") != "tamam":
        raise GibHatasi(f"Luca GİB ŞİRKET listesinde bu firma yok (Luca şirket no {sid}; listede {s.get('satir', 0)} firma).")
    kimlik = {x for x in (re.sub(r"\D", "", s.get("vergino") or ""), re.sub(r"\D", "", s.get("tckn") or "")) if x}
    v = re.sub(r"\D", "", str(vkn or ""))
    if v and kimlik and v not in kimlik:
        raise GibHatasi("Luca GİB ŞİRKET satırındaki vergi/TC kimlik numarası firmanın VKN'siyle aynı değil; giriş yapılmadı.")
    if not s.get("kullanici") or not s.get("sifre"):
        eksik = " ve ".join(a for a, d in (("Kullanıcı Adı", s.get("kullanici")), ("Şifre", s.get("sifre"))) if not d)
        raise GibHatasi(f"Luca'da bu firmanın GİB {eksik} alanı boş (Beyannameler > Toplu Beyanname > GİB ŞİRKET'te kaydedin).")
    gunluk("GİB: firmanın kullanıcı kodu ve şifresi Luca'dan okundu (değerler günlüğe yazılmaz).")
    return {"kullanici": s["kullanici"], "sifre": s["sifre"]}


# ================================================================ 2–3. Dijital VD girişi (doğrulama kodunu KULLANICI yazar)
def kod_sor(png, baslik, iptal=lambda: False, bekleme_sn=KOD_BEKLEME_SN):
    """Doğrulama kodu resmini küçük bir pencerede kullanıcıya gösterir (ayrı süreç: her iş parçacığından çalışır).
    -> yazılan kod | "" (kullanıcı 'Resmi yenile' dedi) | None (vazgeçti / süre doldu / pencere açılamadı)."""
    with tempfile.TemporaryDirectory(prefix="gibkod-") as d:
        yol = Path(d) / "kod.png"
        yol.write_bytes(png)
        try:
            p = subprocess.Popen([sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--kod-penceresi", str(yol), baslik,
                                  str(int(bekleme_sn))], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            return None
        son = time.time() + bekleme_sn + 10
        while p.poll() is None:
            if iptal() or time.time() > son:
                p.kill()
                return None
            time.sleep(0.3)
        cikti = (p.stdout.read() or b"").decode("utf-8", "replace").strip()
    if cikti.startswith("KOD:"):
        return re.sub(r"\s", "", cikti[4:])[:12]
    return "" if cikti == "YENILE" else None


def _uyari_metni(pg):
    try:
        return pg.evaluate("""() => [...document.querySelectorAll('[role=alert], .MuiAlert-message, .MuiSnackbarContent-message, .Mui-error')]
            .map(e => (e.innerText || '').trim()).filter(Boolean).join(' | ').slice(0, 300)""")
    except Exception:
        return ""


def giris(ctx, bilgi, etiket, gunluk, iptal=lambda: False, sor=kod_sor):
    """Dijital VD'ye firma adına girer. -> giriş yapılmış sayfa. Şifre hatasında yeniden denemez."""
    pg = ctx.new_page()
    try:
        pg.goto(GIRIS, timeout=60_000)
        pg.wait_for_selector("#userid", state="visible", timeout=45_000)
        try:                                        # açılışta çıkan duyuru penceresi
            pg.locator('button[aria-label="close"]').first.click(timeout=2500)
        except Exception:
            pass
        for deneme in range(1, KOD_DENEME + 1):
            if iptal():
                raise GibHatasi("iptal edildi")
            pg.fill("#userid", bilgi["kullanici"])
            pg.fill("#sifre", bilgi["sifre"])
            resim = pg.locator('img[alt="captchaImg"]').first
            resim.wait_for(state="visible", timeout=20_000)
            gunluk(f"GİB: doğrulama kodu bekleniyor ({etiket}); ekrandaki küçük pencereye kodu yazın ({deneme}/{KOD_DENEME}).")
            kod = sor(resim.screenshot(), etiket, iptal)
            if kod is None:
                raise GibHatasi("doğrulama kodu girilmedi (kullanıcı yok / vazgeçildi); GİB'e giriş yapılmadı")
            if kod == "":
                pg.locator('button[aria-label="refreshCaptchabtn"]').first.click(timeout=5000)
                time.sleep(1.5)
                continue
            pg.fill("#dk", kod)
            pg.locator("button[title='Giriş Yap']").first.click(timeout=10_000)
            son = time.time() + 30
            uyari = ""
            while time.time() < son:
                time.sleep(0.5)
                if "/login" not in urlparse(pg.url).path:
                    gunluk("GİB: Dijital Vergi Dairesi'ne giriş yapıldı.")
                    return pg
                uyari = _uyari_metni(pg)
                if uyari:
                    break
            if re.search(r"doğrulama|güvenlik kodu|captcha", uyari, re.I) and not re.search(r"şifre|parola|kullanıcı", uyari, re.I):
                gunluk("GİB: doğrulama kodu kabul edilmedi; yeniden sorulacak.")
                continue
            # Şifre/kullanıcı hatası ya da tanınmayan yanıt: YENİDEN DENENMEZ (hesap kilitlenmesin)
            raise GibHatasi("GİB girişi kabul edilmedi: " + (uyari or "yanıt alınamadı (30 sn)") +
                            " — Luca'daki GİB ŞİRKET bilgisini kontrol edin; program yeniden denemedi.")
        raise GibHatasi(f"doğrulama kodu {KOD_DENEME} kez kabul edilmedi")
    except Exception:
        cikis(ctx)
        raise


def cikis(ctx, gunluk=lambda m: None):
    """GİB oturumunu kapatır: gib.gov.tr sekmeleri kapanır, çerezleri silinir (kalıcı profilde firma oturumu kalmasın)."""
    for pg in list(ctx.pages):
        try:
            if not pg.is_closed() and GIB_HOST.search(urlparse(pg.url).hostname or ""):
                pg.close()
        except Exception:
            pass
    try:
        ctx.clear_cookies(domain=re.compile(r"(^|\.)gib\.gov\.tr$"))
        gunluk("GİB: oturum kapatıldı (çerezler silindi).")
    except Exception:
        pass


# ================================================================ 4. İnternet Vergi Dairesi ve GÇB listesi
PORTAL = "https://dijital.gib.gov.tr/portal"
INTVRG_HOST = "intvrg.gib.gov.tr"
INTVRG_BEKLEME_SN = 60
GCB_DENEME, GCB_ARA_SN = 4, 4       # yalnız liste sorgusu yinelenir (giriş DEĞİL)
GCB_KOLONLAR = ["Tescil No", "Gümrük Müdürlüğü", "Kapanış Tarihi"]
GCB_NOT = ("GİB notu: gümrük çıkış beyannamesi bilgileri haftalık güncellenir; son günlerde kapanan beyannameler listede "
           "henüz görünmeyebilir.")
# Kısayol kaydırmalı şeritte üç kopyadır; yalnız ekranın içindeki kopyaya tıklanabilir (ilk kopya ekran dışında: 21.12.2026 zaman aşımı)
_KISAYOL_JS = """ad => { const r = [...document.querySelectorAll('img[alt]')].filter(i => i.alt === ad);
    return {adet: r.length, gorunen: r.findIndex(i => { const k = i.getBoundingClientRect();
        return i.offsetParent && k.width > 0 && k.x >= 0 && k.x + k.width <= innerWidth; })}; }"""


def _olay_bekle(ctx, ms):
    """Playwright olaylarını işleyerek bekler. time.sleep sırasında yeni sekme / adres değişikliği ctx.pages'e YANSIMAZ (eşzamanlı
    API olayları yalnız kendi çağrıları içinde işler): 22.12.2026'da açılan İnternet VD sekmesi bu yüzden görülmedi."""
    for p in list(ctx.pages):
        try:
            if not p.is_closed():
                p.wait_for_timeout(ms)
                return
        except Exception:
            continue
    time.sleep(ms / 1000)


def intvrg_ac(ctx, pg, gunluk, iptal=lambda: False):
    """Dijital VD ana sayfasından İnternet Vergi Dairesi'ne geçer (Geçiş Yapılabilecek Uygulamalar > İnternet Vergi Dairesi > ONAYLA).
    Portal önce /apigateway/auth/tdvd/intvrg-login'den tek kullanımlık adres alır, sonra aynı sekmeyi (ya da yeni bir sekmeyi)
    intvrg.gib.gov.tr/intvrg_side/main.jsp?token=… adresine götürür. -> o sayfa.
    DİKKAT: GİB bu geçişte kullanıcının açık başka İnternet VD oturumlarını sonlandırır (ONAYLA penceresindeki uyarı)."""
    if urlparse(pg.url).path.rstrip("/") != "/portal":
        pg.goto(PORTAL, timeout=60_000)
    ad = "İnternet Vergi Dairesi"
    kisayol = pg.locator(f'img[alt="{ad}"]')
    kisayol.first.wait_for(state="attached", timeout=45_000)
    try:                                            # giriş sonrası çıkabilen duyuru penceresi
        pg.locator('[role=dialog] button[aria-label="close"]').first.click(timeout=1500)
    except Exception:
        pass
    d, son = {"gorunen": -1}, time.time() + 15
    while time.time() < son:
        d = pg.evaluate(_KISAYOL_JS, ad)
        if d.get("gorunen", -1) >= 0:
            break
        time.sleep(0.5)
    if d.get("gorunen", -1) < 0:                    # şerit başka kısayolu gösteriyorsa tam liste açılır
        try:
            pg.get_by_text("Hepsini gör", exact=True).first.click(timeout=5000)
            time.sleep(1)
            d = pg.evaluate(_KISAYOL_JS, ad)
        except Exception:
            pass
    if d.get("gorunen", -1) < 0:
        raise GibHatasi("Dijital Vergi Dairesi ana sayfasında 'İnternet Vergi Dairesi' kısayolu bulunamadı (portal değişmiş olabilir)")
    kisayol.nth(d["gorunen"]).click(timeout=15_000)
    pg.locator("button[title='ONAYLA'], [role=dialog] button:has-text('ONAYLA')").first.click(timeout=15_000)
    son = time.time() + INTVRG_BEKLEME_SN
    while time.time() < son:
        if iptal():
            raise GibHatasi("iptal edildi")
        _olay_bekle(ctx, 500)
        for p in ctx.pages:
            try:
                u = None if p.is_closed() else urlparse(p.url)
            except Exception:
                u = None
            if u and u.hostname == INTVRG_HOST and u.path.endswith("/main.jsp") and "token=" in u.query:
                try:                                # oturum, sayfa kendi ilk isteklerini yapıp menüyü çizince hazırdır
                    p.wait_for_load_state("load", timeout=30_000)
                    p.get_by_text("Mükellef İşlemleri").first.wait_for(state="visible", timeout=45_000)
                except Exception:
                    gunluk("GİB: İnternet Vergi Dairesi menüsü görünmedi; sorgu yine de denenecek.")
                gunluk("GİB: İnternet Vergi Dairesi açıldı.")
                return p
    raise GibHatasi(f"İnternet Vergi Dairesi {INTVRG_BEKLEME_SN} sn içinde açılmadı")


# Mükellef Dosyası > Gümrük Çıkış Beyannameleri > "Tarih Aralığı ile Sorgula"nın gönderdiği istek (salt okunur sorgu). Oturum
# anahtarı sayfanın içinde kalır; Python'a yalnız yanıt gelir.
_GCB_JS = """async p => {
    const t = new URLSearchParams(location.search).get('token');
    if (!t) return {durum: 'anahtar_yok'};
    const jp = {tarih: true, tescil: false, vkn: {vkn: p.vkn}, basTarih: p.bas, bitTarih: p.bit, tescilNo: ''};
    const g = new URLSearchParams({cmd: 'gumrukIslemleri_gumrukSorgulaSorgu',
        callid: Math.random().toString(16).slice(2, 15) + '-' + (10 + Math.floor(Math.random() * 80)), token: t, jp: JSON.stringify(jp)});
    const r = await fetch('/intvrg_server/dispatch', {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'}, body: g.toString()});
    if (!r.ok) return {durum: 'http', kod: r.status};
    try { return {durum: 'tamam', veri: await r.json()}; } catch (e) { return {durum: 'json_degil'}; }
}"""


def _tarih_anahtari(metin):
    m = re.fullmatch(r"\s*(\d{1,2})[./](\d{1,2})[./](\d{4})\s*", str(metin or ""))
    return (int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else (9999, 0, 0)


def gcb_listesi(ivd, vkn, bas, bit):
    """Firmanın kapanış tarihi bas–bit aralığındaki Gümrük Çıkış Beyannameleri.
    -> [{"tescil_no", "gumruk", "kapanis_tarihi"}] (kapanış tarihi, sonra tescil no sırasıyla)."""
    v = re.sub(r"\D", "", str(vkn or ""))
    if len(v) not in (10, 11):
        raise GibHatasi("firmanın vergi/TC kimlik numarası bilinmiyor; GÇB sorgulanamadı")
    try:
        s = ivd.evaluate(_GCB_JS, {"vkn": v, "bas": f"{bas:%Y%m%d}", "bit": f"{bit:%Y%m%d}"})
    except Exception as e:
        raise GibHatasi(f"GÇB sorgusu gönderilemedi ({type(e).__name__})") from None
    if not isinstance(s, dict) or s.get("durum") != "tamam" or not isinstance(s.get("veri"), dict):
        neden = {"anahtar_yok": "İnternet Vergi Dairesi oturumu bulunamadı", "http": f"HTTP {s.get('kod')}" if isinstance(s, dict) else "",
                 "json_degil": "beklenmeyen yanıt (oturum düşmüş olabilir)"}.get(s.get("durum") if isinstance(s, dict) else "", "yanıt alınamadı")
        raise GibHatasi("GÇB sorgusu yapılamadı: " + neden)
    j = s["veri"]
    if j.get("error") or not isinstance(j.get("data"), list):
        mesaj = "; ".join(str(m.get("text") or "") for m in (j.get("messages") or []) if isinstance(m, dict)).strip("; ")
        raise GibHatasi("GİB GÇB sorgusu: " + (mesaj[:300] or "veri gelmedi"))
    satirlar = [{"tescil_no": str(x.get("tescilNo") or "").strip(), "gumruk": str(x.get("gumruk") or "").strip(),
                 "kapanis_tarihi": str(x.get("kapanisTarihi") or "").strip()} for x in j["data"] if isinstance(x, dict)]
    return sorted(satirlar, key=lambda x: (_tarih_anahtari(x["kapanis_tarihi"]), x["tescil_no"]))


def _gcb_excel(baslik, aciklama, satirlar):
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "GÇB"
    ws.append([baslik])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([aciklama])
    ws.append([GCB_NOT])
    ws.append([])
    ws.append(["Sıra"] + GCB_KOLONLAR)
    for h in ws[5]:
        h.font, h.fill, h.alignment = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3864"), Alignment(horizontal="center")
    for n, x in enumerate(satirlar, 1):
        ws.append([n, x["tescil_no"], x["gumruk"], x["kapanis_tarihi"]])
    if not satirlar:
        ws.append(["", "Bu dönemde kapanan gümrük çıkış beyannamesi yok."])
    for harf, en in (("A", 7), ("B", 26), ("C", 44), ("D", 16)):
        ws.column_dimensions[harf].width = en
    bellek = io.BytesIO()
    wb.save(bellek)
    return bellek.getvalue()


def gcb_kaydet(sirket_id, yil, ay, bas, bit, satirlar, gunluk=lambda m: None):
    """Listeyi firmanın dönem klasörüne yazar: KDV\\YYYY-AA\\01_Kaynaklar\\GIB\\<Firma> <Ay Yıl> Gumruk Cikis Beyannameleri
    (sorgu gg.aa.yyyy).xlsx + .json. Firma klasörü firmalar.json'dan (luca_sirket_id) bulunur. Aynı içerik bugün zaten kayıtlıysa
    yeniden yazılmaz. -> xlsx yolu (str) | None (firma klasörü tanımsız)."""
    import json
    from datetime import datetime
    import ayar
    import cikti
    try:
        liste = (json.loads(ayar.firmalar_json().read_text(encoding="utf-8")) or {}).get("firmalar", [])
    except (OSError, ValueError):
        liste = []
    f = [x for x in liste if isinstance(x, dict) and x.get("klasor") and str(x.get("luca_sirket_id") or "") == str(sirket_id)]
    if len(f) != 1:
        gunluk("GİB: firmanın klasörü firmalar.json'da tek kayıtla bulunamadı; GÇB listesi dosyaya yazılmadı (sonuçta duruyor).")
        return None
    firma = f[0].get("ad") or f[0]["klasor"]
    hedef = cikti.donem_klasoru(f[0]["klasor"], yil, ay, "01_Kaynaklar", "GIB", gunluk=gunluk)
    hedef.mkdir(parents=True, exist_ok=True)
    donem_adi = f"{cikti.AYLAR[ay - 1]} {yil}"
    ad = cikti.temiz_ad(f"{firma} {donem_adi} Gumruk Cikis Beyannameleri (sorgu {datetime.now():%d.%m.%Y})")
    for p in cikti._surumler(hedef, ad, ".json"):
        try:
            if json.loads(p.read_text(encoding="utf-8")).get("satirlar") == satirlar and p.with_suffix(".xlsx").exists():
                gunluk(f"GİB: aynı GÇB listesi bugün zaten kayıtlı, yeniden yazılmadı: {p.with_suffix('.xlsx').name}")
                return str(p.with_suffix(".xlsx"))
        except (OSError, ValueError):
            continue
    kok = cikti._bos_ad(hedef, ad, [".json", ".xlsx"])
    aralik = f"{bas:%d.%m.%Y}–{bit:%d.%m.%Y}"
    aciklama = (f"Kaynak: GİB İnternet Vergi Dairesi > Mükellef Dosyası > Gümrük Çıkış Beyannameleri; kapanış tarihi {aralik}; "
                f"sorgu zamanı {datetime.now():%d.%m.%Y %H:%M}; {len(satirlar)} beyanname.")
    veri = {"schema_version": 1, "firma": firma, "donem": donem_adi, "yil": yil, "ay": ay, "kapanis_araligi": aralik,
            "olusturma": f"{datetime.now():%d.%m.%Y %H:%M:%S}", "kaynak": "GİB İnternet Vergi Dairesi / Mükellef Dosyası",
            "not": GCB_NOT, "satirlar": satirlar}
    cikti.guvenli_yaz(hedef / f"{kok}.json", json.dumps(veri, ensure_ascii=False, indent=2).encode("utf-8"))
    x = cikti.guvenli_yaz(hedef / f"{kok}.xlsx", _gcb_excel(f"{firma} — {donem_adi} Gümrük Çıkış Beyannameleri", aciklama, satirlar))
    gunluk(f"GİB: GÇB listesi kaydedildi: {x}")
    return str(x)


# ================================================================ Mükellef Dosyası: Beyannameler, Tahsilat, Ekstre (22.12.2026)
# Aynı girişle (tek doğrulama kodu) İnternet Vergi Dairesi > Mükellef Dosyası'nın öteki SORGU ekranları. Yalnız okuma: aşağıdaki
# komut listesi dışında istek gönderilmez (dilekçe, ödeme, bildirim yok).
DOSYA_KOMUTLARI = frozenset({
    "sicilIslemleri_loadBagliVD",                   # firmanın bağlı olduğu vergi daireleri
    "sicilIslemleri_loadVergiMukellefiyetleri",     # vergi türü kodları ve adları
    "beyannameIslemleri_beyannameSorgulaSorgu",     # verilen beyannameler (tür, dönem)
    "tahsilatIslemleri_thsSorgula",                 # tahsilat fişleri
    "tahsilatIslemleri_thsSatirSorgula",            # bir tahsilat fişinin tutarları
    "ekstreIslemleri_ekstreSonuc",                  # son bir ayın tahakkuk / tahsilat ekstresi
})
DOSYA_GERI_AY = 2                   # beyanname ve tahsilat sorgusu dönemden kaç ay geriye başlar
DOSYA_AYRINTI_SINIRI = 60           # tutarı ayrıca sorulacak tahsilat fişi sayısı üst sınırı
DOSYA_ARA_MS = 350                  # ardışık sorgular arasındaki bekleme
BEYANNAME_KOLONLAR = ["Beyanname Türü", "Vergilendirme Dönemi", "Düzeltme Gerekçesi", "Kaynak"]
TAHSILAT_KOLONLAR = ["Vergi Dairesi", "Vergi Türü", "Vergilendirme Dönemi", "Ödeme Tarihi", "Ödenen", "Gecikme Zammı",
                     "Tahsilat Fiş No", "Tahakkuk Fiş No", "Ayrıntı"]
EKSTRE_KOLONLAR = ["Vergi Dairesi", "Vergi Türü", "Vergilendirme Dönemi", "Tarih", "Fiş Türü", "Tutar", "Fiş No", "Açıklama"]
EKSTRE_NOT = "GİB notu: ekstre son bir aya ait tahakkuk (THK), tahsilat (THS) ve düzeltme işlemlerini kapsar."

_DOSYA_JS = """async p => {
    const t = new URLSearchParams(location.search).get('token');
    if (!t) return {durum: 'anahtar_yok'};
    const g = new URLSearchParams({cmd: p.cmd,
        callid: Math.random().toString(16).slice(2, 15) + '-' + (10 + Math.floor(Math.random() * 80)), token: t, jp: JSON.stringify(p.jp)});
    const r = await fetch('/intvrg_server/dispatch', {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'}, body: g.toString()});
    if (!r.ok) return {durum: 'http', kod: r.status};
    try { return {durum: 'tamam', veri: await r.json()}; } catch (e) { return {durum: 'json_degil'}; }
}"""


def _dosya_sorgu(ivd, cmd, jp, ad):
    """Mükellef Dosyası sorgusu (yalnız DOSYA_KOMUTLARI). -> yanıtın "data" alanı (dict | list)."""
    if cmd not in DOSYA_KOMUTLARI:
        raise GibHatasi(f"{ad}: izin verilmeyen GİB komutu")
    try:
        s = ivd.evaluate(_DOSYA_JS, {"cmd": cmd, "jp": jp})
    except Exception as e:
        raise GibHatasi(f"{ad} sorgusu gönderilemedi ({type(e).__name__})") from None
    if not isinstance(s, dict) or s.get("durum") != "tamam" or not isinstance(s.get("veri"), dict):
        neden = {"anahtar_yok": "İnternet Vergi Dairesi oturumu bulunamadı", "http": f"HTTP {s.get('kod')}" if isinstance(s, dict) else "",
                 "json_degil": "beklenmeyen yanıt (oturum düşmüş olabilir)"}.get(s.get("durum") if isinstance(s, dict) else "", "yanıt alınamadı")
        raise GibHatasi(f"{ad} sorgusu yapılamadı: {neden}")
    j = s["veri"]
    if j.get("error") or "data" not in j:
        mesaj = "; ".join(str(m.get("text") or "") for m in (j.get("messages") or []) if isinstance(m, dict)).strip("; ")
        raise GibHatasi(f"GİB {ad} sorgusu: " + (_gizle(mesaj)[:300] or "veri gelmedi"))
    return j["data"]


def _kimlik(vkn):
    v = re.sub(r"\D", "", str(vkn or ""))
    if len(v) not in (10, 11):
        raise GibHatasi("firmanın vergi/TC kimlik numarası bilinmiyor; Mükellef Dosyası sorgulanamadı")
    return v


def _liste(x):
    """GİB tek kayıtta liste yerine sözlük döndürebilir."""
    return [y for y in x if isinstance(y, dict)] if isinstance(x, list) else ([x] if isinstance(x, dict) else [])


def _tutar(metin):
    try:
        return round(float(str(metin or "0").replace(",", ".")), 2)
    except ValueError:
        return 0.0


def _donem_yazi(d):
    """'202610202610' -> '10/2026-10/2026' (başka biçim olduğu gibi kalır)."""
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{4})(\d{2})", str(d or "").strip())
    return f"{m.group(2)}/{m.group(1)}-{m.group(4)}/{m.group(3)}" if m else str(d or "").strip()


def _donem_anahtari(d):
    m = re.match(r"\s*(\d{1,2})/(\d{4})", str(d or ""))
    return (int(m.group(2)), int(m.group(1))) if m else (9999, 0)


def _ay_kaydir(yil, ay, fark):
    n = yil * 12 + (ay - 1) + fark
    return n // 12, n % 12 + 1


def bagli_vd(ivd, vkn):
    """-> [{"kod", "faal"}] (faal olanlar önce)."""
    d = _dosya_sorgu(ivd, "sicilIslemleri_loadBagliVD", {"vergiNo": _kimlik(vkn)}, "Vergi dairesi")
    vd = [{"kod": str(x.get("vdKodu") or "").strip(), "faal": str(x.get("faalKodu")) == "1"} for x in _liste(d)]
    return sorted((x for x in vd if x["kod"]), key=lambda x: (not x["faal"], x["kod"]))


def vergi_adlari(ivd, vkn):
    """-> {"0015": "KDV GERCEK", ...} (alınamazsa boş)."""
    try:
        d = _dosya_sorgu(ivd, "sicilIslemleri_loadVergiMukellefiyetleri", {"vergiNo": _kimlik(vkn)}, "Vergi türleri")
    except GibHatasi:
        return {}
    return {str(x.get("vergiKodu")): str(x.get("vergiAdi") or "").strip() for x in _liste(d) if re.fullmatch(r"\d{4}", str(x.get("vergiKodu") or ""))}


def beyanname_listesi(ivd, vkn, bas, bit):
    """Verilen beyannameler; bas, bit: (yıl, ay) vergilendirme dönemi. -> [{"tur", "surum", "donem", "duzeltme", "kaynak"}]"""
    d = _dosya_sorgu(ivd, "beyannameIslemleri_beyannameSorgulaSorgu",
                     {"vkn": {"vkn": _kimlik(vkn)}, "basDonem": {"ay": f"{bas[1]:02d}", "yil": str(bas[0])},
                      "bitDonem": {"ay": f"{bit[1]:02d}", "yil": str(bit[0])}}, "Beyanname")
    kayit = _liste(((d.get("beyanname") or {}).get("beyanname")) if isinstance(d, dict) and isinstance(d.get("beyanname"), dict) else None)
    out = []
    for x in kayit:
        tur, _, surum = str(x.get("beyanname_turu") or "").strip().partition("_")
        out.append({"tur": tur, "surum": surum, "donem": _donem_yazi(x.get("donem")), "duzeltme": str(x.get("aciklama") or "").strip(),
                    "kaynak": str(x.get("kaynak") or "").strip()})
    return sorted(out, key=lambda x: (_donem_anahtari(x["donem"]), x["tur"], x["duzeltme"]))


def tahsilat_listesi(ivd, vkn, vd, bas, bit, bekle=lambda: None):
    """Vergi dairesindeki tahsilat fişleri (tüm vergi türleri); bas, bit: (yıl, ay). Tutarlar fiş ayrıntısından alınır.
    -> [{"vergi", "donem", "odeme_tarihi", "odenen", "gecikme_zammi", "tahsilat_fis", "tahakkuk_fis", "ayrinti"}]"""
    v = _kimlik(vkn)
    d = _dosya_sorgu(ivd, "tahsilatIslemleri_thsSorgula",
                     {"vkn": v, "vd": vd, "vergiKodu": "hepsi", "basAy": f"{bas[1]:02d}", "basYil": str(bas[0]),
                      "bitAy": f"{bit[1]:02d}", "bitYil": str(bit[0])}, "Tahsilat")
    out = []
    for n, x in enumerate(y for y in _liste(d.get("tahsilatlar") if isinstance(d, dict) else None) if y.get("tahsilatoid")):
        s = {"vergi": str(x.get("vergikodu") or "").strip(), "donem": str(x.get("vergidonem") or "").strip(),
             "odeme_tarihi": str(x.get("odemetarihi") or "").strip(), "odenen": None, "gecikme_zammi": None,
             "tahsilat_fis": str(x.get("thsfisno") or "").strip(), "tahakkuk_fis": str(x.get("thkfisno") or "").strip(), "ayrinti": ""}
        if n < DOSYA_AYRINTI_SINIRI:
            bekle()
            try:
                a = _dosya_sorgu(ivd, "tahsilatIslemleri_thsSatirSorgula", {"vdKodu": vd, "tahsilatOid": x["tahsilatoid"], "vkn": v},
                                 "Tahsilat ayrıntısı")
                kalem = _liste(a.get("ths") if isinstance(a, dict) else None)
                toplam = next((k for k in kalem if "toplamodenen" in k), None)
                satir = [k for k in kalem if "thsodenen" in k]
                s["odenen"] = _tutar(toplam["toplamodenen"]) if toplam else round(sum(_tutar(k.get("thsodenen")) for k in satir), 2)
                s["gecikme_zammi"] = _tutar(toplam.get("toplamgzammi")) if toplam else round(sum(_tutar(k.get("thsgzammi")) for k in satir), 2)
                s["ayrinti"] = "; ".join(f"{str(k.get('detayvergikodu') or '').strip()}: {_tutar(k.get('thsodenen')):.2f}"
                                         + (f" + gecikme zammı {_tutar(k.get('thsgzammi')):.2f}" if _tutar(k.get("thsgzammi")) else "")
                                         for k in satir)
            except GibHatasi as e:
                s["ayrinti"] = f"tutar alınamadı: {e}"[:200]
        else:
            s["ayrinti"] = "tutar sorulmadı (fiş sayısı sınırı)"
        out.append(s)
    return sorted(out, key=lambda x: (_tarih_anahtari(x["odeme_tarihi"]), x["vergi"], x["tahsilat_fis"]))


def ekstre_listesi(ivd, vkn, vd):
    """Vergi dairesindeki son bir ayın ekstresi. -> ({"bas", "bit"}, [{"vergi", "donem", "tarih", "fis_turu", "tutar", "fis_no", "aciklama"}])"""
    d = _dosya_sorgu(ivd, "ekstreIslemleri_ekstreSonuc", {"bagliVD": vd, "vkn": _kimlik(vkn)}, "Ekstre")
    d = d if isinstance(d, dict) else {}
    out = []
    for y in _liste(d.get("ekstreler")):
        x = y.get("ekstre") if isinstance(y.get("ekstre"), dict) else y
        out.append({"vergi": str(x.get("vergituru") or "").strip(), "donem": str(x.get("vergilendirmedonemi") or "").strip(),
                    "tarih": str(x.get("tarih") or "").strip().replace("/", "."), "fis_turu": str(x.get("fisturu") or "").strip(),
                    "tutar": _tutar(x.get("miktar")), "fis_no": str(x.get("fisnumarasi") or "").strip(),
                    "aciklama": str(x.get("aciklama") or "").strip()})
    gun = lambda t: f"{t[6:8]}.{t[4:6]}.{t[:4]}" if re.fullmatch(r"\d{8}", str(t or "")) else ""    # noqa: E731
    return {"bas": gun(d.get("bastarih")), "bit": gun(d.get("bittarih"))}, sorted(out, key=lambda x: (_tarih_anahtari(x["tarih"]), x["fis_no"]))


def mukellef_dosyasi(ivd, vkn, yil, ay, gunluk=lambda m: None, bekle=lambda: None, bugun=None):
    """Dönem (yıl, ay) için Mükellef Dosyası sorguları. Bir sorgunun hatası ötekileri durdurmaz.
    -> [{"sorgu", "kapsam", "durum" (veri|kayit_yok|hata), "mesaj", "kolonlar", "satirlar", "sorgu_zamani"}] (E-Mükellef sorgu sonucu biçimi)"""
    from datetime import date, datetime
    bugun = bugun or date.today()
    bas = _ay_kaydir(yil, ay, -DOSYA_GERI_AY)
    bit_ths = max((yil, ay), (bugun.year, bugun.month))
    sonuclar = []

    def ekle(sorgu, kapsam, kolonlar, f):
        s = {"sorgu": sorgu, "kapsam": kapsam, "durum": "hata", "mesaj": "", "kolonlar": kolonlar, "satirlar": [],
             "sorgu_zamani": f"{datetime.now():%d.%m.%Y %H:%M}"}
        try:
            s["satirlar"], s["mesaj"] = f()
            s["durum"] = "veri" if s["satirlar"] else "kayit_yok"
        except GibHatasi as e:
            s["mesaj"] = str(e)[:300]
            if re.search(r"bulunamad|bulunmamakta|kay[ıi]t\s*yok", s["mesaj"], re.I):   # GİB "kayıt yok"u hata iletisiyle bildiriyor
                s["durum"] = "kayit_yok"
        gunluk(f"GİB: {sorgu} ({kapsam}): " + (f"{len(s['satirlar'])} kayıt" if s["durum"] == "veri" else
                                              "kayıt yok" if s["durum"] == "kayit_yok" else "alınamadı — " + s["mesaj"]))
        sonuclar.append(s)
        bekle()

    ekle("GİB Mükellef Dosyası - Beyannameler", f"{bas[1]:02d}/{bas[0]} – {ay:02d}/{yil} dönemleri", BEYANNAME_KOLONLAR,
         lambda: ([[x["tur"], x["donem"], x["duzeltme"], x["kaynak"]] for x in beyanname_listesi(ivd, vkn, bas, (yil, ay))], ""))
    try:
        daireler = bagli_vd(ivd, vkn)
    except GibHatasi as e:
        daireler = []
        gunluk(f"GİB: bağlı vergi daireleri alınamadı — {e}")
    faal = [x["kod"] for x in daireler if x["faal"]] or [x["kod"] for x in daireler]
    adlar = vergi_adlari(ivd, vkn) if faal else {}
    kod_ad = lambda k: f"{k} - {adlar[k]}" if k in adlar else k                           # noqa: E731
    kapsam_ths = f"{bas[1]:02d}/{bas[0]} – {bit_ths[1]:02d}/{bit_ths[0]}"

    def tahsilatlar():
        satir = []
        for vd in faal:
            satir += [[vd, x["vergi"], x["donem"], x["odeme_tarihi"], x["odenen"], x["gecikme_zammi"], x["tahsilat_fis"], x["tahakkuk_fis"],
                       x["ayrinti"]] for x in tahsilat_listesi(ivd, vkn, vd, bas, bit_ths, bekle)]
        return satir, "" if faal else "bağlı vergi dairesi bulunamadı"

    def ekstreler():
        satir, aralik = [], ""
        for vd in faal:
            a, liste = ekstre_listesi(ivd, vkn, vd)
            aralik = aralik or (f"{a['bas']}–{a['bit']}" if a["bas"] and a["bit"] else "")
            satir += [[vd, kod_ad(x["vergi"]), x["donem"], x["tarih"], x["fis_turu"], x["tutar"], x["fis_no"], x["aciklama"]] for x in liste]
        return satir, " ".join(t for t in (aralik, EKSTRE_NOT) if t)

    ekle("GİB Mükellef Dosyası - Tahsilatlar", kapsam_ths, TAHSILAT_KOLONLAR, tahsilatlar)
    ekle("GİB Mükellef Dosyası - Ekstre", "son bir ay", EKSTRE_KOLONLAR, ekstreler)
    return sonuclar


def _dosya_excel(baslik, sonuclar):
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    wb.remove(wb.active)
    for s in sonuclar:
        ws = wb.create_sheet(str(s["sorgu"]).rsplit(" - ", 1)[-1][:31])
        ws.append([f"{baslik} — {ws.title}"])
        ws["A1"].font = Font(bold=True, size=13)
        ws.append([f"Kaynak: GİB İnternet Vergi Dairesi > Mükellef Dosyası; kapsam: {s['kapsam']}; sorgu zamanı {s['sorgu_zamani']}; "
                   f"{len(s['satirlar'])} kayıt." + (f" {s['mesaj']}" if s.get("mesaj") else "")])
        ws.append([])
        ws.append(s["kolonlar"])
        for h in ws[4]:
            h.font, h.fill, h.alignment = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3864"), Alignment(horizontal="center")
        for r in s["satirlar"]:
            ws.append(r)
        if not s["satirlar"]:
            ws.append(["Kayıt yok." if s["durum"] == "kayit_yok" else "Sorgu yapılamadı."])
        for n, ad in enumerate(s["kolonlar"]):
            en = max([len(str(ad))] + [len(str(r[n])) for r in s["satirlar"] if n < len(r) and r[n] is not None])
            ws.column_dimensions[ws.cell(row=4, column=n + 1).column_letter].width = min(max(en + 2, 10), 60)
            if ad in ("Ödenen", "Gecikme Zammı", "Tutar"):
                for satir in ws.iter_rows(min_row=5, min_col=n + 1, max_col=n + 1):
                    satir[0].number_format = "#,##0.00"
    bellek = io.BytesIO()
    wb.save(bellek)
    return bellek.getvalue()


def dosya_kaydet(sirket_id, yil, ay, sonuclar, gunluk=lambda m: None):
    """Mükellef Dosyası sorgularını firmanın dönem klasörüne yazar: KDV\\YYYY-AA\\01_Kaynaklar\\GIB\\<Firma> <Ay Yıl> GIB Mukellef
    Dosyasi (sorgu gg.aa.yyyy).xlsx + .json. Aynı içerik bugün kayıtlıysa yeniden yazılmaz. -> xlsx yolu (str) | None"""
    import json
    from datetime import datetime
    import ayar
    import cikti
    try:
        liste = (json.loads(ayar.firmalar_json().read_text(encoding="utf-8")) or {}).get("firmalar", [])
    except (OSError, ValueError):
        liste = []
    f = [x for x in liste if isinstance(x, dict) and x.get("klasor") and str(x.get("luca_sirket_id") or "") == str(sirket_id)]
    if len(f) != 1:
        gunluk("GİB: firmanın klasörü firmalar.json'da tek kayıtla bulunamadı; Mükellef Dosyası sorguları dosyaya yazılmadı (sonuçta duruyor).")
        return None
    firma = f[0].get("ad") or f[0]["klasor"]
    hedef = cikti.donem_klasoru(f[0]["klasor"], yil, ay, "01_Kaynaklar", "GIB", gunluk=gunluk)
    hedef.mkdir(parents=True, exist_ok=True)
    donem_adi = f"{cikti.AYLAR[ay - 1]} {yil}"
    ad = cikti.temiz_ad(f"{firma} {donem_adi} GIB Mukellef Dosyasi (sorgu {datetime.now():%d.%m.%Y})")
    oz = lambda liste_: [(s.get("sorgu"), s.get("durum"), s.get("satirlar")) for s in liste_ or []]      # noqa: E731
    for p in cikti._surumler(hedef, ad, ".json"):
        try:
            if oz(json.loads(p.read_text(encoding="utf-8")).get("sonuclar")) == oz(json.loads(json.dumps(sonuclar))) \
                    and p.with_suffix(".xlsx").exists():
                gunluk(f"GİB: aynı Mükellef Dosyası sorguları bugün zaten kayıtlı, yeniden yazılmadı: {p.with_suffix('.xlsx').name}")
                return str(p.with_suffix(".xlsx"))
        except (OSError, ValueError, AttributeError):
            continue
    kok = cikti._bos_ad(hedef, ad, [".json", ".xlsx"])
    veri = {"schema_version": 1, "firma": firma, "donem": donem_adi, "yil": yil, "ay": ay,
            "olusturma": f"{datetime.now():%d.%m.%Y %H:%M:%S}", "kaynak": "GİB İnternet Vergi Dairesi / Mükellef Dosyası", "sonuclar": sonuclar}
    cikti.guvenli_yaz(hedef / f"{kok}.json", json.dumps(veri, ensure_ascii=False, indent=2).encode("utf-8"))
    x = cikti.guvenli_yaz(hedef / f"{kok}.xlsx", _dosya_excel(f"{firma} — {donem_adi}", sonuclar))
    gunluk(f"GİB: Mükellef Dosyası sorguları kaydedildi: {x}")
    return str(x)


_YAPI_JS = """() => ({adres: location.host + location.pathname,
    resim: [...document.querySelectorAll('img')].map(i => i.alt).filter(Boolean).slice(0, 80),
    baglanti: [...document.querySelectorAll('a[href]')].map(a => (a.innerText || '').trim().slice(0, 50) + ' -> ' + a.getAttribute('href').slice(0, 90)).slice(0, 150),
    dugme: [...document.querySelectorAll('button, [role=button], [role=menuitem], [role=tab]')].map(b => ((b.innerText || b.title || b.getAttribute('aria-label') || '').trim()).slice(0, 60)).filter(Boolean).slice(0, 150),
    yazi: [...new Set([...document.querySelectorAll('span, p, h1, h2, h3, h4, h5, h6, li, div')].filter(e => e.children.length === 0)
        .map(e => (e.innerText || '').trim()).filter(t => t && t.length < 70))].slice(0, 300)})"""


# ================================================================ keşif kipi (tek girişle adım adım; portal değişince yolu bulmak için)
_GIZLE = re.compile(r'((?:token|jwt|authorization|sifre|parola|password|userid|dk)["\']?\s*[:=]\s*["\']?)[^"\'&,}\s]{4,}', re.I)
KESIF_BOS_SN = 900                  # bu kadar süre adım gelmezse keşif biter (GİB oturumu kapanır)


def _gizle(metin):
    return _GIZLE.sub(lambda m: m.group(1) + "***", str(metin or ""))


def _gib_sayfalari(ctx):
    return [p for p in ctx.pages if not p.is_closed() and GIB_HOST.search(urlparse(p.url).hostname or "")]


def _hedef(sayfa, adim):
    """Adımdaki hedefi (metin / css / rol+ad, istenirse çerçeve içinde) Playwright konumlayıcısına çevirir."""
    kok = sayfa
    if adim.get("cerceve") is not None:
        kok = sayfa.frames[int(adim["cerceve"])]
    if adim.get("css"):
        k = kok.locator(adim["css"])
    elif adim.get("rol"):
        k = kok.get_by_role(adim["rol"], name=re.compile(adim.get("ad") or ".", re.I))
    else:
        k = kok.get_by_text(re.compile(adim["metin"], re.I) if adim.get("regex") else adim["metin"], exact=bool(adim.get("tam")))
    return k.nth(int(adim.get("n") or 0))


def kesif_dongusu(b, pg, gunluk, iptal, bos_sn=KESIF_BOS_SN, gizli=()):
    """GİB oturumu açıkken iş klasöründeki kesif/adim-*.json dosyalarını sırayla çalıştırır, sonucu kesif/sonuc-<ad>.json'a yazar.
    Yalnız gib.gov.tr sayfalarında çalışır; 'kapat' adımı ya da bos_sn süresince adım gelmemesi döngüyü bitirir.
    Adımlar: sayfalar | sayfa:i | yapi | js(+arg) | tikla | doldur(+deger) | tus | ekran:ad | bekle:sn | git:adres | ag(+desen) |
    yanit:desen | indir (tikla hedefiyle) | kapat. Hedef: metin (regex/tam) | css | rol+ad; n: kaçıncı eşleşme; cerceve: çerçeve sırası."""
    import json
    kl = Path(b.klasor) / "kesif"
    kl.mkdir(exist_ok=True)
    ag, yanitlar, durum = [], [], {"pg": pg}

    def yanit(r):
        try:
            q = r.request
            if q.resource_type not in ("xhr", "fetch", "document") or not GIB_HOST.search(urlparse(r.url).hostname or ""):
                return
            try:
                govde = q.post_data or ""
            except Exception:
                govde = ""
            kayit = {"zaman": time.strftime("%H:%M:%S"), "yontem": q.method, "adres": _gizle(r.url)[:300], "kod": r.status,
                     "govde": _gizle(govde)[:600]}
            ag.append(kayit)
            del ag[:-400]
            yanitlar.append((kayit, r))
            del yanitlar[:-60]
        except Exception:
            pass

    def bagla(p):
        try:
            p.on("response", yanit)
        except Exception:
            pass
    for p in b.ctx.pages:
        bagla(p)
    b.ctx.on("page", bagla)

    def calistir(adim):
        s = durum["pg"]
        if "sayfalar" in adim:
            return [{"i": i, "adres": _gizle(p.url)[:200], "baslik": p.title()[:80], "cerceve": len(p.frames), "etkin": p is s}
                    for i, p in enumerate(_gib_sayfalari(b.ctx))]
        if "sayfa" in adim:
            durum["pg"] = _gib_sayfalari(b.ctx)[int(adim["sayfa"])]
            return {"adres": _gizle(durum["pg"].url)[:200]}
        if "yapi" in adim:
            kok = s.frames[int(adim["cerceve"])] if adim.get("cerceve") is not None else s
            return kok.evaluate(_YAPI_JS)
        if "js" in adim:
            kok = s.frames[int(adim["cerceve"])] if adim.get("cerceve") is not None else s
            return kok.evaluate(adim["js"], adim.get("arg")) if "arg" in adim else kok.evaluate(adim["js"])
        if "git" in adim:
            u = urlparse(adim["git"])
            if u.scheme != "https" or not GIB_HOST.search(u.hostname or ""):
                raise GibHatasi("keşifte yalnız https://…gib.gov.tr adreslerine gidilir")
            s.goto(adim["git"], timeout=60_000)
            return {"adres": _gizle(s.url)[:200]}
        if "indir" in adim:
            with s.expect_download(timeout=int(adim.get("sure") or 60) * 1000) as d:
                _hedef(s, adim).click(timeout=15_000)
            hedef = kl / re.sub(r"[^0-9A-Za-z_.-]", "_", d.value.suggested_filename or "indirilen")[:80]
            d.value.save_as(str(hedef))
            return {"dosya": str(hedef), "boyut": hedef.stat().st_size}
        if "tikla" in adim:
            _hedef(s, adim).click(timeout=int(adim.get("sure") or 15) * 1000, force=bool(adim.get("zorla")))
            return {"tiklandi": True, "sayfa_sayisi": len(_gib_sayfalari(b.ctx))}
        if "doldur" in adim:
            _hedef(s, adim).fill(str(adim.get("deger") or ""), timeout=10_000)
            return {"dolduruldu": True}
        if "tus" in adim:
            s.keyboard.press(adim["tus"])
            return {"tus": adim["tus"]}
        if "ekran" in adim:
            yol = kl / (re.sub(r"[^0-9A-Za-z_-]", "_", str(adim["ekran"]))[:40] + ".png")
            s.screenshot(path=str(yol), full_page=bool(adim.get("tam_sayfa")), timeout=30_000)
            return {"ekran": str(yol)}
        if "bekle" in adim:
            time.sleep(min(float(adim["bekle"]), 30))
            return {"beklendi": adim["bekle"]}
        if "ag" in adim:
            d = re.compile(adim.get("desen") or ".", re.I)
            return [a for a in ag if d.search(a["adres"]) or d.search(a["govde"])][-int(adim.get("son") or 40):]
        if "yanit" in adim:
            d = re.compile(adim["yanit"], re.I)
            for kayit, r in reversed(yanitlar):
                if d.search(kayit["adres"]) or d.search(kayit["govde"]):
                    try:
                        metin = r.text()
                    except Exception as e:
                        metin = f"(gövde okunamadı: {type(e).__name__})"
                    return {**kayit, "uzunluk": len(metin), "metin": _gizle(metin)[int(adim.get("bas") or 0):][:int(adim.get("en") or 20000)]}
            return {"bulunamadi": adim["yanit"]}
        raise GibHatasi("bilinmeyen keşif adımı: " + ", ".join(adim)[:80])

    (kl / "HAZIR").write_text(time.strftime("%H:%M:%S"), encoding="utf-8")
    gunluk("GİB: keşif kipi açık (adım bekleniyor).")
    son, canli = time.time() + bos_sn, time.time()
    try:
        while time.time() < son and not iptal():
            for yol in sorted(kl.glob("adim-*.json")):
                ad, adim = yol.stem[5:], {}
                try:
                    adim = json.loads(yol.read_text(encoding="utf-8"))
                    if not isinstance(adim, dict):
                        raise GibHatasi("adım bir JSON nesnesi olmalı")
                    sonuc = {"durum": "kapatiliyor"} if "kapat" in adim else calistir(adim)
                except Exception as e:
                    sonuc = {"hata": f"{type(e).__name__}: {str(e).splitlines()[0][:400] if str(e) else ''}"}
                try:
                    yol.unlink()
                except OSError:
                    pass
                try:
                    metin = json.dumps(sonuc, ensure_ascii=False, indent=1, default=str)
                except (TypeError, ValueError):
                    metin = json.dumps(str(sonuc), ensure_ascii=False)
                metin = _gizle(metin) if "yanit" not in adim else metin
                for g in gizli:                     # kullanıcı kodu / şifre sayfada ya da istek gövdesinde geçse de dosyaya girmez
                    if g and len(str(g)) >= 4:
                        metin = metin.replace(str(g), "***")
                (kl / f"sonuc-{ad}.json").write_text(metin, encoding="utf-8")
                son = time.time() + bos_sn
                if isinstance(adim, dict) and "kapat" in adim:
                    return {"durum": "kesif_bitti"}
            if time.time() - canli > 240:           # keşif uzarsa işçinin Luca oturumu zaman aşımına düşmesin
                canli = time.time()
                try:
                    import luca
                    luca.oturum_yenile(b.pg)
                except Exception:
                    pass
            time.sleep(0.3)
        return {"durum": "kesif_bitti", "neden": "iptal" if iptal() else f"{bos_sn} sn adım gelmedi"}
    finally:
        try:
            b.ctx.remove_listener("page", bagla)
        except Exception:
            pass
        for p in b.ctx.pages:
            try:
                p.remove_listener("response", yanit)
            except Exception:
                pass
        try:
            (kl / "HAZIR").unlink()
        except OSError:
            pass


def gcb(b, istek):
    """luca_islem 'gcb' işlemi. b: luca_islem.Baglam (b.ctx, b.pg, b.sirket_id, b.gunluk, b._iptal). Sonuçta giriş bilgisi yoktur.
    Akış: Luca'dan GİB bilgisi -> Dijital VD girişi (kodu kullanıcı yazar) -> İnternet Vergi Dairesi -> Mükellef Dosyası GÇB sorgusu
    (kapanış tarihi = istenen ay) -> firma klasörüne kayıt -> GİB oturumu kapatılır."""
    import calendar
    from datetime import date
    ay, yil = int(istek["ay"]), int(istek["yil"])
    bas, bit = date(yil, ay, 1), date(yil, ay, calendar.monthrange(yil, ay)[1])
    etiket = f"{istek.get('firma_ad') or 'firma'} — GİB doğrulama kodu"
    bilgi = luca_gib_bilgisi(b.pg, b.sirket_id, istek.get("vkn"), b.gunluk)
    if istek.get("yalniz_bilgi"):                   # sınama: bilgi okunabiliyor mu (değer dönmez)
        return {"durum": "bilgi_var", "mesaj": "Luca'da firmanın GİB kullanıcı kodu ve şifresi kayıtlı."}
    iptal = getattr(b, "_iptal", lambda: False)
    gizli = (bilgi["kullanici"], bilgi["sifre"])    # yalnız keşif çıktısından silmek için bellekte tutulur
    try:
        pg = giris(b.ctx, bilgi, etiket, b.gunluk, iptal)
        bilgi = None
        if isinstance(istek.get("param"), dict) and istek["param"].get("kesif"):
            if istek["param"].get("intvrg"):       # keşif İnternet Vergi Dairesi'nde başlasın (geçiş tek kez, programca yapılır)
                pg = intvrg_ac(b.ctx, pg, b.gunluk, iptal)
            return kesif_dongusu(b, pg, b.gunluk, iptal, gizli=gizli)
        ivd = intvrg_ac(b.ctx, pg, b.gunluk, iptal)
        for deneme in range(1, GCB_DENEME + 1):     # sayfa açılır açılmaz giden sorgu "oturum zamanaşımı" dönebiliyor (22.12.2026)
            try:
                satirlar = gcb_listesi(ivd, istek.get("vkn"), bas, bit)
                break
            except GibHatasi as e:
                if deneme == GCB_DENEME or iptal() or not re.search(r"zaman\s*aşımı|oturum düşmüş", str(e), re.I):
                    try:                            # tanı: sayfa ne gösteriyor (giriş formu mu, menü mü) — değer içermez
                        b.gunluk("GİB: İnternet VD sayfası: " + _gizle(" / ".join(ivd.evaluate(
                            "() => (document.body.innerText || '').split('\\n').map(t => t.trim()).filter(Boolean).slice(0, 6)")))[:200])
                    except Exception:
                        pass
                    raise
                b.gunluk(f"GİB: İnternet Vergi Dairesi oturumu henüz hazır değil; {GCB_ARA_SN} sn sonra yeniden sorgulanacak ({deneme}/{GCB_DENEME}).")
                _olay_bekle(b.ctx, GCB_ARA_SN * 1000)
        aralik = f"{bas:%d.%m.%Y}–{bit:%d.%m.%Y}"
        b.gunluk(f"GİB: kapanış tarihi {aralik} aralığında {len(satirlar)} gümrük çıkış beyannamesi.")
        try:
            dosya = gcb_kaydet(b.sirket_id, yil, ay, bas, bit, satirlar, b.gunluk)
        except (OSError, ValueError) as e:          # klasör yok / yazılamadı: liste yine sonuçta döner
            dosya = None
            b.gunluk(f"GİB: GÇB listesi dosyaya yazılamadı ({type(e).__name__}: {e}); liste sonuçta duruyor.")
        sonuc = {"durum": "veri" if satirlar else "kayit_yok", "donem": aralik, "adet": len(satirlar), "kolonlar": GCB_KOLONLAR,
                 "satirlar": [[x["tescil_no"], x["gumruk"], x["kapanis_tarihi"]] for x in satirlar], "dosya": dosya, "not": GCB_NOT}
        if isinstance(istek.get("param"), dict) and istek["param"].get("dosya"):      # aynı girişle Beyannameler, Tahsilat, Ekstre
            sorgular = mukellef_dosyasi(ivd, istek.get("vkn"), yil, ay, b.gunluk, lambda: _olay_bekle(b.ctx, DOSYA_ARA_MS))
            try:
                dosya2 = dosya_kaydet(b.sirket_id, yil, ay, sorgular, b.gunluk)
            except (OSError, ValueError) as e:
                dosya2 = None
                b.gunluk(f"GİB: Mükellef Dosyası sorguları dosyaya yazılamadı ({type(e).__name__}: {e}); sonuçta duruyor.")
            sonuc["mukellef_dosyasi"] = {"dosya": dosya2, "sonuclar": sorgular}
        return sonuc
    finally:
        cikis(b.ctx, b.gunluk)


# ================================================================ doğrulama kodu penceresi (ayrı süreç)
def _kod_penceresi(png_yolu, baslik, sure_sn):
    import base64
    import tkinter as tk
    kok = tk.Tk()
    kok.title("GİB doğrulama kodu")
    kok.attributes("-topmost", True)
    kok.resizable(False, False)
    tk.Label(kok, text=baslik, font=("Segoe UI", 10, "bold"), wraplength=340).pack(padx=16, pady=(14, 4))
    tk.Label(kok, text="GİB Dijital Vergi Dairesi girişi için resimdeki kodu yazın.\n(Program kodu kendisi çözmez.)",
             font=("Segoe UI", 9), justify="center").pack(padx=16)
    resim = tk.PhotoImage(data=base64.b64encode(Path(png_yolu).read_bytes())).zoom(2)
    tk.Label(kok, image=resim, borderwidth=1, relief="solid").pack(pady=10)
    v = tk.StringVar()
    giris_ = tk.Entry(kok, textvariable=v, font=("Consolas", 16), width=10, justify="center")
    giris_.pack()
    sonuc = {"c": "VAZGEC"}

    def bitir(c):
        sonuc["c"] = c
        kok.destroy()
    cer = tk.Frame(kok)
    cer.pack(pady=12)
    tk.Button(cer, text="Gönder", width=10, command=lambda: bitir("KOD:" + v.get().strip()) if v.get().strip() else None).pack(side="left", padx=4)
    tk.Button(cer, text="Resmi yenile", width=12, command=lambda: bitir("YENILE")).pack(side="left", padx=4)
    tk.Button(cer, text="Vazgeç", width=10, command=lambda: bitir("VAZGEC")).pack(side="left", padx=4)
    giris_.bind("<Return>", lambda e: bitir("KOD:" + v.get().strip()) if v.get().strip() else None)
    kok.bind("<Escape>", lambda e: bitir("VAZGEC"))
    kok.after(int(sure_sn) * 1000, lambda: bitir("VAZGEC"))
    kok.update_idletasks()
    kok.geometry(f"+{(kok.winfo_screenwidth() - kok.winfo_width()) // 2}+{(kok.winfo_screenheight() - kok.winfo_height()) // 3}")
    giris_.focus_force()
    kok.mainloop()
    sys.stdout.write(sonuc["c"])
    sys.stdout.flush()


if __name__ == "__main__":
    if len(sys.argv) >= 5 and sys.argv[1] == "--kod-penceresi":
        _kod_penceresi(sys.argv[2], sys.argv[3], sys.argv[4])

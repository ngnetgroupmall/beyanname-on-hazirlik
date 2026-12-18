"""Beyanname Ön Hazırlık — GitHub'dan otomatik güncelleme (yalnız taşınabilir pakette çalışır; yalnız standart kitaplık).

Depo (herkese açık) = program dosyaları. Kökünde surum.json bulunur (surum_yaz.py üretir):
    {"surum": "2026.11.20.1", "paket_en_az": 1, "dosyalar": {"onhazirlik.py": "<sha256>", ...}}

Açılışta baslat.pyw şu sırayla çağırır:  kilit_al() -> baslangic() -> (gerekirse süreç yeniden başlar) -> program -> onayla()
  1. Günlük dosyası duruyorsa:
       - "uygulaniyor": dosyalar yerine konurken kesilmiş -> eski dosyalar geri yüklenir, o sürüm atlanır;
       - "denemede", ilk kez görülüyor: güncellemenin hemen ardından yeniden başlayan süreçtir (yeni sürümün ilk açılışı) ->
         günlüğe "açılış denendi" işareti konur, geri ALINMAZ, program açılır (20.11.2026 düzeltmesi: önceden burada geri alınıyordu
         ve güncelleme hiç tutmuyordu);
       - "denemede", işaret zaten var: yeni sürüm önceki açılışta onaylanamadı (açılamadı) -> geri alınır, o sürüm atlanır.
  2. Depodaki surum.json okunur (kısa zaman aşımı; çevrimdışıysa sessizce geçilir). Sürüm yereldekinden büyükse sha256'sı farklı
     dosyalar program klasöründeki _yeni\\ altına indirilir; sha256 ve sözdizimi doğrulanır. Hepsi tamamsa eskiler _onceki\\ altına
     yedeklenir, yeniler yerine konur, günlük "denemede" olarak kalır.
  3. Program açılıp penceresi kurulunca onayla() günlüğü siler. Açılamazsa baslat.pyw geri_al() ile eski sürüme döner.
  4. Geri alma dosya dosya doğrulanır (sha256). Bir dosya geri konamazsa (kilitli dosya, dolu disk…) günlük SİLİNMEZ, sürüm
     "atlanan" diye işaretlenmez, günlüğe "geri_deneme" sayacı yazılır ve süreç yeniden BAŞLATILMAZ (döngü olmasın). Sonraki
     açılışta bir kez daha denenir; GERI_SINIR denemeden sonra geri alma bırakılır: kullanıcıya "paketi yeniden kurun" uyarısı
     gösterilir ve depodaki sürümle (dosya özetlerine bakarak) onarım denenir. Dosyalar yeniden tutarlı olunca (onarım, paketin
     yeniden kurulması) günlük kendiliğinden kapanır.
Güncelleme denetiminin sonucu sessiz kalmaz: baslangic() "mesaj"a kısa bir satır koyar (program günlük panelinde görünür) ve
%LOCALAPPDATA%\\KdvOnHazirlik\\guncelleme_gunlugu.txt dosyasına tarihli bir satır yazar (ağ hatası / depo yanıtı / bozuk sürüm
dosyası / özet uyuşmazlığı / sözdizimi / disk ayrı ayrı).
Paketin kendisi (Python, kitaplıklar) güncellenmez: surum.json'daki paket_en_az yereldeki paket numarasından (calisma\\paket.json)
büyükse güncelleme uygulanmaz, kullanıcıya yeni paketi indirmesi söylenir.

Geliştirme bilgisayarında (calisma\\paket.json yok) hiçbir şey yapmaz.
"""
import hashlib
import json
import os
import re
import shutil
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
try:
    import sistem
except Exception:                            # yarım kalan güncelleme: sistem.py henüz yok/bozuk; geri alma yine çalışabilmeli
    sistem = None

DEPO = "ngnetgroupmall/beyanname-on-hazirlik"                                    # GitHub deposu: "kullanici/depo" (boşsa güncelleme denetlenmez)
DAL = "main"
# kurulum paketi (zip) deponun ayrı "paket" dalında durur; yeni paket gerektiğinde kullanıcıya bu adres verilir
PAKET_ADRESI = f"https://github.com/{DEPO}/raw/paket/Beyanname-On-Hazirlik.zip"
KLASOR = Path(__file__).resolve().parent
VERI = sistem.veri_klasoru() if sistem else Path(os.environ.get("KDV_VERI_KLASORU") or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "KdvOnHazirlik")
PAKET = KLASOR.parent / "paket.json"         # yalnız taşınabilir pakette bulunur; güncellemeyle DEĞİŞMEZ
MANIFEST = KLASOR / "surum.json"
GUNLUK = KLASOR / "guncelleme_gunlugu.json"  # varsa: güncelleme yarım kaldı ya da yeni sürüm henüz açılıp onaylanmadı
YENI, ONCEKI = KLASOR / "_yeni", KLASOR / "_onceki"      # program klasörünün içinde: os.replace aynı diskte kalsın
ATLANAN = VERI / "atlanan_surum.txt"
DOSYA_ADI = re.compile(r"[A-Za-z0-9_]+\.pyw?")
SURUM_KALIBI = re.compile(r"\d+(\.\d+){1,5}")
ZAMAN_ASIMI = 6                              # saniye (surum.json); dosya indirmede 30
EN_BUYUK = 5_000_000                         # tek dosya için üst sınır (bayt)
GERI_SINIR = 2                               # geri alma en çok bu kadar açılışta denenir; sonra güvenli durulur (yeniden başlatma yok)
OLAY_ADI = "guncelleme_gunlugu.txt"          # VERI altında: güncelleme olaylarının tarihli satırları (son OLAY_SATIR satır)
OLAY_SATIR = 200


class _Sorun(Exception):
    """Güncelleme denetiminde adı konmuş sorun: kod (baslangic()'in "durum" alanı) + kullanıcıya gösterilecek kısa metin."""
    def __init__(self, kod, metin):
        super().__init__(metin)
        self.kod, self.metin = kod, metin


def kilit_al():
    """Programın ikinci kopyasını engeller (aynı Chrome profili iki kez açılamaz; güncelleme de tek kopyada yapılır).
    Kilit dosyasını döner (süreç boyunca açık tutulur); başka kopya açıksa None."""
    VERI.mkdir(parents=True, exist_ok=True)
    f = open(VERI / "program.lock", "a+")
    try:
        if sistem:
            sistem.dosya_kilidi(f)
        else:                                       # yalnız yarım güncellemede (taşınabilir paket Windows'tadır)
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.close()
        return None
    return f


def paket_mi():
    return PAKET.is_file()


def _oku(yol):
    try:
        d = json.loads(Path(yol).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _yaz(yol, veri):
    yol = Path(yol)
    gecici = yol.with_name(yol.name + ".tmp")
    gecici.write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(gecici, yol)


def surum_sayi(s):
    """'2026.11.20.2' -> (2026, 11, 20, 2); geçersizse ()."""
    s = str(s or "")
    return tuple(int(x) for x in s.split(".")) if SURUM_KALIBI.fullmatch(s) else ()


def yerel_surum():
    return str(_oku(MANIFEST).get("surum") or "")


def paket_no():
    try:
        return int(_oku(PAKET).get("paket") or 0)
    except (TypeError, ValueError):
        return 0


def _sha(yol):
    try:
        return hashlib.sha256(Path(yol).read_bytes()).hexdigest()
    except OSError:
        return ""


def _manifest_gecerli(m):
    d = m.get("dosyalar")
    return (bool(surum_sayi(m.get("surum"))) and isinstance(d, dict) and bool(d)
            and all(isinstance(a, str) and DOSYA_ADI.fullmatch(a) and isinstance(h, str) and re.fullmatch(r"[0-9a-f]{64}", h)
                    for a, h in d.items())
            and isinstance(m.get("paket_en_az", 1), int))


def _indir(ad, zaman_asimi):
    adres = f"https://raw.githubusercontent.com/{DEPO}/{DAL}/{ad}"
    istek = urllib.request.Request(adres, headers={"User-Agent": "beyanname-on-hazirlik", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(istek, timeout=zaman_asimi) as r:
        veri = r.read(EN_BUYUK + 1)
    if len(veri) > EN_BUYUK:
        raise ValueError(f"{ad}: beklenenden büyük")
    return veri


def _cek(ad, zaman_asimi):
    """_indir + hatanın türü: depo yanıtı (404…) ile ağ hatası ayrılır -> _Sorun."""
    try:
        return _indir(ad, zaman_asimi)
    except urllib.error.HTTPError as e:
        neden = "depoda yok" if e.code == 404 else "depo hata yanıtı verdi"
        raise _Sorun("sunucu", f"{ad} alınamadı: {neden} (HTTP {e.code})") from None
    except ValueError as e:
        raise _Sorun("bozuk_dosya", str(e)) from None
    except Exception as e:                          # URLError, zaman aşımı, bağlantı kopması…
        raise _Sorun("ag", f"internete ya da GitHub'a ulaşılamadı ({ad}: {type(e).__name__})") from None


def _temizle(klasor):
    shutil.rmtree(klasor, ignore_errors=True)


def _sayi(x):
    try:
        return max(0, int(x or 0))
    except (TypeError, ValueError):
        return 0


def _olay(metin):
    """Güncelleme olayını VERI\\guncelleme_gunlugu.txt dosyasına tarihli tek satır olarak ekler. Hiç hata yükseltmez."""
    try:
        VERI.mkdir(parents=True, exist_ok=True)
        yol = VERI / OLAY_ADI
        try:
            satirlar = yol.read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError):
            satirlar = []
        satirlar.append(f"{datetime.now():%d.%m.%Y %H:%M:%S}  {' '.join(str(metin).split())}")
        yol.write_text("\n".join(satirlar[-OLAY_SATIR:]) + "\n", encoding="utf-8")
    except Exception:
        pass


def _tutarli():
    """Program dosyaları yereldeki surum.json'un özetleriyle birebir aynı mı (karışık sürüm yok)."""
    m = _oku(MANIFEST)
    return _manifest_gecerli(m) and all(_sha(KLASOR / ad) == h for ad, h in m["dosyalar"].items())


def bekleyen_var():
    return GUNLUK.is_file()


def _eski_ozetler(g):
    """Geri dönülecek (eski) sürümün dosya özetleri (ad -> sha256): yedekteki surum.json; o yoksa ve yereldeki surum.json henüz
    yeni sürüme geçmemişse o. Günlükte 'eski' sürüm yazılıysa sürüm dosyası onunla aynı olmalıdır. Bulunamazsa {}."""
    yeni, eski = str(g.get("yeni") or ""), str(g.get("eski") or "")
    for yol in (ONCEKI / "surum.json", MANIFEST):
        m = _oku(yol)
        if not _manifest_gecerli(m) or (eski and m["surum"] != eski) or (yol == MANIFEST and m["surum"] == yeni):
            continue
        return m["dosyalar"]
    return {}


def _geri_yukle(g):
    """Günlükteki güncellemenin dosyalarını yedekten yerine koyar; yeni eklenenleri siler.
    Her dosya sha256 ile doğrulanır -> geri yüklenemeyen dosya adları (boş liste: geri alma tam).
    Yedeği OLMAYAN değişen dosya "zaten eski hâlinde" varsayılmaz: eski sürümün sürüm dosyasındaki özetle doğrulanır; özeti
    tutmuyorsa ya da doğrulanamıyorsa (eski sürüm dosyası da yok) geri yüklenemeyenler arasına girer (yedek klasörü silinmişse
    karışık sürüm 'geri alındı' sayılmasın)."""
    eklenen, degisen = g.get("eklenen"), g.get("degisen")
    yeni_surum, eski_surum = str(g.get("yeni") or ""), str(g.get("eski") or "")
    eski_ozet = None                                # gerekince okunur
    kalan = []
    for ad in (degisen if isinstance(degisen, list) else []) + ["surum.json"]:
        if not isinstance(ad, str) or not (DOSYA_ADI.fullmatch(ad) or ad == "surum.json"):
            continue
        yedek = ONCEKI / ad
        if not yedek.is_file():                 # yedek yok: dosya eski hâlinde mi, eski sürümün özetleriyle doğrulanır
            if ad == "surum.json":              # sürüm dosyası yeni sürüme geçmiş ve yedeği yoksa eski hâline konamaz
                if yeni_surum and yeni_surum != eski_surum and yerel_surum() == yeni_surum:
                    kalan.append(ad)
                continue
            if eski_ozet is None:
                eski_ozet = _eski_ozetler(g)
            if not eski_ozet.get(ad) or _sha(KLASOR / ad) != eski_ozet[ad]:
                kalan.append(ad)
            continue
        ozet = _sha(yedek)
        if ozet and _sha(KLASOR / ad) == ozet:  # zaten eski hâlinde (ör. önceki denemede geri konmuştu)
            continue
        try:
            shutil.copy2(yedek, KLASOR / (ad + ".geri"))
            os.replace(KLASOR / (ad + ".geri"), KLASOR / ad)
        except OSError:
            pass
        if not ozet or _sha(KLASOR / ad) != ozet:
            kalan.append(ad)
            try:
                (KLASOR / (ad + ".geri")).unlink()
            except OSError:
                pass
    # eklenenler EN SON silinir: arada kesilirse henüz geri konmamış yeni dosyalar (ör. baslat.pyw) bunları içe aktarabilsin.
    # Geri yüklenemeyen dosya kaldıysa silinmez (o dosya yeni modülü kullanıyor olabilir).
    for ad in eklenen if isinstance(eklenen, list) and not kalan else []:
        if isinstance(ad, str) and DOSYA_ADI.fullmatch(ad):
            try:
                (KLASOR / ad).unlink()              # silinemezse sorun sayılmaz: eski sürüm bu dosyayı kullanmaz
            except OSError:
                pass
    return kalan


def geri_al():
    """Günlükteki güncellemeyi geri alır: yedekteki dosyalar yerine konur, yeni eklenenler silinir, sürüm 'atlanan' diye işaretlenir.
    Geri alınan sürümü (metin) döner; günlük yoksa None.
    Geri yükleme doğrulanamazsa (bir dosya yerine konamadı) None döner: günlük KORUNUR ("geri_deneme" sayacı, "geri_hata" dosya
    listesi yazılır), sürüm 'atlanan' diye İŞARETLENMEZ; çağıran yeniden başlatmaz. GERI_SINIR denemeden sonra artık denemez
    (baslangic() güvenli durur ve onarımı dener)."""
    if not GUNLUK.is_file():
        return None
    g = _oku(GUNLUK)
    yeni = str(g.get("yeni") or "")
    deneme, onarilan = _sayi(g.get("geri_deneme")), bool(g.get("onarilan"))
    if deneme >= GERI_SINIR:
        return None
    kalan = _geri_yukle(g)
    if kalan or onarilan:
        # onarilan: karışık sürümün üstüne konan onarım sürümü de açılamadı; yedek karışık sürümdü, "geri alındı" sayılamaz.
        # atla: bu bilgisayarda açılamadığı görülen sürüm (onarım bununla yeniden denenmez); yarım kalan uygulamada boş kalır.
        atla = yeni if g.get("durum") == "denemede" else str(g.get("atla") or "")
        deneme = GERI_SINIR if onarilan else deneme + 1
        kayit = {k: v for k, v in g.items() if k != "onarilan"}
        kayit.update(geri_deneme=deneme, geri_hata=kalan, atla=atla)
        try:
            _yaz(GUNLUK, kayit)
        except OSError:
            pass                                    # yazılamadıysa eski günlük yerinde durur (silinmez)
        _olay(f"Güncelleme {yeni or '?'} geri alınamadı (deneme {deneme}/{GERI_SINIR})"
              + (f"; geri yüklenemeyen: {', '.join(kalan)}" if kalan else "; onarım sürümü açılamadı"))
        return None
    try:
        VERI.mkdir(parents=True, exist_ok=True)
        ATLANAN.write_text(yeni, encoding="utf-8")
    except OSError:
        pass
    try:
        GUNLUK.unlink()
    except OSError:
        pass
    _temizle(YENI)
    _olay(f"Güncelleme {yeni or '?'} geri alındı; önceki sürüme dönüldü.")
    return yeni or "?"


def onayla():
    """Yeni sürüm açıldı: günlük silinir (yedek bir sonraki güncellemeye kadar kalır).
    Geri alınamamış güncellemenin günlüğü silinmez (program karışık sürümle açılmış olabilir; kurtarma kaydı kalmalı)."""
    if _sayi(_oku(GUNLUK).get("geri_deneme")):
        return
    try:
        GUNLUK.unlink()
    except OSError:
        pass


def _uygula(uzak, veriler, ek=None):
    """veriler: ad -> bayt (doğrulanmış). Yedekle, yerine koy, sürümü yaz. Hata olursa geri alır ve yükseltir.
    ek: günlüğe eklenecek alanlar (onarımda: onarilan, atla)."""
    ek = dict(ek or {})
    _temizle(YENI)
    _temizle(ONCEKI)
    YENI.mkdir()
    ONCEKI.mkdir()
    for ad, veri in veriler.items():
        (YENI / ad).write_bytes(veri)
    degisen = [ad for ad in veriler if (KLASOR / ad).is_file()]
    eklenen = [ad for ad in veriler if ad not in degisen]
    for ad in degisen:
        shutil.copy2(KLASOR / ad, ONCEKI / ad)
    if MANIFEST.is_file():
        shutil.copy2(MANIFEST, ONCEKI / "surum.json")
    _yaz(GUNLUK, {"durum": "uygulaniyor", "eski": yerel_surum(), "yeni": uzak["surum"], "degisen": degisen, "eklenen": eklenen, **ek})
    try:
        # önce yeni eklenen modüller, en son güncelleyici ve başlatıcı: arada kesilirse başlatıcı eksik modüle takılmasın
        for ad in sorted(veriler, key=lambda a: (a in degisen, a in ("guncelle.py", "baslat.pyw"), a)):
            os.replace(YENI / ad, KLASOR / ad)
        _yaz(MANIFEST, uzak)
        _yaz(GUNLUK, {"durum": "denemede", "eski": _oku(ONCEKI / "surum.json").get("surum", ""), "yeni": uzak["surum"],
                      "degisen": degisen, "eklenen": eklenen, **ek})
    except Exception:
        geri_al()
        raise
    _temizle(YENI)


def _geri_uyarisi(g, sinirda):
    yeni, kalan = str(g.get("yeni") or "?"), [str(a) for a in (g.get("geri_hata") or [])][:8]
    metin = (f"Güncelleme ({yeni}) tamamlanamadı ve önceki sürüme de dönülemedi"
             + (f" (geri yüklenemeyen: {', '.join(kalan)})" if kalan else "") + ". Program dosyaları karışık sürümde olabilir. ")
    if sinirda:
        return metin + ("Bu kurulumla çalışmayın: kurulum paketini yeniden indirip klasörü yenisiyle değiştirin "
                        f"(ayarlarınız kalır): {PAKET_ADRESI}")
    return metin + ("Programı kapatıp yeniden açın (geri alma bir kez daha denenir); sorun sürerse kurulum paketini yeniden "
                    f"indirin: {PAKET_ADRESI}")


def baslangic():
    """Açılış denetimi. Hiç hata yükseltmez. Dönen sözlük:
        {"yeniden": bool   -> dosyalar değişti; süreç yeniden başlatılmalı,
         "mesaj": str      -> program günlüğüne yazılacak bilgi (boş olabilir),
         "uyari": str      -> kullanıcıya gösterilecek uyarı (yeni paket gerekli, güncelleme geri alınamadı…; boş olabilir),
         "durum": str      -> sonucun kısa kodu: "" (yapılacak iş yok) | guncellendi | onarildi | geri_alindi | geri_alinamadi |
                              paket_gerekli | ag | sunucu | bozuk_manifest | bozuk_dosya | ozet | sozdizimi | disk | bilinmeyen}"""
    s = {"yeniden": False, "mesaj": "", "uyari": "", "durum": ""}
    onarim = None                                   # dolu: geri alınamamış güncellemenin günlüğü (güvenli duruldu; onarım denenir)
    hedef = ""
    try:
        if not paket_mi():
            return s
        if bekleyen_var():
            g = _oku(GUNLUK)
            deneme = _sayi(g.get("geri_deneme"))
            if deneme >= GERI_SINIR and _tutarli():
                # geri alma bırakılmıştı ama dosyalar sürüm dosyasıyla tutarlı (paket yeniden kuruldu ya da hiçbir dosya geri
                # konamadığı için kurulum bütünüyle yeni sürümde kaldı): karışık sürüm yok, kayıt kapanır, olağan denetim sürer
                try:
                    GUNLUK.unlink()
                except OSError:
                    pass
                _temizle(YENI)
                _olay(f"Geri alınamayan güncelleme ({g.get('yeni') or '?'}) kaydı kapatıldı: program dosyaları tutarlı.")
            elif g.get("durum") == "denemede" and not g.get("acilis_denendi") and not deneme:
                # güncellemenin hemen ardından yeniden başlayan süreç: yeni sürüm şimdi açılır (onayla() günlüğü siler).
                # Bu açılışta başka güncelleme denetlenmez (yedek klasörü korunmalı).
                try:
                    _yaz(GUNLUK, dict(g, acilis_denendi=True))
                except OSError:
                    pass
                return s
            else:
                if deneme < GERI_SINIR:
                    geri = geri_al()                # yarım kalan uygulama ya da açılamayan yeni sürüm
                    if geri is not None:
                        s.update(yeniden=True, durum="geri_alindi",
                                 mesaj=f"Güncelleme ({geri}) tamamlanamadı; önceki sürüme dönüldü.")
                        return s
                    if not bekleyen_var():
                        return s
                    g = _oku(GUNLUK)
                    deneme = _sayi(g.get("geri_deneme"))
                # geri alınamadı: süreç yeniden BAŞLATILMAZ (her açılışta geri al + yeniden başlat döngüsü olmasın)
                sinirda = deneme >= GERI_SINIR
                s.update(durum="geri_alinamadi", uyari=_geri_uyarisi(g, sinirda),
                         mesaj=f"UYARI: Güncelleme ({g.get('yeni') or '?'}) geri alınamadı (deneme {deneme}/{GERI_SINIR}).")
                if not sinirda:
                    return s
                onarim = g                          # güvenli dur; depodaki sürümle onarılabiliyorsa onar
        if not DEPO:
            return s
        try:
            uzak = json.loads(_cek("surum.json", ZAMAN_ASIMI).decode("utf-8"))
        except ValueError:
            raise _Sorun("bozuk_manifest", "depodaki sürüm dosyası (surum.json) okunamadı") from None
        if not isinstance(uzak, dict) or not _manifest_gecerli(uzak):
            raise _Sorun("bozuk_manifest", "depodaki sürüm dosyası (surum.json) geçersiz")
        yerel = yerel_surum()
        hedef = uzak["surum"]
        if onarim is None:
            if surum_sayi(hedef) <= surum_sayi(yerel):
                return s
        else:
            atla = str(onarim.get("atla") or "")    # bu bilgisayarda açılamadığı görülen sürümle onarılmaz
            if surum_sayi(hedef) < surum_sayi(yerel) or (atla and surum_sayi(hedef) <= surum_sayi(atla)):
                return s
        try:
            if ATLANAN.read_text(encoding="utf-8").strip() == hedef:
                return s                            # bu sürüm bu bilgisayarda açılamamıştı; bir sonrakini bekle
        except OSError:
            pass
        if int(uzak.get("paket_en_az", 1)) > paket_no():
            if onarim is None:
                s["durum"] = "paket_gerekli"
                s["uyari"] = (f"Programın yeni sürümü ({hedef}) yeni kurulum paketini gerektiriyor; bu sürüm kendiliğinden "
                              f"güncellenemez. Yeni paketi indirin: {PAKET_ADRESI}")
            return s
        veriler = {}
        for ad, ozet in uzak["dosyalar"].items():
            if _sha(KLASOR / ad) == ozet:
                continue
            veri = _cek(ad, 30)
            if hashlib.sha256(veri).hexdigest() != ozet:
                # depo yarım güncellenmiş / önbellek eski: bir sonraki açılışta yeniden denenir
                raise _Sorun("ozet", f"{ad} sürüm dosyasındaki özetle uyuşmuyor (depo yarım güncellenmiş ya da önbellek eski olabilir)")
            try:
                compile(veri, ad, "exec")           # sözdizimi bozuk dosya yerine konmaz
            except (SyntaxError, ValueError):
                raise _Sorun("sozdizimi", f"{ad} sözdizimi hatalı; yerine konmadı") from None
            veriler[ad] = veri
        if not veriler:                             # dosyalar zaten aynı: yalnız sürüm bilgisi yenilenir
            _yaz(MANIFEST, uzak)
            if onarim is not None:                  # karışık sürüm kalmamış: kurtarma kaydı kapanır
                try:
                    GUNLUK.unlink()
                except OSError:
                    pass
                _temizle(YENI)
                s.update(durum="onarildi", uyari="", mesaj=f"Program dosyaları {hedef} sürümüyle tutarlı; güncelleme kaydı kapatıldı.")
                _olay(s["mesaj"])
            return s
        if onarim is not None:
            _uygula(uzak, veriler, {"onarilan": True, "atla": str(onarim.get("atla") or "")})
            s.update(yeniden=True, durum="onarildi", uyari="",
                     mesaj=f"Geri alınamayan güncelleme onarıldı: program {hedef} sürümüne getirildi.")
        else:
            _uygula(uzak, veriler)
            s.update(yeniden=True, durum="guncellendi", mesaj=f"Program güncellendi: {yerel or '?'} → {hedef}")
        _olay(s["mesaj"] + f" ({len(veriler)} dosya)")
    except Exception as e:
        # çevrimdışı, depo yok, disk yazılamıyor…: eldeki sürümle açılır; neden kısa bir satırla bildirilir (sessiz kalmaz)
        try:
            if isinstance(e, _Sorun):
                kod, metin = e.kod, e.metin
            elif isinstance(e, OSError):
                kod, metin = "disk", f"program klasörüne yazılamadı ({type(e).__name__}: {str(e)[:120]})"
            else:
                kod, metin = "bilinmeyen", f"{type(e).__name__}: {str(e)[:120]}"
            surum = f" ({hedef})" if hedef else ""
            if kod == "ag":
                satir = f"Güncelleme denetlenemedi: {metin}; eldeki sürümle açıldı."
            else:
                satir = f"UYARI: Güncelleme{surum} yapılamadı: {metin}; eldeki sürümle açıldı."
            _olay(f"[{kod}] {satir}")
            g = _oku(GUNLUK) if bekleyen_var() else {}
            if _sayi(g.get("geri_deneme")):         # uygulama yarıda kaldı ve geri de alınamadı / onarım yapılamadı
                s.update(yeniden=False, durum="geri_alinamadi", uyari=_geri_uyarisi(g, _sayi(g.get("geri_deneme")) >= GERI_SINIR),
                         mesaj=(s["mesaj"] + "  " if onarim is not None and s["mesaj"] else "") + satir)
            else:
                s.update(yeniden=False, durum=kod, mesaj=satir)
        except Exception:
            pass
    return s

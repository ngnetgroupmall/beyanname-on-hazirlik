"""Beyanname Ön Hazırlık — komut aracı: AÇIK olan programa dışarıdan iş verir (Claude'un KDV kontrolünde eksik veriyi indirmesi için).

Program kendi penceresinde, kullanıcı Başlat'a basmış gibi çalışır; oturumlar (E-Mükellef, Luca) programın kendi oturumlarıdır.
Bu araç giriş yapmaz, şifre görmez: giriş gerekiyorsa bunu bildirir, girişi kullanıcı programda yapar.

Kullanım (python -X utf8 komut.py ...):
  durum                                  program açık mı, girişler, çalışan/son komut
  ac                                     program kapalıysa açar (giriş gerekirse kullanıcı yapar)
  luca-iptal [--id <iş no>]              programdaki Luca işlerini iptal eder (id yoksa bekleyen + çalışan tümü)
  yeniden [--bekle 3600]                 programı kapatıp açar (yeni kodun yüklenmesi için); meşgulse boşalmasını bekler
  sorgular                               sorgu anahtarları ve adları
  firmalar [arama]                       klasörü tanımlı firmalar (aramayla: tüm mükellef listesinde ünvan/VKN)
  calistir --firma <kısa ad|klasör|no> --ay 10 --yil 2026 --sorgu <anahtar> [<anahtar> ...] [--gib-yok] [--pdf] [--bekle 3600]
  toplu --ay 10 --yil 2026 --sorgu <anahtar> [...] [--firma <a> <b> ...] [--gib-yok] [--pdf]
                                         --sorgu profilleri: kdv (KDV işi; bordro/6661/alındı/tahsilat hariç), muhsgk-seti
                                         firmalar sırayla (--firma yoksa programdaki 'sık kullanılan firmalar')
  indir --ay 10 --yil 2026 [--firma <a> <b> ...]
                                         verilen KDV1/KDV2/MUHSGK beyanname + tahakkuklarını indirir (Beyanname Takip de güncellenir)
  giris-cikis --ay 11 --yil 2026        SGK işe giriş / çıkış bildirgeleri, TÜM mükellefler (E-Mükellef listesi; SGK'ya yeni sorgu yok):
                                         PDF + aylık Excel -> <Firma>\\Beyannameler\\MUHSGK\\<dönem>\\İşe Giriş Çıkış; toplu Excel -> _Genel
                                         Tek firma: calistir --sorgu sgk_giris_cikis (önceki ay + dönem ayı; muhsgk-seti içinde)
  aktar --bas 18.11.2026 --bit 25.11.2026 [--yukle] [--indir-yok] [--sgk-yok]
                                         E-Mükellef masaüstü programıyla GİB'den E-Mükellef'e aktarma. Varsayılan YALNIZ LİSTELER;
                                         --yukle gerçekten yükler (tüm firmaların yüklenmemiş evrakları) — yalnız kullanıcı onayıyla.
                                         Yüklemede, yüklendiği doğrulanan beyannameler firma klasörlerine indirilir (--indir-yok: indirme).
                                         Mükelleflere gönderim (mail/SMS) hiçbir durumda yapılmaz.
  ozetler --firma <...> --ay 10 --yil 2026    dönemin Kontrol Özeti dosyaları (hangisi tam, hangisi kısmi)
  kontrol --firma <...> --ay 11 --yil 2026 [--yaz] [--ayrinti]
                                         dönemin tüm kural / mutabakat kontrolleri tek adımda (yerel; ofisin scripts klasörü):
                                         mükerrer belge, XML ↔ kebir, KDV1 ↔ kebir, binek, GÇB ↔ ihracat fişi, beyanname ↔ kayıt,
                                         UTTS dışı akaryakıt… Çıktı yalnız ✓ olmayan satırlar; --yaz raporları 02_Raporlar'a yazar.
  gunluk [satır]                         program günlüğünün son satırları
  mihsap-masaustu durum|baslat [--yeniden]
                                         Mihsap Desktop (entegratör sorgusu mihsap_ent bundan yapılır): durum ya da bağlantı
                                         portuyla açma. --yeniden: portsuz açıksa nazikçe kapatıp portla açar (yalnız kullanıcı onayıyla).
  luca durum [--ekran]                   Luca'da açık firma/dönem, pencereler ve çerçeveler (firma seçmez)
  luca ekran|js|betik --firma <..> --ay 11 --yil 2026 --aciklama "<amaç>" [...]
                                         programın Luca oturumunda iş (ayrı Chrome yok; bkz. luca_islem.py):
                                         ekran [--ac "sayfa.do?.."] [--cerceve frm3]   ekran görüntüsü + çerçeve listesi
                                         js --kod "<ifade/işlev>" | --kod-dosya x.js [--cerceve frm3>#0] [--sayfa 1] [--param '{..}']
                                         betik --dosya scripts/luca_betik/<ad>.py [--param '{..}']   calistir(b) işlevi
                                         --yazma: Luca'ya yazar (programda 'Luca yazma izni' açık olmalı); --diyalog kabul
                                         Paralel: program meşgulken de çalışır; her firma ayrı Luca oturumunda (luca_havuz.py),
                                         aynı firmaya gelen işler sırayla. --oturum ana: programın kendi oturumunda (boşalınca).
  luca gcb --firma <..> --ay 11 --yil 2026 --aciklama "<amaç>" [--yalniz-bilgi] [--dosya-sorgulari]
                                         GİB İnternet Vergi Dairesi (Mükellef Dosyası): aylık ihracat Gümrük Çıkış Beyannamesi listesi. Giriş bilgisi
                                         Luca GİB ŞİRKET ekranından okunur; GİB'in resimli doğrulama kodunu KULLANICI ekrandaki
                                         küçük pencereye yazar (program çözmez). --yalniz-bilgi: GİB'e girmeden bilgi var mı bakar

Haberleşme: %LOCALAPPDATA%\\KdvOnHazirlik\\komut\\istek.json (bu araç yazar) ve durum.json (program yazar).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

KLASOR = Path(__file__).resolve().parent
if str(KLASOR) not in sys.path:
    sys.path.insert(0, str(KLASOR))
import ayar  # noqa: E402
import sistem  # noqa: E402

VERI = ayar.VERI
KOMUT_KLASORU = Path(os.environ.get("KDV_KOMUT_KLASORU") or (VERI / "komut"))      # ortam değişkeni yalnız testler için
ISTEK, DURUM = KOMUT_KLASORU / "istek.json", KOMUT_KLASORU / "durum.json"
LUCA_KLASORU = KOMUT_KLASORU / "luca"      # luca istekleri (istek başına dosya; program meşgulken de paralel Luca oturumunda çalışır)
FIRMALAR = ayar.kayit_koku()[0] or ayar.VARSAYILAN_KOK      # firma klasörlerinin ana klasörü (programdaki 'Kayıt klasörü')
AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
CANLI_SN = 12                                # durum.json bu kadar saniyeden eskiyse program kapalı/donmuş sayılır


def yaz(*a):
    print(*a, flush=True)


def json_oku(yol, varsayilan=None):
    for _ in range(5):                       # program dosyayı değiştirirken okunamayabilir
        try:
            return json.loads(Path(yol).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return varsayilan
        except (OSError, ValueError):
            time.sleep(0.2)
    return varsayilan


def norm(s):
    s = str(s or "").replace("İ", "i").replace("I", "ı").lower()
    return s.translate(str.maketrans("çğıöşüâîû", "cgiosuaiu")).strip()


def durum_oku():
    d = json_oku(DURUM)
    if not isinstance(d, dict):
        return None
    d["canli"] = (time.time() - float(d.get("zaman") or 0)) <= CANLI_SN
    return d


def durum_satiri(d):
    if not d or not d["canli"]:
        return "Program AÇIK DEĞİL (ya da yanıt vermiyor). Açmak için: komut.py ac"
    g = {True: "giriş yapıldı", False: "GİRİŞ YOK", None: "bilinmiyor"}
    s = f"Program açık ({d.get('saat')}). E-Mükellef: {g.get(d.get('emukellef'), '?')}; Luca: {g.get(d.get('luca'), '?')}"
    if d.get("luca2") is not None:
        s += f"; Luca 2. hesap: {g.get(d.get('luca2'), '?')}"
    if d.get("gorunur"):
        s += "; tarayıcı görünür"
    if d.get("pencere"):
        s += f"; AÇIK PENCERE: {d['pencere']} (kullanıcının girişi bekleniyor)"
    s += "; şu an bir işlem ÇALIŞIYOR" if d.get("calisiyor") else "; boşta"
    h = d.get("luca_havuz")
    if isinstance(h, dict):
        isciler = h.get("isciler") or []
        s += (f"\nLuca paralel oturumları: {len(isciler)}/{h.get('sinir')} açık"
              + (", " + ", ".join(f"#{i.get('no')} {i.get('durum')}" + (f" ({i.get('is')})" if i.get("is") else "") for i in isciler) if isciler else "")
              + (f"; bekleyen: {len(h.get('bekleyen') or [])}" if h.get("bekleyen") else "")
              + ("" if h.get("etkin") else f"; KULLANILAMIYOR: {h.get('neden')} (Luca işleri ana oturumda sırayla)"))
    return s


def firma_kayitlari():
    return [x for x in (json_oku(ayar.firmalar_json(), {}) or {}).get("firmalar", []) if isinstance(x, dict) and x.get("emukellef_id")]


def firma_bul(deger):
    """firmalar.json'da kısa ad / klasör / E-Mükellef no ile tek firma; yoksa hata metni."""
    f = norm(deger)
    uygun = [x for x in firma_kayitlari() if f in (norm(x.get("ad")), norm(x.get("klasor")), str(x.get("emukellef_id")))]
    if not uygun:                                   # klasörü tanımsız firma: E-Mükellef no ya da VKN ile (program klasörü kendisi eşler)
        d = str(deger or "").strip()
        liste = (json_oku(VERI / "mukellefler.json", {}) or {}).get("liste", [])
        m = [x for x in liste if d and d in (str(x.get("id")), str(x.get("vkn") or ""))]
        if len(m) == 1:
            return {"emukellef_id": int(m[0]["id"]), "ad": m[0].get("unvan"), "klasor": None}, None
    if len(uygun) != 1:
        return None, (f"Firma bulunamadı: {deger!r}. Klasörü tanımlı firmalar: " + ", ".join(sorted(str(x.get("ad")) for x in firma_kayitlari()))
                      + ". (Listede yoksa E-Mükellef no ya da VKN verin: program Firmalar altındaki uyan klasörü kendisi eşler; 'komut.py firmalar <arama>' ile no bulunur.)")
    return uygun[0], None


# ---------------------------------------------------------------- alt komutlar
def k_durum(a):
    d = durum_oku()
    yaz(durum_satiri(d))
    k = (d or {}).get("komut")
    if d and d["canli"] and k:
        yaz(f"Son komut: {k.get('id')} — {k.get('firma', '')} {k.get('donem', '')} — {k.get('durum')}" + (f" ({k.get('neden')})" if k.get("neden") else ""))
    if ISTEK.is_file():
        yaz("Bekleyen bir istek var (program boşalınca alır).")
    for k_ in ((d or {}).get("luca_komutlar") or {}).values() if d and d["canli"] else []:
        yaz(f"Luca komutu: {k_.get('id')} — {k_.get('firma', '')} {k_.get('donem', '')} — {k_.get('durum')}"
            + (f" (oturum {k_.get('isci')})" if k_.get("isci") else "") + (f" ({k_.get('neden')})" if k_.get("neden") else ""))
    return 0 if d and d["canli"] else 2


def k_ac(a):
    d = durum_oku()
    if d and d["canli"]:
        yaz("Program zaten açık.")
        yaz(durum_satiri(d))
        return 0
    if not sistem.WINDOWS:
        try:
            sistem.program_baslat(KLASOR)
        except Exception as e:
            yaz(f"Program açılamadı: {e}")
            return 2
        return _acilis_bekle()
    # başlatıcı: geliştirme bilgisayarında program klasöründe, taşınabilir pakette iki üst klasörde (paket kökü)
    adlar = ("Beyanname On Hazirlik.bat", "KDV On Hazirlik.bat")       # ikincisi: programın eski adıyla kurulmuş paket
    bat = next((k / a for a in adlar for k in (KLASOR, KLASOR.parent.parent) if (k / a).is_file()), None)
    if bat is None:
        yaz("Başlatıcı bulunamadı (Beyanname On Hazirlik.bat); programı elle açın.")
        return 2
    # 'start <bat>' .bat'ı 'cmd /K' ile açar ve program kapanınca boş komut penceresi kalır (12.12.2026). Başlatıcı penceresiz
    # 'cmd /c' ile çalışır; .bat programı pythonw + baslat.pyw ile konsolsuz açıp hemen biter.
    subprocess.Popen(["cmd", "/c", str(bat)], cwd=str(bat.parent), creationflags=0x08000000 | 0x00000200,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return _acilis_bekle()


def _acilis_bekle():
    son = time.time() + 60
    while time.time() < son:
        time.sleep(1.5)
        d = durum_oku()
        if d and d["canli"] and d.get("emukellef") is not None:
            break
    yaz(durum_satiri(d))
    if d and d["canli"] and d.get("emukellef") is False:
        yaz("E-Mükellef girişi gerekli: programda giriş penceresi açıldı; girişi KULLANICI yapar (şifre + güvenlik kodu).")
    return 0 if d and d["canli"] else 2


def _pid_canli(pid):
    return sistem.surec_canli(pid)


def k_bekci_yeniden(a):
    """Programın takılma bekçisi çağırır (elle de kullanılabilir): verilen pid'deki takılı programı alt süreçleriyle (Chrome'lar)
    zorla kapatır, kapandığını doğrular, sonra yeniden açar ve yeni kopyanın açıldığını doğrular. Sonuç günlüğe ve
    komut\\bekci.txt'ye yazılır. Takılan komut yeniden çalıştırılmaz."""
    kayit = KOMUT_KLASORU / "bekci.txt"

    def not_(m):
        yaz(m)
        try:
            with open(kayit, "a", encoding="utf-8") as g:
                g.write(f"{time.strftime('%d.%m.%Y %H:%M:%S')} {m}\n")
        except OSError:
            pass
    pid = int(a.pid)
    d = durum_oku()
    if d and d.get("pid") not in (None, pid):
        not_(f"Durum dosyasındaki program pid'i {d.get('pid')} (beklenen {pid}); başka kopya çalışıyor, dokunulmadı.")
        return 2
    time.sleep(3)                                   # program son durum yazımını bitirsin
    sistem.surec_agacini_oldur(pid)
    son = time.time() + 60
    while _pid_canli(pid) and time.time() < son:
        time.sleep(1)
    if _pid_canli(pid):
        not_(f"Takılan program (pid {pid}) kapatılamadı; elle kapatıp açın.")
        return 2
    time.sleep(15)                                  # durum.json 'canlı' sayılmaktan çıksın (CANLI_SN), tek kopya kilidi bırakılsın
    sonuc = k_ac(a)
    d = durum_oku()
    if sonuc == 0 and d and d["canli"] and d.get("pid") not in (None, pid):
        not_(f"Takılan program (pid {pid}) kapatıldı, yeniden açıldı (yeni pid {d.get('pid')}).")
        return 0
    not_(f"Takılan program (pid {pid}) kapatıldı ama yeniden açıldığı doğrulanamadı; 'komut.py ac' ile açın.")
    return 2


def k_yeniden(a):
    """Programı kapatıp yeniden açar (yeni kodun yüklenmesi için). Program meşgulse (sorgu, Luca işi) --bekle süresince boşalmasını
    bekler; boşalmazsa dokunmadan çıkar. Girişler açılışta otomatik yapılır (kayıtlı bilgi + Authenticator)."""
    d = durum_oku()
    if not d or not d["canli"]:
        return k_ac(a)

    def mesgul(d):
        k = d.get("komut") or {}
        n = len(d.get("luca_komutlar") or {})
        return ([f"{n} Luca işi"] if n else []) + (["komut çalışıyor"] if k.get("durum") == "calisiyor" or d.get("calisiyor") else [])             + (["bekleyen istek"] if ISTEK.is_file() else [])
    son = time.time() + max(0, a.bekle)
    while True:
        m = mesgul(d)
        if not m:
            break
        if time.time() >= son:
            yaz("Program meşgul (" + ", ".join(m) + "); yeniden başlatılmadı. --bekle ile boşalmasını bekleyebilirsiniz.")
            return 2
        time.sleep(10)
        d = durum_oku()
        if not d or not d["canli"]:
            return k_ac(a)
    eski_pid = d.get("pid")
    if _istek_birak({"tur": "yeniden"}, "programı yeniden başlat", 30) not in (0, 2):
        d = durum_oku()                            # eski sürüm 'yeniden'i tanımaz: boştaysa pencereyi normal kapat (WM_CLOSE -> _kapat)
        if not d or not d["canli"] or d.get("pid") != eski_pid or mesgul(d):
            return 2
        yaz("Program 'yeniden' komutunu tanımadı (eski sürüm); pencere kapatılıyor.")
        if not sistem.WINDOWS:
            return 2
        subprocess.run(["taskkill", "/PID", str(eski_pid)], capture_output=True)
    son = time.time() + 60
    while time.time() < son:                       # eski kopya kapanıp kilidi bırakana kadar
        d = durum_oku()
        if not d or not d["canli"] or d.get("pid") != eski_pid:
            break
        time.sleep(1.5)
    else:
        yaz("Program kapanmadı (açık bir soru penceresi olabilir); yeniden başlatılamadı.")
        return 2
    time.sleep(3)
    return k_ac(a)


def k_luca_iptal(a):
    """Programdaki Luca işlerini iptal eder: --id verilirse yalnız o iş, yoksa bekleyen + çalışan tümü (çalışan iş açık adımı bitince durur)."""
    return _istek_birak({"tur": "luca_iptal", "hedef": a.id}, "Luca işlerini iptal et" + (f" ({a.id})" if a.id else " (tümü)"), 60)


def k_sorgular(a):
    sys.path.insert(0, str(KLASOR))
    from tarayici import LUCA_SORGULARI, MIHSAP_SORGULARI, SORGULAR
    for k, ad in SORGULAR:
        yaz(f"{k:16} {ad}" + ("   [Luca]" if k in LUCA_SORGULARI else "   [Mihsap]" if k in MIHSAP_SORGULARI else ""))
    yaz("\nProfiller (--sorgu ile, anahtarlarla birlikte de verilebilir):")
    for k, ad in PROFILLER.items():
        yaz(f"{k:16} {ad}")
    return 0


def k_firmalar(a):
    kayit = firma_kayitlari()
    if not a.arama:
        for x in sorted(kayit, key=lambda x: norm(x.get("ad"))):
            yaz(f"{x.get('ad')} | klasör {x.get('klasor')} | E-Mükellef no {x.get('emukellef_id')} | Luca {('tanımlı (2. hesap)' if x.get('luca_hesap') == 'ikinci' else 'tanımlı') if x.get('luca_sirket_id') else 'TANIMSIZ'}")
        return 0
    q = norm(" ".join(a.arama)).split()
    tanimli = {int(x["emukellef_id"]): x for x in kayit}
    liste = (json_oku(VERI / "mukellefler.json", {}) or {}).get("liste", [])
    n = 0
    for m in liste:
        anahtar = norm(f"{m.get('unvan')} {m.get('vkn')} {(tanimli.get(int(m['id'])) or {}).get('ad') or ''}")
        if all(p in anahtar for p in q):
            t = tanimli.get(int(m["id"]))
            yaz(f"{m.get('unvan')} | VKN {m.get('vkn') or '—'} | E-Mükellef no {m['id']} | " + (f"kısa ad {t.get('ad')}, klasör {t.get('klasor')}" if t else "klasör TANIMSIZ"))
            n += 1
            if n >= 15:
                yaz("… (ilk 15 sonuç)")
                break
    if not n:
        yaz("Eşleşen mükellef yok.")
    return 0


def cikis_kodu(k):
    """Biten komutun çıkış kodu: 0 = eksiksiz bitti; 1 = hata / reddedildi / eksik / durduruldu. Toplu işte atlanan (klasörü
    tanımsız vb.) ya da yapılmadan kalan firma da eksik sayılır: otomasyon atlanan firmayı tamamlandı sanmasın."""
    b = k.get("bitis") if isinstance(k.get("bitis"), dict) else {}
    tp = k.get("toplu") if isinstance(k.get("toplu"), dict) else {}
    yarim = b.get("eksik") or b.get("durdu") or tp.get("atlanan") or tp.get("kalan")
    return 0 if k.get("durum") == "bitti" and not yarim else 1


def _sonuc_yaz(k):
    b = k.get("bitis") or {}
    s = b.get("sayim") or {}
    ad = {"bitti": "BİTTİ", "hata": "HATA", "reddedildi": "REDDEDİLDİ"}.get(k.get("durum"), str(k.get("durum")))
    yaz(f"SONUÇ: {ad}" + (f" — {k.get('neden')}" if k.get("neden") else "") + (f" — DURDURULDU ({b.get('durdu')})" if b.get("durdu") else ""))
    if s:
        yaz(f"  {s.get('veri', 0)} veri var, {s.get('kayit_yok', 0)} kayıt yok, {s.get('hata', 0)} hata, {s.get('calistirilmadi', 0)} çalıştırılmadı")
    for anahtar, x in (k.get("sorgular") or {}).items() if isinstance(k.get("sorgular"), dict) else []:
        yaz(f"  [{x.get('durum')}] {anahtar}: {x.get('kisa') or ''} — {str(x.get('mesaj') or '')[:600]}")
    for a_ in (b.get("acil") or [])[:5]:
        yaz("  ACİL: " + str(a_)[:300])
    for ad, m in (b.get("hatalar") or [])[:8]:
        yaz(f"  HATA: {ad}: {str(m)[:220]}")
    for etiket, alan in (("Kontrol Özeti", "ozet"), ("Fatura dökümü", "dokum"), ("Dönem klasörü", "donem_klasoru"), ("E-Tebligat klasörü", "tebligat_klasoru")):
        if b.get(alan):
            yaz(f"  {etiket}: {b[alan]}")
    x = k.get("aktar")
    if isinstance(x, dict):
        yaz(f"  Aktarma [{x.get('durum')}]: {x.get('mesaj') or ''} (listelenen {x.get('bulunan', 0)}, yüklenmemiş {x.get('isaretli', 0)})")
        for s_ in (x.get("evraklar") or [])[:60] if x.get("durum") == "liste" else []:
            yaz("    • " + str(s_)[:200])
        for s_ in (x.get("yuklenen") or [])[:60]:
            yaz("    ✓ " + str(s_)[:220])
    x = k.get("luca")
    if isinstance(x, dict):
        f = x.get("acik_firma") or {}
        yaz(f"  Luca [{x.get('islem')}{' YAZMA' if x.get('yazma') else ''}]: açık firma {f.get('sirket', '?')} ({f.get('sirket_id', '?')}), dönem {f.get('donem', '?')}"
            + (f"; paralel oturum {x['isci']}" + (" (aynı firmada devam)" if k.get("devam") else " (sayfa durumu yeni)") if x.get("isci") else "; ana oturum"))
        if x.get("hata"):
            yaz("  HATA: " + str(x["hata"]))
        if x.get("uyari"):
            yaz("  UYARI: " + str(x["uyari"]))
        if x.get("belirsiz"):
            yaz("  BELİRSİZ: yazma isteği gitmiş olabilir; YENİDEN DENEMEDEN önce Luca'dan okuyup doğrulayın.")
        for d_ in x.get("diyaloglar") or []:
            yaz("  Diyalog: " + str(d_))
        if x.get("engellenen_sayisi"):
            yaz(f"  Engellenen istek ({x['engellenen_sayisi']}, okuma kipi): " + ", ".join(x.get("engellenen") or []))
        if x.get("yazma_istekleri"):
            yaz(f"  Yazma isteği: {x['yazma_istekleri']}")
        if x.get("yeni_pencereler"):
            yaz("  Açılan pencereler: " + ", ".join(x["yeni_pencereler"]))
        for e_ in x.get("ekranlar") or []:
            yaz("  Ekran: " + str(e_))
        if x.get("ozet"):
            yaz("  Sonuç: " + str(x["ozet"]))
        if x.get("sonuc_dosyasi"):
            yaz("  Ayrıntı: " + str(x["sonuc_dosyasi"]))
    if k.get("aktar_not"):
        yaz("  " + str(k["aktar_not"]).replace("\n", "\n  "))
    s = k.get("sonuc")
    if isinstance(s, dict):                         # giris-cikis
        yaz(f"  {s.get('mesaj') or ''}")
        for f in s.get("firmalar") or []:
            yaz(f"    • {f.get('ad')}: {f.get('giris')} giriş, {f.get('cikis')} çıkış (PDF {f.get('yeni', 0)} yeni, {f.get('ayni', 0)} vardı"
                + (f", {f['indirilemedi']} İNDİRİLEMEDİ" if f.get("indirilemedi") else "") + ")")
        if s.get("klasorsuz"):
            yaz("  Klasörü tanımsız (yalnız toplu Excel): " + ", ".join(s["klasorsuz"]))
        if s.get("atlanan"):
            yaz("  Atlanan (sorgulanmadı): " + ", ".join(s["atlanan"]))
        if s.get("toplu_excel"):
            yaz(f"  Toplu Excel: {s['toplu_excel']}")
    t = k.get("toplu")
    if isinstance(t, dict):
        yaz(f"  {t.get('baslik')}: {len(t.get('firmalar') or [])} firma")
        for f in t.get("firmalar") or []:
            yaz(f"    • {f.get('ad')}: {f.get('durum')}")
        if t.get("kalan"):
            yaz("  Yapılmayan: " + ", ".join(t["kalan"]))
        if t.get("atlanan"):
            yaz("  Atlanan: " + ", ".join(t["atlanan"]))


AE_GETIR_YOK_YARDIM = ("Luca'da belge 'GİB'den Getir'ini yapma: luca_ae_alis/satis ve luca_esmm_alis/satis öncesi (e-SMM ünvan yazımı dahil) "
                       "ve fatura sorgularının (efatura/earsiv) Luca ön indirmesi / Luca yedeği öncesi. Yalnız Luca'ya daha önce "
                       "getirilmiş belgeler okunur. Etkilenmeyenler: luca_utts kendi getirmesini yine yapar; E-Mükellef'in kendi GİB "
                       "sorgusunu --gib-yok kapatır. "
                       "Varsayılan: yapılır (kullanıcı kararı 11.12.2026; fatura yolu 25.12.2026)")
KDV_DISI = ("luca_bordro", "sgk6661", "sgk_giris_cikis", "alindi", "tahsilat", "luca_esmm_satis", "gecici_kurumlar")   # onhazirlik.KDV_DISI ile aynı
MUHSGK_SETI = ("muhsgk", "luca_bordro", "sgk6661", "sgk_giris_cikis", "alindi", "luca_kebir", "luca_esmm_alis")   # onhazirlik HAZIR 'MUHSGK'
PROFILLER = {"kdv": "KDV işi: tüm sorgular, bordro / SGK 6661 / SGK işe giriş-çıkış / Ödeme-Alındı / GİB tahsilat / e-SMM satış hariç",
             "muhsgk-seti": "MUHSGK işi: " + ", ".join(MUHSGK_SETI)}


def sorgu_ac(liste):
    """--sorgu değerlerindeki profil adlarını (kdv, muhsgk-seti) anahtarlara açar; sıra korunur, tekrar atılır."""
    if not any(s in PROFILLER for s in liste):
        return list(dict.fromkeys(liste))
    sys.path.insert(0, str(KLASOR))
    from tarayici import SORGULAR
    tum = [k for k, _ in SORGULAR]
    out = []
    for s in liste:
        if s == "kdv":
            out += [k for k in tum if k not in KDV_DISI]
        elif s == "muhsgk-seti":
            out += [k for k in MUHSGK_SETI if k in tum]
        else:
            out.append(s)
    return list(dict.fromkeys(out))


def k_calistir(a):
    a.sorgu = sorgu_ac(a.sorgu)
    kayit, hata = firma_bul(a.firma)
    if hata:
        yaz(hata)
        return 2
    if not (1 <= a.ay <= 12 and 2020 <= a.yil <= 2100):
        yaz("Geçersiz dönem.")
        return 2
    istek = {"firma": int(kayit["emukellef_id"]), "ay": a.ay, "yil": a.yil, "sorgular": list(dict.fromkeys(a.sorgu)),
             "earsiv_gib": not a.gib_yok, "pdf": bool(a.pdf), "ae_getir": not a.ae_getir_yok}
    return _istek_birak(istek, f"{kayit.get('ad')} — {AYLAR[a.ay - 1]} {a.yil} — {', '.join(istek['sorgular'])}", a.bekle)


def _firma_idleri(degerler):
    """--firma değerleri -> (E-Mükellef no listesi | 'sik', hata metni)."""
    if not degerler:
        return "sik", None
    idler = []
    for d in degerler:
        kayit, hata = firma_bul(d)
        if hata:
            return None, hata
        idler.append(int(kayit["emukellef_id"]))
    return list(dict.fromkeys(idler)), None


def k_toplu(a):
    a.sorgu = sorgu_ac(a.sorgu)
    if not (1 <= a.ay <= 12 and 2020 <= a.yil <= 2100):
        yaz("Geçersiz dönem.")
        return 2
    idler, hata = _firma_idleri(a.firma)
    if hata:
        yaz(hata)
        return 2
    istek = {"tur": "toplu", "ay": a.ay, "yil": a.yil, "firmalar": idler, "sorgular": list(dict.fromkeys(a.sorgu)),
             "earsiv_gib": not a.gib_yok, "pdf": bool(a.pdf), "ae_getir": not a.ae_getir_yok}
    kapsam = "sık kullanılan firmalar" if idler == "sik" else f"{len(idler)} firma"
    return _istek_birak(istek, f"toplu sorgu — {kapsam} — {AYLAR[a.ay - 1]} {a.yil} — {', '.join(istek['sorgular'])}", a.bekle)


def k_indir(a):
    if not (1 <= a.ay <= 12 and 2020 <= a.yil <= 2100):
        yaz("Geçersiz dönem.")
        return 2
    idler, hata = _firma_idleri(a.firma)
    if hata:
        yaz(hata)
        return 2
    istek = {"tur": "indir", "ay": a.ay, "yil": a.yil, "firmalar": idler}
    kapsam = "sık kullanılan firmalar" if idler == "sik" else f"{len(idler)} firma"
    return _istek_birak(istek, f"verilen beyanname indirme — {kapsam} — {AYLAR[a.ay - 1]} {a.yil}", a.bekle)


def k_fatura_cek(a):
    """Günlük artımlı fatura çekme (25.12.2026): firmaların faturaları, her kaynağın son çekilen gününden bugüne çekilir
    (E-Mükellef'te GİB sorgusu + aktarım + eksik XML, Luca'da GİB'den Getir). Sonuç dosyası / Kontrol Özeti yazmaz."""
    idler, hata = _firma_idleri(a.firma)
    if hata:
        yaz(hata)
        return 2
    kapsam = "sık kullanılan firmalar" if idler == "sik" else f"{len(idler)} firma"
    return _istek_birak({"tur": "fatura_cek", "firmalar": idler}, f"günlük artımlı fatura çekme — {kapsam}", a.bekle)


def k_giris_cikis(a):
    """SGK işe giriş / işten çıkış bildirgeleri: programdaki TÜM mükellefler, tek liste isteği (tek firma için: calistir --sorgu
    sgk_giris_cikis). PDF + aylık Excel klasörü tanımlı firmalara; tüm mükelleflerin listesi _Genel altında toplu Excel."""
    if not (1 <= a.ay <= 12 and 2020 <= a.yil <= 2100):
        yaz("Geçersiz dönem.")
        return 2
    istek = {"tur": "giris_cikis", "ay": a.ay, "yil": a.yil}
    return _istek_birak(istek, f"SGK işe giriş / çıkış indirme — tüm mükellefler — {AYLAR[a.ay - 1]} {a.yil}", a.bekle)


def k_aktar(a):
    for t in (a.bas, a.bit):
        if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", t):
            yaz("Tarihleri gg.aa.yyyy biçiminde verin (ör. 25.11.2026).")
            return 2
    istek = {"tur": "aktar", "tarih_bas": a.bas, "tarih_bit": a.bit, "yukle": bool(a.yukle), "indir": not a.indir_yok, "sgk": not a.sgk_yok}
    return _istek_birak(istek, f"GİB'den E-Mükellef'e aktarma — {a.bas} – {a.bit} — " + ("YÜKLEME" if a.yukle else "yalnız listeleme"), a.bekle)


def k_luca(a):
    istek = {"tur": "luca", "islem": a.islem, "aciklama": a.aciklama or "", "yazma": bool(a.yazma), "ekran": bool(a.ekran)}
    if getattr(a, "robot", None):
        if a.robot == "gib530":
            if a.yazma or a.islem not in ("js", "ekran"):
                yaz("--robot gib530 yalnız okuma kipinde (--yazma olmadan) js/ekran ile: e-Arşiv faturası görüntüle/indir.")
                return 2
        elif not a.yazma:
            yaz("--robot yalnız --yazma ile (LucaProxy robotuna giden istek okuma kipinde kesilir).")
            return 2
        istek["robot"] = a.robot
    if a.islem != "durum":
        if not (a.firma and a.ay and a.yil):
            yaz("--firma, --ay ve --yil gerekli (yanlış firmada çalışmamak için her işlem firmayı seçer).")
            return 2
        if not a.aciklama:
            yaz("--aciklama gerekli (programın günlüğüne ne yapıldığı yazılır).")
            return 2
        kayit, hata = firma_bul(a.firma)
        if hata:
            yaz(hata)
            return 2
        istek.update({"firma": int(kayit["emukellef_id"]), "ay": a.ay, "yil": a.yil})
        etiket = f"{kayit.get('ad')} — {AYLAR[a.ay - 1]} {a.yil}"
    else:
        etiket = "açık firma"
    for k_, alan in (("cerceve", "cerceve"), ("ac", "ac"), ("sayfa", "sayfa"), ("bekle", "bekle_sn"), ("ad", "ad"), ("diyalog", "diyalog"),
                     ("oturum", "oturum")):
        if getattr(a, alan, None) is not None:
            istek[k_] = getattr(a, alan)
    if a.param:
        try:
            istek["param"] = json.loads(Path(a.param[1:]).read_text(encoding="utf-8") if a.param.startswith("@") else a.param)
        except (OSError, ValueError) as e:
            yaz(f"--param okunamadı: {e}")
            return 2
    if a.islem == "gcb":
        if a.yazma or getattr(a, "robot", None):
            yaz("gcb yalnız okuma kipinde, robotsuz çalışır.")
            return 2
        istek["yalniz_bilgi"] = bool(getattr(a, "yalniz_bilgi", False))
        if getattr(a, "dosya_sorgulari", False):      # aynı girişle Mükellef Dosyası'nın Beyannameler, Tahsilat ve Ekstre sorguları
            istek["param"] = {**(istek.get("param") if isinstance(istek.get("param"), dict) else {}), "dosya": True}
    if a.islem == "js":
        kod = Path(a.kod_dosya).read_text(encoding="utf-8") if a.kod_dosya else a.kod
        if not kod:
            yaz("--kod ya da --kod-dosya gerekli.")
            return 2
        istek["kod"] = kod
    if a.islem == "betik":
        if not a.dosya:
            yaz("--dosya gerekli.")
            return 2
        yol = _betik_yolu(a.dosya)
        if yol is None:
            yaz(f"Betik dosyası bulunamadı: {a.dosya}")
            return 2
        istek["dosya"] = str(yol)
    return _istek_birak(istek, f"Luca {a.islem}{' (YAZMA)' if a.yazma else ''} — {etiket}" + (f" — {a.aciklama}" if a.aciklama else ""),
                        a.zaman_asimi, aralik=0.5, luca=True)


def _betik_yolu(dosya):
    """--dosya -> tam yol; yoksa None. Göreli yol çalışılan klasörde yoksa (ör. program\\ içinden çağrıldı) scripts/luca_betik altında aranır."""
    yol = Path(dosya)
    if not yol.is_file() and not yol.is_absolute() and yol.parent.as_posix() in (".", "luca_betik", "scripts/luca_betik"):
        yol = Path(__file__).resolve().parent.parent / "scripts" / "luca_betik" / yol.name
    return yol.resolve() if yol.is_file() else None


def _istek_birak(istek, aciklama, bekle, aralik=2, luca=False):
    """İsteği programa bırakır ve sonucu bekler (programın kendi penceresinde, kullanıcı düğmeye basmış gibi çalışır).
    luca=True: program paralel Luca kanalını destekliyorsa (durum.json'da 'luca_havuz') istek LUCA_KLASORU/<kid>.json'a bırakılır:
    program meşgulken de alınır, birden çok istek aynı anda bekleyebilir."""
    d = durum_oku()
    if not d or not d["canli"]:
        yaz(durum_satiri(d))
        return 2
    kid = time.strftime("%H%M%S-") + uuid.uuid4().hex[:6]
    istek = {"id": kid, **istek}
    hedef = ISTEK
    if luca and isinstance(d.get("luca_havuz"), dict):
        hedef = LUCA_KLASORU / f"{kid}.json"
    hedef.parent.mkdir(parents=True, exist_ok=True)
    gecici = hedef.with_name(f"istek-{kid}.tmp")
    gecici.write_text(json.dumps(istek, ensure_ascii=False), encoding="utf-8")
    try:
        sistem.guvenli_tasi(gecici, hedef)       # hedef varsa hata verir (Linux dahil): bekleyen isteğin üzerine yazılmaz
    except OSError:
        try:
            gecici.unlink()
        except OSError:
            pass
        yaz("Bekleyen başka bir istek var; önce onun bitmesini bekleyin (komut.py durum).")
        return 2
    yaz(f"İstek bırakıldı ({kid}): {aciklama}" + (" [paralel Luca kanalı]" if hedef != ISTEK else ""))
    bas, alindi, uyarildi, son_bilgi = time.time(), False, False, None
    while time.time() - bas < bekle:
        gecen = time.time() - bas                # kısa işler (Luca js/ekran, durum) 1–3 sn sürer: başta sık, sonra seyrek yoklanır
        time.sleep(min(aralik, 0.4 if gecen < 20 else 1 if gecen < 120 else aralik))
        d = durum_oku()
        if not d or not d["canli"]:
            yaz("Program kapandı ya da yanıt vermiyor; istek geri çekildi." if _geri_cek(kid, hedef) else "Program kapandı ya da yanıt vermiyor.")
            return 2
        k = d.get("komut") or {}
        if k.get("id") != kid:                   # paralel Luca kanalındaki kayıt
            k = (d.get("luca_komutlar") or {}).get(kid) or {}
        if k.get("id") != kid:                   # araya başka komut girdiyse kendi sonucumuz geçmiştedir
            k = (d.get("gecmis") or {}).get(kid) or {}
        if k.get("id") != kid:
            if not alindi and not uyarildi and time.time() - bas > 25:
                uyarildi = True
                yaz("Program isteği henüz almadı: " + durum_satiri(d))
            continue
        if not alindi:
            alindi = True
            if k.get("durum") == "calisiyor" and not k.get("kanal"):
                yaz("Program isteği aldı, çalışıyor…")
        bilgi = (k.get("durum"), k.get("isci"), k.get("neden"))
        if k.get("kanal") and k.get("durum") in ("bekliyor", "calisiyor") and bilgi != son_bilgi:
            son_bilgi = bilgi
            yaz({"bekliyor": "Bekliyor", "calisiyor": "Çalışıyor"}[k["durum"]]
                + (f" (Luca oturumu {k['isci']}" + (", aynı firmada devam" if k.get("devam") else "") + ")" if k.get("isci") else "")
                + (f": {k['neden']}" if k.get("neden") else "") + "…")
        if k.get("durum") in ("bitti", "hata", "reddedildi"):
            _sonuc_yaz(k)
            return cikis_kodu(k)
    yaz(f"Zaman aşımı ({bekle} sn). " + ("İstek alınmamıştı, geri çekildi." if not alindi and _geri_cek(kid, hedef) else
                                         "Program hâlâ çalışıyor olabilir: komut.py durum (işi YENİDEN BAŞLATMAYIN)"))
    return 3


def _geri_cek(kid, hedef=ISTEK):
    """Yalnız KENDİ bekleyen isteğimizi siler (başka bir isteğe dokunmaz). Program dosyayı sahiplendiyse (yeniden adlandırdıysa) silinemez."""
    try:
        if (json_oku(hedef) or {}).get("id") != kid:
            return False
        hedef.unlink()
        return True
    except OSError:
        return False


def k_ozetler(a):
    kayit, hata = firma_bul(a.firma)
    if hata:
        yaz(hata)
        return 2
    klasor = FIRMALAR / str(kayit.get("klasor")) / "KDV" / f"{a.yil}-{a.ay:02d}" / "02_Raporlar"
    dosyalar = sorted(klasor.glob("*Kontrol Ozeti*.md"), key=lambda p: p.stat().st_mtime) if klasor.is_dir() else []
    if not dosyalar:
        yaz(f"Kontrol Özeti yok: {klasor}")
        return 1
    yaz(f"{klasor}")
    for p in dosyalar:
        t = p.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"^(\d+) veri var, (\d+) kayıt yok, \*\*(\d+) hata\*\*, (\d+) çalıştırılmadı", t, re.M)
        birikimli = "**BİRİKİMLİ ÖZET:**" in t
        sec = re.search(r"^- (?:Bu çalıştırmada seçilmeyen|Dönemde hiç çalıştırılmamış sorgular) \(bilgisi yok\): (.*)$", t, re.M)
        secilmeyen = len(sec.group(1).split(", ")) if sec else 0
        toplam = sum(map(int, m.groups())) if m else 0
        tur = "BİRİKİMLİ" if birikimli else ("TAM" if not secilmeyen else ("KISMİ" if toplam <= secilmeyen else "çoğu sorgu"))
        yaz(f"  {time.strftime('%d.%m.%Y %H:%M', time.localtime(p.stat().st_mtime))} | {tur}: {toplam} sorgunun sonucu var"
            + (f" ({m.group(3)} hata, {m.group(4)} çalıştırılmadı)" if m else "") + f", {secilmeyen} sorgu yok | {p.name}")
    if dosyalar and "**BİRİKİMLİ ÖZET:**" in dosyalar[-1].read_text(encoding="utf-8", errors="replace"):
        yaz(f"OKUNACAK: {dosyalar[-1].name} (en yeni özet birikimlidir: dönemin tamamını içerir; eskilere bakmaya gerek yok).")
    else:
        yaz("Not: birikimsiz (eski) özetler yalnız o çalıştırmada seçilen sorguları içerir; en kapsamlı olanı temel alın, sonrakileri ek olarak okuyun.")
    return 0


KONTROL_BETIGI = Path(__file__).resolve().parent.parent / "scripts" / "kapanis_kontrol.py"


def k_kontrol(a):
    """Dönemin tüm kural / mutabakat kontrollerini tek adımda çalıştırır (yerel: programa istek göndermez, Luca / GİB'e gitmez).
    Kontroller ofisin scripts klasöründedir (kapanis_kontrol.py: mükerrer belge, XML ↔ kebir, KDV1 ↔ kebir, binek, GÇB ↔ ihracat,
    beyanname ↔ kayıt, UTTS dışı akaryakıt, mizan uyarıları…); klasör yoksa (program başka ofise dağıtılmışsa) çalışmaz."""
    import subprocess
    kayit, hata = firma_bul(a.firma)
    if hata:
        yaz(hata)
        return 2
    if not kayit.get("klasor"):
        yaz("Firmanın klasörü tanımlı değil; kontrol dönem klasöründeki dosyalarla çalışır.")
        return 2
    donem = FIRMALAR / str(kayit["klasor"]) / "KDV" / f"{a.yil}-{a.ay:02d}"
    if not donem.is_dir():
        yaz(f"Dönem klasörü yok: {donem}")
        return 1
    if not KONTROL_BETIGI.is_file():
        yaz(f"Kontrol betikleri bu bilgisayarda yok: {KONTROL_BETIGI}")
        return 2
    komut = [sys.executable, "-I", "-X", "utf8", str(KONTROL_BETIGI), str(donem)] + (["--yaz"] if a.yaz else []) + (["--hizli"] if a.hizli else [])
    try:
        r = subprocess.run(komut, cwd=str(KONTROL_BETIGI.parent), stdin=subprocess.DEVNULL, capture_output=True, timeout=a.zaman_asimi)
    except subprocess.TimeoutExpired:
        yaz(f"Kontrol {a.zaman_asimi} sn içinde bitmedi.")
        return 1
    metin = r.stdout.decode("utf-8", errors="replace")
    if not a.ayrinti:                                # özet: yalnız ✓ olmayan satırlar (tamamı --yaz ile 02_Raporlar'da)
        satirlar, ok = [], 0
        for s in metin.splitlines():
            h = [x.strip() for x in s.split("|")]
            if s.startswith("|") and len(h) > 3 and h[2] == "✓":
                ok += 1
                continue
            if not s.startswith("TAKIP:"):
                satirlar.append(s)
        metin = "\n".join(satirlar) + f"\n({ok} satır ✓ — tam liste için --ayrinti)"
    yaz(metin.strip())
    hata_metni = "\n".join(s for s in r.stderr.decode("utf-8", errors="replace").splitlines() if "Warning" not in s and not s.startswith("  warn"))
    if hata_metni.strip():
        yaz("HATA ÇIKTISI:\n" + hata_metni.strip()[-2000:])
    yaz({0: "SONUÇ: engel yok.", 1: "SONUÇ: ✗ var (düzeltilmeli).", 2: "SONUÇ: ? / yapılmadı var (incelenmeli)."}.get(r.returncode, f"SONUÇ: çıkış {r.returncode}")
        + (f" Raporlar: {donem / '02_Raporlar'}" if a.yaz else " (dosya yazılmadı; raporları kaydetmek için --yaz)"))
    return r.returncode


def k_gunluk(a):
    try:
        satirlar = (VERI / "gunluk.txt").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        yaz("Günlük dosyası yok.")
        return 1
    for s in satirlar[-max(1, min(a.satir, 200)):]:
        yaz(s[:400])
    return 0


def k_mihsap_masaustu(a):
    """Programa gerek yok: Mihsap Desktop süreci/portu doğrudan denetlenir."""
    import mihsap_masaustu as md
    d = md.durum()
    adlar = {"kurulu_degil": "kurulu değil", "kapali": "kapalı", "portsuz": "bağlantı portu OLMADAN açık (entegratör sorgusu çalışmaz)",
             "portlu": f"bağlantı portuyla açık (127.0.0.1:{d['port']})"}
    if a.islem == "durum":
        yaz(f"Mihsap Desktop: {adlar[d['durum']]}")
        return 0
    neden = md.hazirla(yaz, yeniden=a.yeniden)
    yaz("Mihsap Desktop hazır (bağlantı portuyla açık)." if neden is None else f"UYARI: {neden}")
    return 0 if neden is None else 1


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    p = argparse.ArgumentParser(description="Beyanname Ön Hazırlık komut aracı")
    alt = p.add_subparsers(dest="komut", required=True)
    alt.add_parser("durum").set_defaults(f=k_durum)
    alt.add_parser("ac").set_defaults(f=k_ac)
    x = alt.add_parser("luca-iptal", help="programdaki Luca işlerini iptal eder (--id yoksa tümü)")
    x.add_argument("--id")
    x.set_defaults(f=k_luca_iptal)
    x = alt.add_parser("yeniden", help="programı kapatıp açar (yeni kod); meşgulse --bekle saniye boşalmasını bekler")
    x.add_argument("--bekle", type=int, default=0)
    x.set_defaults(f=k_yeniden)
    x = alt.add_parser("bekci-yeniden", help="takılan programı (pid) zorla kapatıp yeniden açar (programın bekçisi çağırır)")
    x.add_argument("--pid", type=int, required=True)
    x.set_defaults(f=k_bekci_yeniden)
    alt.add_parser("sorgular").set_defaults(f=k_sorgular)
    x = alt.add_parser("firmalar")
    x.add_argument("arama", nargs="*")
    x.set_defaults(f=k_firmalar)
    for ad, f in (("calistir", k_calistir), ("ozetler", k_ozetler)):
        x = alt.add_parser(ad)
        x.add_argument("--firma", required=True)
        x.add_argument("--ay", type=int, required=True)
        x.add_argument("--yil", type=int, required=True)
        if ad == "calistir":
            x.add_argument("--sorgu", nargs="+", required=True)
            x.add_argument("--gib-yok", action="store_true", help="e-fatura/e-arşiv/e-tebligatta GİB'den yeniden sorgulama (hızlı, eksik olabilir)")
            x.add_argument("--ae-getir-yok", action="store_true", help=AE_GETIR_YOK_YARDIM)
            x.add_argument("--pdf", action="store_true")
            x.add_argument("--bekle", type=int, default=7200)       # AE öncesi GİB'den Getir yön başına 20 dk sürebilir
        x.set_defaults(f=f)
    x = alt.add_parser("kontrol", help="dönemin tüm kural / mutabakat kontrolleri tek adımda (yerel; scripts\\kapanis_kontrol.py)")
    x.add_argument("--firma", required=True)
    x.add_argument("--ay", type=int, required=True)
    x.add_argument("--yil", type=int, required=True)
    x.add_argument("--yaz", action="store_true", help="raporları 02_Raporlar'a yaz (Kapanis Kontrol + her kontrolün ayrıntı MD'si)")
    x.add_argument("--hizli", action="store_true", help="yalnız kapanış maddeleri (zorunlu kontroller atlanır)")
    x.add_argument("--ayrinti", action="store_true", help="✓ satırları dahil tüm çıktı")
    x.add_argument("--zaman-asimi", type=int, default=900)
    x.set_defaults(f=k_kontrol)
    for ad, f in (("toplu", k_toplu), ("indir", k_indir)):
        x = alt.add_parser(ad)
        x.add_argument("--ay", type=int, required=True)
        x.add_argument("--yil", type=int, required=True)
        x.add_argument("--firma", nargs="+", help="kısa ad / klasör / E-Mükellef no; verilmezse sık kullanılan firmalar")
        if ad == "toplu":
            x.add_argument("--sorgu", nargs="+", required=True)
            x.add_argument("--gib-yok", action="store_true")
            x.add_argument("--ae-getir-yok", action="store_true", help=AE_GETIR_YOK_YARDIM)
            x.add_argument("--pdf", action="store_true")
        x.add_argument("--bekle", type=int, default=4 * 3600)
        x.set_defaults(f=f)
    x = alt.add_parser("fatura-cek", help="günlük artımlı fatura çekme: son çekilen günden bugüne (E-Mükellef + Luca GİB'den Getir)")
    x.add_argument("--firma", nargs="+", help="kısa ad / klasör / E-Mükellef no; verilmezse sık kullanılan firmalar")
    x.add_argument("--bekle", type=int, default=4 * 3600)
    x.set_defaults(f=k_fatura_cek)
    x = alt.add_parser("giris-cikis", help="SGK işe giriş / çıkış bildirgeleri, tüm mükellefler (tek firma: calistir --sorgu sgk_giris_cikis)")
    x.add_argument("--ay", type=int, required=True)
    x.add_argument("--yil", type=int, required=True)
    x.add_argument("--bekle", type=int, default=2 * 3600)
    x.set_defaults(f=k_giris_cikis)
    x = alt.add_parser("aktar")
    x.add_argument("--bas", required=True, help="verilme tarihi başlangıcı gg.aa.yyyy")
    x.add_argument("--bit", required=True, help="verilme tarihi bitişi gg.aa.yyyy")
    x.add_argument("--yukle", action="store_true", help="gerçekten yükle (varsayılan: yalnız listele) — yalnız kullanıcı onayıyla")
    x.add_argument("--indir-yok", action="store_true", help="yüklenen beyannameleri firma klasörlerine indirme")
    x.add_argument("--sgk-yok", action="store_true", help="MUHSGK'nın SGK tahakkuk/hizmet belgelerini aktarma")
    x.add_argument("--bekle", type=int, default=2 * 3600)
    x.set_defaults(f=k_aktar)
    x = alt.add_parser("luca", help="programın Luca oturumunda iş (ayrı Chrome açmadan)")
    x.add_argument("islem", choices=["durum", "ekran", "js", "betik", "gcb"],
                   help="gcb: GİB İnternet Vergi Dairesi > Mükellef Dosyası'ndan aylık ihracat Gümrük Çıkış Beyannamesi listesi (giriş bilgisi Luca GİB ŞİRKET "
                        "ekranından okunur; GİB'in resimli doğrulama kodunu KULLANICI ekrandaki küçük pencereye yazar)")
    x.add_argument("--yalniz-bilgi", action="store_true", help="gcb: yalnız Luca'da GİB bilgisi kayıtlı mı diye bakar (GİB'e girmez)")
    x.add_argument("--dosya-sorgulari", action="store_true",
                   help="gcb: aynı girişle Mükellef Dosyası'nın Beyannameler, Tahsilat ve Ekstre sorgularını da çeker (01_Kaynaklar\\GIB)")
    x.add_argument("--firma")
    x.add_argument("--ay", type=int, choices=range(1, 13))
    x.add_argument("--yil", type=int)
    x.add_argument("--aciklama", help="işin amacı (günlüğe yazılır)")
    x.add_argument("--cerceve", help="frm3 (içerik), frm4 (firma), iç içe: frm3>ad ya da frm3>#0")
    x.add_argument("--sayfa", type=int, help="Luca açılır penceresi sırası (0/boş: ana pencere)")
    x.add_argument("--ac", help="ekran: çerçeveyi bu Luca sayfasına götür (ör. 'fisListesi.do?..')")
    x.add_argument("--kod")
    x.add_argument("--kod-dosya")
    x.add_argument("--dosya", help="betik: scripts/luca_betik/<ad>.py")
    x.add_argument("--param", help="JSON ya da @dosya.json (js'de işleve argüman, betikte b.param)")
    x.add_argument("--ad", help="ekran görüntüsü adı")
    x.add_argument("--bekle-sn", type=float, help="sayfa açıldıktan / js'den sonra ekran görüntüsü öncesi bekleme (sn)")
    x.add_argument("--ekran", action="store_true", help="durum/js: ekran görüntüsü de al")
    x.add_argument("--yazma", action="store_true", help="Luca'ya yazar (programda 'Luca yazma izni' açık olmalı)")
    x.add_argument("--diyalog", choices=["kabul", "reddet"], help="Luca onay pencerelerine cevap (kabul yalnız --yazma ile)")
    x.add_argument("--robot", choices=["sgk", "gib530"], help="LucaProxy robotu (localhost:15822). sgk: SGK işleri, --yazma ile; "
                   "betikte yalnız SGK betikleri. gib530: yalnız Luca 'GİB e-Arşiv Entegrasyon' faturasını görüntüle/indir "
                   "(ea530:view/download), --yazma OLMADAN js/ekran ile (kullanıcı kararı 21.12.2026). Luca'nın diğer GİB robot "
                   "işleri kullanılmaz (kullanıcı kararı 11.12.2026)")
    x.add_argument("--zaman-asimi", type=int, default=900, help="sonucu en çok bu kadar bekle (sn)")
    x.add_argument("--oturum", choices=["oto", "ana"], help="ana: programın kendi Luca oturumunda (program boşalınca); "
                   "varsayılan: paralel Luca oturumunda (program meşgulken de; ayrı firmalar aynı anda)")
    x.set_defaults(f=k_luca)
    x = alt.add_parser("mihsap-masaustu", help="Mihsap Desktop durumu / bağlantı portuyla açma")
    x.add_argument("islem", choices=["durum", "baslat"])
    x.add_argument("--yeniden", action="store_true", help="portsuz açıksa nazikçe kapatıp portla açar (kullanıcı onayıyla)")
    x.set_defaults(f=k_mihsap_masaustu)
    x = alt.add_parser("gunluk")
    x.add_argument("satir", nargs="?", type=int, default=25)
    x.set_defaults(f=k_gunluk)
    a = p.parse_args(argv)
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())

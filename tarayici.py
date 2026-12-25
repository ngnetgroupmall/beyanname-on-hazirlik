"""Playwright işçisi: tarayıcıyı ve tüm sorguları TEK bir iş parçacığında çalıştırır.

Arayüz (Tkinter) bu sınıfa yalnız görev gönderir (gonder) ve olayları kuyruktan okur; işçi Tkinter'a dokunmaz.
Olaylar: ("log", metin) ("durum", {emukellef, luca, gorunur}) ("calisiyor", bool) ("klasor", yol) ("ayrinti", metin)
         ("sorgu_durum", {...}) ("mukellefler", liste) ("bitti", {...}) ("gorev_bitti", {sira, gorev})
         ("giris_formu", {captcha, mesaj}) ("giris_kod", {mesaj}) ("giris_sonuc", {durum, mesaj})
         ("luca_giris_sonuc", {durum, mesaj}) ("luca_giris_dogrulama", {resim, mesaj}) ("luca_firmalar", [(sirket_id, ad)])

Tarayıcı varsayılan olarak ARKA PLANDA (penceresiz) çalışır; giriş gerekirse arayüz kendi giriş penceresini gösterir.

Luca: aynı tarayıcıda ayrı pencere. Luca sorguları (luca_sorgu.py) salt okunurdur; Luca oturumu E-Mükellef'ten bağımsızdır
(biri düşerse diğerinin sorguları çalışmaya devam eder). Ayrıntı: LUCA_NOTLARI.md.
"""
import contextlib
from datetime import date
import json
import os
import queue
import re
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

import ayar
import birikim
import cikti
import dokum
import emk_masaustu
import emukellef
import firma_bilgi
import gunluk_cekim
import kdv_kar
import luca
import luca_islem
import luca_kasasi
import luca_sorgu
import mihsap
import mihsap_kasasi
import mihsap_masaustu
import onizleme
import ozet
import takip
import totp_kasasi
import sistem

PROFIL = sistem.veri_klasoru() / "chrome-profil"
LUCA_KIMLIK = PROFIL.parent / "luca_hesap_kimlik.json"  # hesap -> Luca müşteri no (gizli değil; iki hesap karışmasın diye)

# Fatura sorguları: anahtar -> (yön, tür)
FATURA_SORGULARI = {"efatura_gelen": ("gelen", "efatura"), "efatura_giden": ("giden", "efatura"),
                    "earsiv": ("gelen", "earsiv"), "earsiv_giden": ("giden", "earsiv")}

# (anahtar, arayüz adı) — çalışma sırası
SORGULAR = [
    ("beyan", "Önceki dönem KDV1/KDV2 beyanname ve tahakkuk"),
    ("muhsgk", "MUHSGK beyanname ve tahakkuk"),
    ("gecici_kurumlar", "Geçici / kurumlar vergisi beyanname ve tahakkuk"),
    ("sgk6661", emukellef.SGK6661),
    ("sgk_giris_cikis", emukellef.GIRIS_CIKIS),
    ("efatura_gelen", "Gelen E-Faturalar"),
    ("efatura_giden", "Giden E-Faturalar"),
    ("earsiv", "Gelen E-Arşiv Faturalar"),
    ("earsiv_giden", "Giden E-Arşiv Faturalar"),
    ("adina", "E-Arşiv Mükellef Adına Düzenlenenler"),
    ("iptal_itiraz", "E-Arşiv Portal İptal/İtiraz Talepleri"),
    ("kdv2", "KDV 2 Ödeme Sorgulama"),
    ("s109", "109 - Sorumlu Sıfatıyla Ödenen KDV"),
    ("alindi", "Ödeme / Alındı (tüm vergiler)"),
    ("tahsilat", "GİB Tahsilat Bilgileri"),
    ("borc", "Vergi Borcu"),
    ("okc", "Yeni Nesil ÖKC Aylık Satış Rapor Bildirimleri"),
    ("pos", "Toplu POS Sorgulama"),
    ("todeb", "TÖDEB Bilgileri"),
    ("ithalat", "İthalde Ödenen KDV"),
    ("arac", "Araç Bilgisi (mevcut)"),
    ("arac_gecmis", "Araç Bilgisi (geçmiş)"),
    ("arac_alim", "Araç Alım/Satım Bilgileri"),
    ("bildirim", "GİB Bildirimlerim"),
    ("karsit", "Gelen Karşıt İnceleme Tutanakları"),
    ("etebligat", "E-Tebligatlar"),
] + luca_sorgu.SORGULAR + mihsap.SORGULAR

LUCA_SORGULARI = luca_sorgu.ANAHTARLAR
MIHSAP_SORGULARI = mihsap.ANAHTARLAR
EMK_SORGULARI = {k for k, _ in SORGULAR if k not in LUCA_SORGULARI and k not in MIHSAP_SORGULARI}   # E-Mükellef girişi isteyenler

# 'GİB'den yeniden sorgula' seçeneğinin etkilediği sorgular
GIB_GUNCELLENEN = set(FATURA_SORGULARI) | {"adina", "etebligat"}


def chrome_yolu():
    """Kurulu Google Chrome'un yolu (Playwright'ın 'chrome' kanalının baktığı yerler); bulunamazsa None."""
    try:
        return sistem.chrome_yolu()
    except OSError:
        return None
    return None


class Iptal(Exception):
    pass


class LucaOturumYok(Exception):
    """Luca penceresi/oturumu yok ya da çalışma sırasında düştü."""


# ---------------------------------------------------------------- Luca'ya otomatik giriş (05.12.2026, kullanıcı isteği)
# Kayıtlı Luca bilgisi (luca_kasasi) + Authenticator anahtarı (totp_kasasi) ile ana işçi (açılışta / oturum düşünce) ve Luca işçi
# havuzu (luca_havuz.py) aynı yoldan girer. Hesap kilitlenmesin diye: girişler sıralı (GIRIS_KILIDI), her Authenticator kodu
# daha önce kullanılmamış bir zaman adımından, parola reddi / resimli kod / 2 kod reddi otomatik girişi kalıcı durdurur
# (LUCA_OTO["dur"]; programdan elle başarılı Luca girişi sıfırlar), altyapı hatası art arda 2 kez olursa da durur.
class GirisYapilamadi(Exception):
    """Otomatik Luca girişi yapılamadı (metinde giriş bilgisi yok)."""


GIRIS_KILIDI = threading.Lock()
_TOTP_KILIDI = threading.Lock()
_TOTP_KULLANILAN = {}                               # hesap adı -> son kullanılan zaman adımı (ana işçi, havuz ve giriş penceresi ortak)
LUCA_OTO = {"dur": None, "hata": 0}
_LUCA_OTO_KILIDI = threading.Lock()


def _totp_kod(ad, kayit, iptal):
    """Bu hesapta henüz kullanılmamış bir zaman adımının kodu; gerekirse sonraki adımı bekler (kod gönderim anında üretilir)."""
    while True:
        kod, bekle = totp_adim_ayir(ad, kayit)
        if kod is not None:
            return kod
        if iptal():
            raise Iptal()
        time.sleep(min(bekle + 0.3, 31))


def totp_adim_ayir(ad, kayit):
    """Beklemeden: kullanılmamış ve bitmek üzere olmayan adım varsa (kod, 0) — adım kullanıldı sayılır; yoksa (None, beklenecek sn)."""
    with _TOTP_KILIDI:
        simdi = time.time()
        adim = int(simdi // kayit["sure"])
        kalan = totp_kasasi.kalan(kayit, simdi)
        if adim > _TOTP_KULLANILAN.get(ad, -1) and kalan >= 3:    # yalnız daha ileri adım (saat geri alınsa da kod tekrarlanmaz)
            _TOTP_KULLANILAN[ad] = adim
            return totp_kasasi.kod(kayit, simdi), 0
        return None, kalan


def luca_oto_mumkun():
    """Otomatik Luca girişi için kayıtlı parola ve o hesabın Authenticator anahtarı var mı."""
    try:
        m, k, pr = luca_kasasi.oku()
        return bool(pr) and totp_kasasi.oku(totp_kasasi.hesap_adi("luca", m, k)) is not None
    except Exception:
        return False


def luca_oto_sifirla():
    """Programdan elle başarılı Luca girişi: otomatik giriş yeniden serbest."""
    with _LUCA_OTO_KILIDI:
        LUCA_OTO.update(dur=None, hata=0)


def _luca_oto_hata(neden, kalici=False):
    with _LUCA_OTO_KILIDI:
        LUCA_OTO["hata"] += 1
        if kalici or LUCA_OTO["hata"] >= 2:
            LUCA_OTO["dur"] = neden
    return GirisYapilamadi(neden)


# ---------------------------------------------------------------- paralel koşu: Luca şeridi (22.12.2026)
# Bir koşuda Luca sorguları ayrı bir Luca oturumunda (LucaSerit: kendi iş parçacığı + Chrome profili), E-Mükellef/Mihsap sorguları ana
# işçide aynı anda çalışır. Şerit kullanılamazsa koşu eskisi gibi sırayla yürür. Ayar: ayarlar.json 'paralel_kosu' (varsayılan açık).
SERIT_BOSTA_KAPAN = 15 * 60     # boşta kalan şeridin tarayıcısı kapanır
SERIT_CEZA = 15 * 60            # oturumu açılamayan / düşen şerit bu süre denenmez (hesap kilitlenmesin)
SERIT_HAVUZ_SINIRI = 3          # aynı hesapla en çok 4 oturum (ana + 3 işçi) canlıda görüldü: 3 havuz işçisi açıkken şerit açılmaz
SERIT_DUSTU = object()          # calistir(): şeridin Luca oturumu düştü; kalan Luca sorguları ana oturumda sürer
_GIB_KILITLERI = {}             # Luca şirket no -> RLock: aynı firmada GİB'e giden Luca işi iki oturumdan aynı anda yapılmaz
_GIB_KILIT_KILIDI = threading.Lock()


def paralel_kosu_acik():
    v = ayar.ayarlari_oku().get("paralel_kosu", True)
    return str(v).strip().lower() not in ("false", "0", "hayir", "hayır", "kapali", "kapalı")


def havuz_isci_sayisi():
    """Şu an açık Luca havuz işçileri (luca_havuz.LucaIsci iş parçacıkları)."""
    return sum(1 for t in threading.enumerate() if t.name.startswith("luca-isci-"))


class SeritIsi:
    """Koşunun Luca bölümü. İşi İLK alan yürütür: şerit oturumunu açınca alır; ana işçi kendi sorgularını şerit hazır olmadan
    bitirirse o alır (şerit girişi beklenmez, aynı sorgu iki kez çalışmaz)."""

    def __init__(self, islev, kalan):
        self.islev, self.kalan = islev, list(kalan)     # kalan: şeridin çalıştıramadığı, ana işçiye dönen sorgular
        self.durdu = self.hata = self.sahip = None
        self.bitti = threading.Event()
        self._kilit = threading.Lock()

    def al(self, kim):
        with self._kilit:
            if self.sahip is None:
                self.sahip = kim
            return self.sahip == kim


def hizmet(anahtar):
    if anahtar == "mihsap_ent":                     # entegratör listesi Mihsap Desktop'tan (mihsap_masaustu.py, 10.12.2026)
        return "mihsap_md"
    return "luca" if anahtar in LUCA_SORGULARI else "mihsap" if anahtar in MIHSAP_SORGULARI else "emukellef"


def bos_engel():
    return {"emukellef": None, "luca": None, "mihsap": None, "mihsap_md": None}


MIHSAP_OTO = {"dur": None}      # kayıtlı Mihsap bilgisi kabul edilmediyse neden: bilgiler yeniden kaydedilene kadar denenmez


BIRIM = {"beyan": "belge", "muhsgk": "belge", "gecici_kurumlar": "belge", "sgk6661": "aylık kayıt", "sgk_giris_cikis": "bildirge", "efatura_gelen": "fatura", "efatura_giden": "fatura", "earsiv": "fatura",
         "earsiv_giden": "fatura", "adina": "kayıt", "iptal_itiraz": "talep", "kdv2": "ödeme", "s109": "ödeme", "alindi": "ödeme",
         "tahsilat": "satır", "borc": "borç satırı", "okc": "bildirim", "pos": "satır", "todeb": "satır", "ithalat": "kayıt",
         "arac": "araç", "arac_gecmis": "araç", "arac_alim": "kayıt", "bildirim": "bildirim",
         "karsit": "tutanak", "etebligat": "tebligat", **luca_sorgu.BIRIM, **mihsap.BIRIM}


def kisa_sonuc(anahtar, s):
    """Arayüzde sorgunun yanında görünen kısa sonuç: '41 fatura', 'kayıt yok', 'hata'…"""
    d = s["durum"]
    if d != "veri":
        return {"kayit_yok": "kayıt yok", "hata": "hata", "calistirilmadi": "çalıştırılmadı"}.get(d, d)
    if anahtar == "sgk_giris_cikis" and isinstance(s.get("toplam"), int):         # satırlar ay/şube özeti; toplam = bildirge sayısı
        return f"{s['toplam']} bildirge"
    if anahtar in ("pos", "todeb") and isinstance(s.get("toplam"), (int, float)):
        return f"{s['toplam']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    n = len(s.get("satirlar") or [])
    return f"{n} {BIRIM.get(anahtar, 'kayıt')}" if n else "veri var"


def acil_metni(s):
    """Sonuç mesajındaki ACİL uyarısı (yoksa '')."""
    m = s.get("mesaj") or ""
    i = m.find("ACİL")
    return m[i:i + 300] if i >= 0 else ""


def _ekran_disi_konum():
    """Tüm ekranların (sanal masaüstü) solunda, görünmeyen bir konum. -32000 Windows'ta simge durumu koordinatı olduğundan kullanılmaz."""
    try:
        import ctypes
        g = ctypes.windll.user32.GetSystemMetrics
        return g(76) - 1280 - 400, g(77)              # SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN
    except Exception:
        return -5000, 0


# ---------------------------------------------------------------- ekran dışı Chrome: görev çubuğu ve odak (yalnız Windows)
# Luca gizli (headless) tarayıcıda açılmadığından gerçek bir Chrome penceresi ekranın dışında tutulur (bkz. _tarayici_baslat).
# 27.11.2026: o pencere açılırken öne geçiyor (klavye odağını alıyor) ve görev çubuğunda düğmesi çıkıyordu. Aşağıdakiler yalnız
# BU PROGRAMIN açtığı Chrome'un, ekranın dışında duran pencerelerine dokunur.
_PENCERE_SABIT_JS = """(() => {
    // Luca sayfaları yüklenince pencereyi (0,0)'a taşıyıp tam ekran yapıyor (onload: moveTo + resizeTo); ekran dışındaki pencere
    // böyle ekrana geri geliyordu. Yalnız Luca'nın üst belgelerinde, yalnız pencereyi taşıyan/boyutlandıran çağrılar etkisizdir.
    try {
        if (window.top !== window) return;
        const luca = h => /(^|\\.)luca\\.com\\.tr$/.test(h || '');
        let bizim = luca(location.hostname);
        if (!bizim && !location.hostname && window.opener) {
            // Luca'nın window.open ile açtığı pencere önce boş (about:blank) doğar; aynı kökene gidince pencere nesnesi (ve bu
            // betiğin etkisi) korunur, betik yeniden çalışmaz. O yüzden boş pencerede açan sayfaya bakılır.
            try { bizim = luca(window.opener.location.hostname); } catch (e) {}
        }
        if (!bizim) return;
        for (const ad of ['moveTo', 'moveBy', 'resizeTo', 'resizeBy']) window[ad] = function () {};
    } catch (e) {}
})();"""
_U32 = []
_PENCERE_KILIDI = threading.RLock()                 # Luca işçi havuzu: birden çok iş parçacığı pencere stillerine dokunabilir


def _user32():
    with _PENCERE_KILIDI:
        return _user32_kur()


def _user32_kur():
    if not _U32:
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.GetForegroundWindow.restype = wintypes.HWND
        u.SetForegroundWindow.argtypes = u.IsWindow.argtypes = u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetWindowLongW.restype = ctypes.c_long
        u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        _U32.append(u)
    return _U32[0]


def _surec_agaci():
    """Çalışan süreçler: {pid: (üst süreç pid, exe adı küçük harf)} (Toolhelp32); alınamazsa boş sözlük."""
    import ctypes
    from ctypes import wintypes

    class Kayit(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(Kayit)]
    k.Process32FirstW.restype = k.Process32NextW.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k.CreateToolhelp32Snapshot(0x00000002, 0)   # TH32CS_SNAPPROCESS
    if not h or h == ctypes.c_void_p(-1).value:
        return {}
    agac = {}
    try:
        e = Kayit()
        e.dwSize = ctypes.sizeof(Kayit)
        var = k.Process32FirstW(h, ctypes.byref(e))
        while var:
            agac[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile.lower())
            var = k.Process32NextW(h, ctypes.byref(e))
    finally:
        k.CloseHandle(h)
    return agac


def _chrome_pencereleri():
    """Bu programın açtığı Chrome'un (atası bu süreç olan chrome.exe) görünür üst düzey pencereleri: {hwnd: pencerenin sağ kenarı}."""
    import ctypes
    from ctypes import wintypes
    agac, u, ben, bulunan = _surec_agaci(), _user32(), os.getpid(), {}

    def bizim(pid):
        if agac.get(pid, (0, ""))[1] != "chrome.exe":
            return False
        for _ in range(8):                          # chrome.exe -> node.exe (Playwright sürücüsü) -> bu program
            pid = agac.get(pid, (0, ""))[0]
            if pid == ben:
                return True
            if not pid:
                return False
        return False

    def bak(h, _):
        if u.IsWindowVisible(h):
            sinif = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(h, sinif, 64)
            if sinif.value == "Chrome_WidgetWin_1":
                pid = wintypes.DWORD()
                u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if bizim(pid.value):
                    r = wintypes.RECT()
                    if u.GetWindowRect(h, ctypes.byref(r)):
                        bulunan[h] = r.right
        return True
    u.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(bak), 0)
    return bulunan


def _on_pencere():
    """Şu an önde olan pencere (bu programın Chrome'u değilse); Windows dışında / bulunamazsa None."""
    if os.name != "nt":
        return None
    try:
        h = _user32().GetForegroundWindow()
        return h if h and h not in _chrome_pencereleri() else None
    except Exception:
        return None


def _arka_plana_al(onceki=None):
    """Ekranın DIŞINDA duran Chrome pencerelerini görev çubuğundan ve Alt+Tab'dan kaldırır, tıklanınca öne geçmez yapar
    (WS_EX_TOOLWINDOW + WS_EX_NOACTIVATE; stil değişikliği görev çubuğuna gizle/göster ile yansır). Pencerelerden biri öne geçmişse
    odağı `onceki` pencereye geri verir; kullanıcı başka bir pencereye geçtiyse odağa dokunulmaz.
    -> (stili değiştirilen pencere sayısı, odak: True verildi | False verilemedi | None gerekmedi)."""
    if os.name != "nt":
        return 0, None
    with _PENCERE_KILIDI:
        return _arka_plana_al_kilitli(onceki)


def _arka_plana_al_kilitli(onceki):
    u = _user32()
    sanal_sol = u.GetSystemMetrics(76)              # SM_XVIRTUALSCREEN; GetWindowRect ile aynı koordinat sistemi
    pencereler = _chrome_pencereleri()
    on = u.GetForegroundWindow()                    # gizlemeden ÖNCE bakılır (gizlenen pencere önden düşer)
    onde_bizim = on in pencereler and pencereler[on] <= sanal_sol   # yalnız ekran DIŞINDAKİ pencere öne geçtiyse odak geri verilir
                                                                    # (başka işçinin görünür giriş penceresinden odak alınmaz)
    n = 0
    for h, sag in pencereler.items():
        if sag > sanal_sol:                         # ekranda görünen pencereye dokunulmaz
            continue
        ex = u.GetWindowLongW(h, -20)               # GWL_EXSTYLE
        if not ex or ex & 0x80:                     # okunamadı ya da zaten araç penceresi
            continue
        u.ShowWindow(h, 0)                          # SW_HIDE
        try:
            u.SetWindowLongW(h, -20, (ex | 0x80 | 0x08000000) & ~0x40000)       # +TOOLWINDOW +NOACTIVATE -APPWINDOW
        finally:
            u.ShowWindow(h, 4)                      # SW_SHOWNOACTIVATE: stil yazılamasa da pencere geri gösterilir
        if u.GetWindowLongW(h, -20) & 0x80:
            n += 1
    geri = None
    if onde_bizim and onceki and u.IsWindow(onceki) and u.GetForegroundWindow() != onceki:
        geri = bool(u.SetForegroundWindow(onceki))
    return n, geri


class Isci:
    FORM = "#giris_form_load"                       # E-Mükellef giriş formunun yüklendiği kutu

    def __init__(self, olay_kuyrugu: queue.Queue, profil=None, ad="playwright-isci", baslat=True):
        self.olaylar = olay_kuyrugu
        self.profil = Path(profil) if profil else PROFIL      # Luca işçi havuzu her işçiye ayrı profil verir (luca_havuz.py)
        self.gorevler = queue.Queue()
        self.iptal_istendi = threading.Event()
        self.ctx = None
        self.gorunur = False                        # tarayıcı penceresi görünür mü (varsayılan: arka planda)
        self.ekran_disi = False                     # gerçek pencere ama ekranın dışında (Luca için; kullanıcı görmez)
        self.ekran_disi_tercih = True               # E-Mükellef ve Luca için aynı normal Chrome oturumu
        self._tasinan = set()                       # ekran dışına taşınmış Chrome pencere numaraları (CDP windowId)
        self._on, self._on_zaman = None, 0.0        # Chrome öne geçmeden önce öndeki pencere ve kaydedildiği an (odağı geri vermek için)
        self.oturum = None                          # son bilinen E-Mükellef giriş durumu
        self.luca = None                            # son bilinen Luca oturumu (None: bakılmadı)
        self.mihsap = None                          # son bilinen Mihsap oturumu (None: bakılmadı)
        self.luca_liste_alindi = False
        self.liste_alindi = False
        self.acilis_hatasi = None                   # Chrome açılamadıysa son hata (aynı hata günlüğe bir kez yazılır)
        self.son = None                             # son çalıştırmanın durumu ("yalnız hatalıları tekrar dene" için)
        self._luca_onbellek = {}                    # çalışan koşunun Luca kebiri (_calistir_kaydet her koşuda d'ninkine bağlar)
        self.sira = 0                               # gönderilen görev sayacı (arayüz iş parçacığında artar)
        self.iptal_sira = 0                         # bu sıraya kadar gönderilen görevler iptal edildi
        self.luca_hesap = "ana"                     # bu işçinin Luca hesabı (luca_kasasi.HESAPLAR)
        self.salt_okuma = False                     # True: Luca'ya hiçbir şey yazılmaz (GİB'den Getir, ünvan, UTTS kaydı, komut yazması)
        self.yan = None                             # ikinci Luca hesabının oturumu (LucaYanOturum; ilk ihtiyaçta açılır)
        self.serit = None                           # paralel koşunun Luca şeridi (LucaSerit; ilk ihtiyaçta açılır)
        self.onizleme_adi = getattr(self, "onizleme_adi", "Ana")    # canlı önizlemedeki kaynak adı (alt sınıf önceden verebilir)
        self._izleyici = None                       # onizleme.SayfaIzleyici (yalnız bu işçinin iş parçacığında kullanılır)
        if baslat:
            self.thread = threading.Thread(target=self._calis, name=ad, daemon=True)
            self.thread.start()

    # ------------------------------------------------------------ arayüzden çağrılanlar
    def gonder(self, gorev, **kw):
        self.sira += 1
        self.gorevler.put((self.sira, gorev, kw))

    def iptal(self):
        self.iptal_sira = self.sira                 # şu ana kadar gönderilen (kuyrukta bekleyen dahil) her görev
        self.iptal_istendi.set()

    def kapat(self):
        self.iptal()
        self.gonder("kapat")

    # ------------------------------------------------------------ işçi içi
    def _olay(self, tur, veri=None):
        if tur == "log":
            self._onizleme_not(veri)
        self.olaylar.put((tur, veri))

    def _log(self, metin):
        self._olay("log", metin)

    def _iptal_mi(self):
        self._onizleme_esitle()                     # iş sürerken açılıp kapatılan canlı önizleme burada yakalanır (tek sayı karşılaştırması)
        return self.iptal_istendi.is_set()

    # ---- canlı önizleme (onizleme.py; 19.12.2026)
    def _onizleme_not(self, metin):
        if onizleme.DEPO.acik:
            onizleme.DEPO.not_yaz(self.onizleme_adi, metin)

    def _onizleme_gizli(self, url):
        """Giriş ekranları önizlemede gösterilmez (kullanıcı adı/şifre/kod alanları)."""
        u = urlparse(url or "")
        h, yol = (u.hostname or "").lower(), (u.path or "").lower()
        if h == luca.GIRIS_HOST or "login" in yol or "giris" in yol:
            return True
        emk = (urlparse(emukellef.ADRES).hostname or "").lower()
        return bool(emk) and h == emk and self.oturum is not True

    def _onizleme_kur(self, ctx):
        self._izleyici = None
        if not onizleme.destek():
            return
        try:
            iz = onizleme.SayfaIzleyici(self.onizleme_adi, ctx, gizli_mi=self._onizleme_gizli)
            ctx.on("page", iz.bagla)
            for pg in list(ctx.pages):
                iz.bagla(pg)
            self._izleyici = iz
            iz.esitle(zorla=True)
        except Exception as e:
            self._olay("ayrinti", f"Canlı önizleme kurulamadı: {type(e).__name__}")

    def _onizleme_esitle(self):
        """Bu işçinin (ve aynı iş parçacığındaki ikinci Luca oturumunun) izleyicisini depo ayarıyla eşitler. Hata yutulur."""
        yan = self.yan if self.yan is not None and self.yan is not self else None
        for iz in (self._izleyici, getattr(yan, "_izleyici", None)):
            if iz is not None and iz._surum != onizleme.DEPO.surum:
                try:
                    iz.esitle()
                except Exception:
                    pass

    def _onizleme_birak(self):
        iz, self._izleyici = self._izleyici, None
        if iz is not None:
            try:
                iz.birak()
            except Exception:
                pass
        onizleme.DEPO.sil(self.onizleme_adi)

    def _g_onizle(self, sessiz=True):
        """Arayüz önizlemeyi açtı/kapattı/boyutladı: boşta duran işçi de hemen eşitlesin ve o anki görüntüyü versin."""
        self._onizleme_esitle()
        if self.serit is not None:
            self.serit.gonder("onizle")

    def _calis(self):
        try:
            with sync_playwright() as p:
                self.p = p
                while True:
                    sira, gorev, kw = self.gorevler.get()
                    if gorev == "kapat":
                        break
                    sessiz = bool(kw.get("sessiz"))         # arka plan denetimi: düğmeleri kilitlemez, iptali silmez
                    iptalli = sira <= self.iptal_sira       # görev alınmadan önce Durdur'a basılmış
                    if not sessiz:
                        if not iptalli:
                            self.iptal_istendi.clear()
                        self._olay("calisiyor", True)
                        onizleme.DEPO.mesgul_yaz(self.onizleme_adi, True)
                    try:
                        if iptalli and gorev in ("baslat", "tekrar", "verilen_beyanname", "giris_cikis_toplu", "kdv_kar_raporu", "rapor_kaydet", "emk_aktar",
                                                 "firma_bilgi", "gunluk_cek"):
                            self._log("İşlem başlamadan durduruldu.")
                        else:
                            getattr(self, "_g_" + gorev)(**kw)
                    except Iptal:
                        self._log("İşlem iptal edildi.")
                    except Exception as e:
                        if gorev.startswith("giris_y") or gorev in ("giris_kod", "luca_giris", "luca_oto_giris"):   # giriş bilgisi içerebilir: ayrıntı yazılmaz
                            self._log(f"HATA ({gorev}): {type(e).__name__}")
                        else:
                            self._log(f"HATA ({gorev}): {str(e).splitlines()[0]}")
                            self._olay("ayrinti", traceback.format_exc())
                    finally:
                        if not sessiz:
                            onizleme.DEPO.mesgul_yaz(self.onizleme_adi, False)
                            self._olay("gorev_bitti", {"sira": sira, "gorev": gorev})   # hangi görevin bittiği (komut kanalı için)
                            self._olay("calisiyor", False)
                if self.serit is not None:
                    self.serit.gonder("kapat")      # iptal işareti ortak: kapat() onu zaten kurdu
                if self.yan is not None:
                    self.yan._tarayici_kapat()
                self._tarayici_kapat()
                if self.serit is not None:
                    self.serit.thread.join(timeout=4)
        except Exception as e:
            self._log(f"HATA: tarayıcı motoru başlatılamadı: {e}")
            self._olay("calisiyor", False)

    def _tarayici_kapat(self):
        ctx, self.ctx = self.ctx, None
        self._onizleme_birak()                      # bağlam kapanmadan önce (screencast durur, eski kare silinir)
        if ctx is not None:
            try:
                ctx.close()
            except Exception:
                pass

    def _tarayici_baslat(self, gorunur, ekran_disi=False):
        """Chrome'u kalıcı profille açar. Varsayılan arka planda (penceresiz); gorunur=True elle giriş/sorun giderme içindir.
        ekran_disi=True (27.11.2026): gerçek Chrome penceresi ama ekranın dışında — Luca paketi gizli (headless) tarayıcıda
        ssoGiris 500 veriyor; tarayıcı kimliği değiştirilmeden Luca'yı kullanıcıya pencere göstermeden açmanın yolu bu."""
        self.profil.mkdir(parents=True, exist_ok=True)
        ekran_disi = ekran_disi or (self.ekran_disi_tercih and not gorunur)     # Luca gizli tarayıcıda açılmıyor
        if not sistem.WINDOWS and not gorunur:
            ekran_disi = True                       # Linux sunucu: Xvfb'de gerçek pencere (gizli tarayıcıyı Cloudflare reddediyor)
        try:
            if ekran_disi and not gorunur:
                self._on_kaydet()                   # Chrome açılırken öne geçer: odak sonra bu pencereye geri verilir
                sol, ust = _ekran_disi_konum()
                ctx = self.p.chromium.launch_persistent_context(
                    str(self.profil), channel="chrome", headless=False, viewport={"width": 1280, "height": 900},
                    accept_downloads=False, args=[f"--window-position={sol},{ust}", "--window-size=1280,900"], **sistem.chrome_ek())
            elif gorunur:
                ctx = self.p.chromium.launch_persistent_context(
                    str(self.profil), channel="chrome", headless=False, no_viewport=True,
                    accept_downloads=False, args=["--start-maximized"], **sistem.chrome_ek())
            else:
                ctx = self.p.chromium.launch_persistent_context(
                    str(self.profil), channel="chrome", headless=True, viewport={"width": 1280, "height": 900},
                    accept_downloads=False, **sistem.chrome_ek())
        except Exception as e:
            if chrome_yolu() is None:               # başka bilgisayarda en olası neden: Chrome kurulu değil
                raise RuntimeError("Google Chrome bu bilgisayarda kurulu değil (ya da bulunamadı). Chrome'u kurup programı yeniden açın.")
            raise RuntimeError(f"Chrome açılamadı ({str(e).splitlines()[0]}). Programın başka bir kopyası açık olabilir.")

        def kapandi(*_):                            # yalnız GÜNCEL bağlam kapanırsa boşalt (yeniden açılışta eskisi karışmasın)
            if self.ctx is ctx:
                self.ctx = None
                self._izleyici = None               # beklenmeyen kapanış: Playwright çağrısı yapılmadan eski kare silinir
                onizleme.DEPO.sil(self.onizleme_adi)
        ctx.on("close", kapandi)
        self.ctx, self.gorunur, self.ekran_disi = ctx, gorunur, bool(ekran_disi and not gorunur)
        self._onizleme_kur(ctx)                     # canlı önizleme: sayfalar izlenir (önizleme kapalıyken CDP çağrısı yok)
        izin = luca.yerel_ag_izni(ctx)              # LucaProxy (localhost:15822) robot işleri için; yalnız Luca kökenine
        if izin.startswith("HATA"):
            self._olay("ayrinti", f"Luca yerel ağ izni verilemedi (SGK robot işleri çalışmayabilir): {izin}")
        if self.ekran_disi:                         # Luca'nın window.open ile açtığı pencereler de ekran dışına taşınır
            self._tasinan = set()
            try:
                ctx.add_init_script(_PENCERE_SABIT_JS)          # Luca sayfaları pencereyi ekrana geri taşıyamasın
            except Exception as e:
                self._olay("ayrinti", f"Pencere sabitleme betiği eklenemedi: {type(e).__name__}")

            def yeni_pencere(pg):
                self._ekran_disina(pg, ctx)
                self._arka_planda_tut()
            ctx.on("page", yeni_pencere)
            for pg in list(ctx.pages):
                self._ekran_disina(pg, ctx)
            self._arka_planda_tut()
        if gorunur:                                 # teşhis (27.11.2026): Luca paket açılışı isteği, elle ve otomatik girişte karşılaştırılır
            def sso(r):
                try:
                    if "ssoGiris" in r.url and r.request.resource_type == "document":
                        self._olay("ayrinti", f"{time.strftime('%d.%m.%Y %H:%M:%S')} Luca ssoGiris yanıtı {r.status}: {luca.sso_tanisi(r.request)}")
                except Exception:
                    pass
            ctx.on("response", sso)

    # ---- ekran dışı pencere: yerinde, görev çubuğunun dışında ve odaksız kalsın
    def _ekran_disina(self, pg, ctx=None):
        """Sayfanın penceresi ekran dışındaki yerinde değilse oraya taşır (yeni açılan ya da ekrana geri gelmiş pencere). -> taşındı mı"""
        ctx, s = ctx or self.ctx, None
        try:
            s = ctx.new_cdp_session(pg)
            w = s.send("Browser.getWindowForTarget")
            no, b = w["windowId"], w.get("bounds") or {}
            sol, ust = _ekran_disi_konum()
            if b.get("windowState", "normal") == "normal" and b.get("left") == sol and b.get("top") == ust:
                return False
            if b.get("windowState", "normal") != "normal":
                s.send("Browser.setWindowBounds", {"windowId": no, "bounds": {"windowState": "normal"}})
            s.send("Browser.setWindowBounds", {"windowId": no, "bounds": {"left": sol, "top": ust, "width": 1280, "height": 900}})
            yeni = s.send("Browser.getWindowBounds", {"windowId": no})["bounds"]
            self._olay("ayrinti", f"Ekran dışı pencere {no}: sol={yeni.get('left')} üst={yeni.get('top')} durum={yeni.get('windowState')}"
                       + (f" (ekrana dönmüştü: sol={b.get('left')} üst={b.get('top')})" if no in self._tasinan else ""))
            self._tasinan.add(no)
            return True
        except Exception as e:
            self._olay("ayrinti", f"Pencere ekran dışına taşınamadı: {type(e).__name__}: {str(e)[:120]}")
            return False
        finally:
            if s is not None:
                try:
                    s.detach()
                except Exception:
                    pass

    def _on_kaydet(self):
        """Şu an öndeki pencereyi (bu programın Chrome'u değilse) hatırlar; ekran dışı Chrome öne geçerse odak ona geri verilir."""
        h = _on_pencere()
        if h:
            self._on, self._on_zaman = h, time.time()

    def _arka_planda_tut(self):
        """Ekran dışı modda Chrome pencereleri görev çubuğunda görünmez; öne geçtiyse odak az önce (30 sn) kaydedilen pencereye döner."""
        if not self.ekran_disi:
            return
        try:
            n, geri = _arka_plana_al(self._on if time.time() - self._on_zaman < 30 else None)
            if n or geri is not None:
                self._olay("ayrinti", f"Ekran dışı Chrome: {n} pencere görev çubuğundan kaldırıldı; odak "
                           + {True: "önceki pencereye geri verildi", False: "geri verilemedi", None: "değişmedi"}[geri])
        except Exception as e:
            self._olay("ayrinti", f"Ekran dışı Chrome arka plana alınamadı: {type(e).__name__}: {str(e)[:120]}")

    def _ekran_disi_denetle(self):
        """Ekran dışı modda tüm pencereleri yeniden denetler (Luca paketi açıldıktan sonra ve arka plan denetiminde)."""
        if not self.ekran_disi or self.ctx is None:
            return
        for pg in self._acik_sayfalar():
            self._ekran_disina(pg)
        self._arka_planda_tut()

    def _acik_sayfalar(self):
        return [p for p in self.ctx.pages if not p.is_closed()] if self.ctx else []

    def _durum_bildir(self):
        self._olay("durum", {"emukellef": self.oturum, "luca": self.luca, "mihsap": self.mihsap, "gorunur": self.gorunur,
                             "luca2": (self.yan.luca if self.yan.ctx is not None else (False if self.yan.luca else self.yan.luca))
                             if self.yan is not None else None})

    # ---- ikinci Luca hesabı (15.12.2026): ayrı profilde, bu işçinin iş parçacığında çalışan yan oturum
    def _yan_al(self):
        if self.yan is None:
            self.yan = LucaYanOturum(self)
        self.yan._luca_onbellek = self._luca_onbellek          # aynı koşunun kebir önbelleği
        return self.yan

    def _luca_hedef(self, f):
        """Firmanın Luca hesabına göre Luca işini yapacak oturum: ana işçi ya da ikinci hesabın yan oturumu."""
        return self._yan_al() if (f or {}).get("luca_hesap") == "ikinci" else self

    # ---- paralel koşu: Luca şeridi (22.12.2026)
    def _serit_kur(self):
        return LucaSerit(self)

    def _serit_al(self, f):
        """-> (şerit | None, neden). Neden doluysa koşu sırayla yürür; None + '' = ayar kapalı (günlüğe yazılmaz)."""
        if not paralel_kosu_acik():
            return None, ""
        if (f or {}).get("luca_hesap") == "ikinci":
            return None, "firma ikinci Luca hesabında"
        if str(ayar.ayarlari_oku().get("luca_isci_sayisi", "")).strip() == "0":
            return None, "paralel Luca oturumu Ayarlar'da kapalı"
        s = self.serit
        if s is not None and not s.thread.is_alive():
            s = self.serit = None
        if s is not None and time.monotonic() < s.ceza:
            return None, s.ceza_neden
        if s is None or s.ctx is None:              # yeni oturum gerekecek
            if LUCA_OTO["dur"]:
                return None, f"otomatik Luca girişi durduruldu ({LUCA_OTO['dur']})"
            if not luca_oto_mumkun():
                return None, "kayıtlı Luca giriş bilgisi ya da Authenticator anahtarı yok"
            if havuz_isci_sayisi() >= SERIT_HAVUZ_SINIRI:
                return None, f"{SERIT_HAVUZ_SINIRI} paralel Luca oturumu zaten açık"
        if s is None:
            s = self.serit = self._serit_kur()
        return s, ""

    @contextlib.contextmanager
    def _gib_sirasi(self, sid):
        """Aynı firmada Luca üzerinden GİB'e giden iş (GİB'den Getir, belge XML'i, e-SMM, UTTS) aynı anda tek oturumdan yapılır; öbürü
        bekler ve sonra ortak getirme önbelleğini kullanır. Tek oturumda (sırayla koşuda) beklemesizdir. İptalde luca.Iptal."""
        with _GIB_KILIT_KILIDI:
            kilit = _GIB_KILITLERI.setdefault(str(sid), threading.RLock())
        bas, yazildi = time.monotonic(), False
        while not kilit.acquire(timeout=0.5):
            if self._iptal_mi():
                raise luca.Iptal("İptal edildi.")
            if not yazildi:
                yazildi = True
                self._log("  Bu firmanın öbür Luca oturumundaki GİB işi bekleniyor…")
            self._luca_canli()
        self._gib_bekleme = self.__dict__.get("_gib_bekleme", 0.0) + time.monotonic() - bas
        try:
            yield
        finally:
            kilit.release()

    def _luca_kontrol(self):
        """Luca oturumu açık mı: uygulama penceresi var ve salt okunur dönem sorgusu cevap veriyor (oturumu da canlı tutar)."""
        try:
            if self.ctx is None or luca.luca_sayfasi(self.ctx) is None:
                return False
            return bool(luca.oturum_var_mi(self.ctx)[0])
        except Exception:
            return False

    def _luca_canli(self, aralik=240):
        """Uzun koşuda Luca ekranı zaman aşımına düşmesin (21.12.2026): Luca'nın ekran sayacı yalnız frm3'te sayfa açılınca ya da
        'Yenile' ile sıfırlanır; E-Mükellef sorguları sürerken 30. dakikada ekran parola ister ve firma değiştirilemez. En çok
        `aralik` saniyede bir Luca'nın kendi oturum yenilemesi çağrılır (tek hafif istek; hata vermez)."""
        try:
            if self.ctx is None or time.monotonic() - self.__dict__.get("_luca_canli_t", 0) < aralik:
                return
            pg = luca.luca_sayfasi(self.ctx)
            if pg is not None and pg.frame(name="frm4") is not None and luca.engel_bak(pg) != "parola":
                luca.engel_kaldir(pg, self._log)    # uyarı penceresi çıkmışsa 'Yenile'
                luca.oturum_yenile(pg)
                self._luca_canli_t = time.monotonic()
        except Exception:
            pass

    def _luca_kilitli_kapat(self):
        """Zaman aşımıyla kilitlenmiş (parola isteyen) Luca penceresini kapatır: yeniden girişte paket yeni pencerede açılsın.
        Kilit ekranına parola YAZILMAZ; kayıtlı bilgiyle normal giriş yolu kullanılır. -> kapatıldı mı."""
        kapandi = False
        try:
            for pg in list(self.ctx.pages) if self.ctx is not None else []:
                if (not pg.is_closed() and luca.HOST_DESENI.fullmatch(urlparse(pg.url).hostname or "")
                        and pg.frame(name="frm4") is not None and luca.engel_bak(pg) == "parola"):
                    pg.close()
                    kapandi = True
        except Exception:
            pass
        if kapandi:
            self._log("Luca ekranı zaman aşımıyla kilitlenmişti; pencere kapatıldı, oturum yeniden açılacak.")
        return kapandi

    def _luca_kimlik_denetle(self):
        """İki Luca hesabı karışmasın (15.12.2026): her hesabın Luca menüsündeki müşteri numarası ilk bağlanışta LUCA_KIMLIK'e yazılır;
        bu oturum öbür hesabın numarasıyla açıksa False (yanlış hesap). Numara okunamazsa None (engellemez)."""
        try:
            mid = luca._musteri_id(luca.luca_sayfasi(self.ctx))
        except Exception:
            return None
        try:
            veri = json.loads(LUCA_KIMLIK.read_text(encoding="utf-8"))
            veri = veri if isinstance(veri, dict) else {}
        except (OSError, ValueError):
            veri = {}
        diger = "ikinci" if self.luca_hesap == "ana" else "ana"
        if veri.get(diger) == mid:
            self._log(f"UYARI: {'Luca ikinci hesap' if self.luca_hesap == 'ikinci' else 'Ana Luca'} oturumu öbür hesapla açılmış "
                      f"(müşteri no {mid}); bu oturum kullanılmayacak. Doğru hesapla yeniden giriş yapın.")
            return False
        if veri.get(self.luca_hesap) != mid:
            veri[self.luca_hesap] = mid
            try:
                LUCA_KIMLIK.parent.mkdir(parents=True, exist_ok=True)
                LUCA_KIMLIK.write_text(json.dumps(veri), encoding="utf-8")
            except OSError:
                pass
        return True

    def _luca_guncelle(self, sessiz=False):
        """Luca durumunu yeniden hesaplar; değiştiyse günlüğe yazar, ilk bağlanışta firma listesini arayüze gönderir."""
        yeni = self._luca_kontrol()
        if yeni and self.luca is not True and self._luca_kimlik_denetle() is False:
            yeni = False
        if yeni != self.luca and (yeni or self.luca):          # None -> False (hiç girilmemiş) sessiz geçer
            etiket = "Luca (ikinci hesap)" if self.luca_hesap == "ikinci" else "Luca"
            self._log(f"{etiket}: bağlandı." if yeni else f"{etiket} oturumu kapandı; Luca sorguları için yeniden giriş gerekir.")
        self.luca = yeni
        if not yeni:
            self.luca_liste_alindi = False          # yeniden girişte (başka hesap olabilir) firma listesi tazelenir
        if yeni and not self.luca_liste_alindi:
            try:
                self._olay("luca_firmalar", luca.firma_listesi(luca.luca_sayfasi(self.ctx)))
                self.luca_liste_alindi = True
            except Exception as e:
                if not sessiz:
                    self._log(f"UYARI: Luca firma listesi alınamadı ({str(e).splitlines()[0]}).")
        return yeni

    def _acik_mi(self):
        """Tarayıcıya gerçek bir çağrı yaparak açık olduğunu doğrular (kullanıcı pencereyi kapatmış olabilir)."""
        if self.ctx is None:
            return False
        try:
            self.ctx.cookies(emukellef.ADRES)
            if not self._acik_sayfalar():
                raise RuntimeError("açık sayfa yok")
            return True
        except Exception:
            self._tarayici_kapat()
            return False

    def _g_tarayici_ac(self, gorunur=False, hizmet_adi="emukellef", ekran_disi=False):
        if ekran_disi:                              # açılışta Luca'ya otomatik girilecek: baştan ekran dışı (sonra yeniden başlatılmaz)
            self.ekran_disi_tercih = True
        acik = self._acik_mi()
        if acik and (self.gorunur != gorunur or (not gorunur and self.ekran_disi_tercih and not self.ekran_disi)):
            # mod değişimi: aynı profil iki kez açılamaz, önce kapat
            if self.luca:
                self._log("Not: tarayıcı yeniden açıldığı için Luca oturumu kapanır; Luca sorgusu için yeniden giriş yapılır.")
            self._tarayici_kapat()
            acik = False
        if not acik:
            self._tarayici_baslat(gorunur)
            self._log("Tarayıcı penceresi açıldı." if gorunur else "Tarayıcı arka planda açıldı.")
        if gorunur and hizmet_adi == "luca":        # Luca'ya elle giriş: giriş sayfası ayrı sekmede açılır
            try:
                pg = luca._giris_sayfasi(self.ctx)
                if luca.portal_sayfasi(self.ctx) is None and luca.luca_sayfasi(self.ctx) is None:
                    pg.goto(luca.LUCA_GIRIS, timeout=60_000)
                pg.bring_to_front()
                self._log("Luca'ya açılan pencerede giriş yapıp 'LUCA MALİ MÜŞAVİR PAKETİ'ni açın; program Luca'yı kendiliğinden algılar.")
            except Exception as e:
                self._log(f"UYARI: Luca giriş sayfası açılamadı ({str(e).splitlines()[0]}).")
        elif gorunur:
            sayfalar = self._acik_sayfalar()
            emk = next((p for p in sayfalar if p.url.startswith(emukellef.ADRES)), None)
            if emk is None:
                emk = next((p for p in sayfalar if p.url in ("about:blank", "")), None) or self.ctx.new_page()
                try:
                    emk.goto(emukellef.YONETIM + "dashboard", timeout=60_000)
                except Exception as e:
                    self._log(f"UYARI: E-Mükellef açılamadı ({str(e).splitlines()[0]}). Adresi pencerede elle açın.")
            try:
                emk.bring_to_front()
            except Exception:
                pass
        self._g_giris_kontrol()

    def _g_giris_kontrol(self, sessiz=False):
        if not self._acik_mi():
            try:
                self._tarayici_baslat(False)        # kapanmışsa arka planda yeniden aç
                if not sessiz:
                    self._log("Tarayıcı arka planda açıldı.")
            except Exception as e:
                self.oturum = self.luca = None
                self.gorunur = False
                self._durum_bildir()
                if not sessiz or str(e) != self.acilis_hatasi:      # arka plan denetiminde de ilk hata günlüğe yazılır
                    self._log(f"HATA: {e}")
                self.acilis_hatasi = str(e)
                return
        self.acilis_hatasi = None
        emk = emukellef.oturum_var_mi(self.ctx)
        degisti = emk != self.oturum
        self.oturum = emk
        self._luca_guncelle(sessiz=sessiz)
        if self.yan is not None and self.yan.ctx is not None:
            try:
                self.yan._luca_guncelle(sessiz=True)
                self.yan._ekran_disi_denetle()
            except Exception:
                pass
        self._ekran_disi_denetle()                  # yedek: ekran dışı pencere ekrana dönmüş / görev çubuğuna çıkmışsa düzeltilir
        self._durum_bildir()
        if not sessiz or degisti:
            if not emk and emukellef.son_engel:     # giriş sorunu değil: Cloudflare programın isteklerini engelliyor
                self._log(f"E-Mükellef: ERİŞİM ENGELLİ — {emukellef.son_engel}")
            else:
                self._log(f"E-Mükellef: {'giriş yapıldı' if emk else 'GİRİŞ GEREKLİ'}")
        if emk and (not sessiz or not self.liste_alindi):
            try:
                liste = emukellef.mukellef_listesi(self.ctx)
                self._olay("mukellefler", liste)
                self.liste_alindi = True
                if not sessiz:
                    self._log(f"Firma listesi güncellendi: {len(liste)} aktif mükellef.")
            except emukellef.OturumYok as e:
                self._log(f"HATA: {e}")
            except Exception as e:
                self._log(f"UYARI: firma listesi alınamadı ({str(e).splitlines()[0]}); kayıtlı liste kullanılıyor.")

    def _g_emk_cikis(self):
        """E-Mükellef oturumunu kapatır: yalnız E-Mükellef çerezleri silinir (Luca oturumuna ve kayıtlı şifreye dokunulmaz)."""
        if not self._acik_mi():
            self._tarayici_baslat(False)
        host = (urlparse(emukellef.ADRES).hostname or "").lower()
        alanlar = [host] + ([ayar.EMUKELLEF_ALANI] if host.endswith("." + ayar.EMUKELLEF_ALANI) else [])
        self.ctx.clear_cookies(domain=re.compile("|".join(r"^\.?" + re.escape(a) + "$" for a in alanlar if a)))
        for s in self._acik_sayfalar():             # açık E-Mükellef sekmesi eski oturumun sayfasında kalmasın
            if (urlparse(s.url).hostname or "").lower() == host:
                try:
                    s.goto(emukellef.YONETIM + "giris", timeout=30_000)
                except Exception:
                    pass
        self.liste_alindi = False                   # yeniden girişte firma listesi tekrar alınsın
        self._g_giris_kontrol()
        self._log("E-Mükellef oturumu kapatıldı." if not self.oturum else "UYARI: E-Mükellef çıkışı tamamlanamadı; oturum hâlâ açık.")

    # ------------------------------------------------------------ program içinden giriş (tarayıcı arka plandayken)
    # Program captcha ÇÖZMEZ: resmi kullanıcıya gösterir, kullanıcının yazdığını forma yazar. Şifre/kodlar günlüğe yazılmaz.
    def _giris_sayfa(self):
        """E-Mükellef'in kendi sekmesi; yoksa boş sekme ya da yeni sekme (Luca pencerelerine dokunulmaz)."""
        s = self._acik_sayfalar()
        emk = next((p for p in s if p.url.startswith(emukellef.ADRES)), None)
        if emk is not None:
            return emk
        return next((p for p in s if p.url in ("about:blank", "")), None) or self.ctx.new_page()

    # ------------------------------------------------------------ Luca girişi (bilgileri kullanıcı programa girer)
    # Luca ek kod isterse (iki aşamalı doğrulama kapalıyken güvenlik kodu) program ÇÖZMEZ: görüntüyü kullanıcıya gösterir,
    # kullanıcının yazdığını forma yazar (kod=...). Robot doğrulaması isterse tarayıcıda elle giriş önerilir.
    def _luca_paketi_dene(self):
        """Önceki girişten kalan ortak ekran açıksa paketi yeniden açmayı dener (tek kısa deneme); olmazsa False."""
        try:
            self._log("Luca ortak ekranı açık; Luca Mali Müşavir Paketi yeniden açılıyor…")
            self._on_kaydet()                       # paket yeni pencerede açılır ve öne geçer: odak geri verilecek pencere
            luca.uygulama_ac(self.ctx, deneme_sayisi=1, bekle_sn=20, gunluk=self._log)
            return self._luca_kontrol()
        except Exception:
            return False
        finally:
            self._ekran_disi_denetle()

    def _luca_oto_oturum(self):
        """Açık tarayıcıda Luca oturumu yoksa kayıtlı bilgi + Authenticator ile girer; olmazsa GirisYapilamadi (ana işçi ve havuz ortak)."""
        if self._luca_kontrol():
            return
        self._luca_kilitli_kapat()
        if luca.portal_sayfasi(self.ctx) is not None and self._luca_paketi_dene():
            return
        if LUCA_OTO["dur"]:
            raise GirisYapilamadi(f"otomatik Luca girişi durduruldu ({LUCA_OTO['dur']}); programdan 'Luca girişi' ile elle girin")
        m, k, pr = luca_kasasi.oku()
        if not pr:
            raise GirisYapilamadi("kayıtlı Luca giriş bilgisi yok (programın Luca giriş penceresinde bilgileri kaydedin)")
        gizli = (m, k, pr)
        with GIRIS_KILIDI:
            if self._iptal_mi():
                raise Iptal()
            if LUCA_OTO["dur"]:                     # kilit beklenirken başka giriş durdurmuş olabilir
                raise GirisYapilamadi(f"otomatik Luca girişi durduruldu ({LUCA_OTO['dur']})")
            self._log("Luca oturumu açılıyor (otomatik)…")
            try:
                self._luca_oto_gonder(m, k, pr, gizli)
            except (GirisYapilamadi, Iptal):
                raise
            except Exception as e:                  # giriş gönderildikten sonra tarayıcı hatası: ortak sayaçta BİR kez sayılır
                ilk = str(e).splitlines()[0][:160] if str(e) else ""
                raise _luca_oto_hata(f"{type(e).__name__}: " + luca._ayikla(ilk, gizli)) from None
        self._ekran_disi_denetle()
        if not self._luca_kontrol():
            raise _luca_oto_hata("Luca açıldı ama oturum doğrulanamadı")
        with _LUCA_OTO_KILIDI:
            LUCA_OTO["hata"] = 0

    def _luca_oto_gonder(self, m, k, pr, gizli):
        """GIRIS_KILIDI altında çağrılır: giriş formu + Authenticator + paket açma."""
        durum, mesaj = luca.giris_yap(self.ctx, m, k, pr)
        deneme = 0
        while durum == "dogrulama":
            if not (isinstance(mesaj, dict) and mesaj.get("iki_asamali")):
                raise _luca_oto_hata("Luca resimli güvenlik kodu istiyor", kalici=True)
            ad = totp_kasasi.hesap_adi("luca", m, k)
            kayit = totp_kasasi.oku(ad)
            if kayit is None:
                raise _luca_oto_hata("Luca Authenticator anahtarı kayıtlı değil", kalici=True)
            if deneme >= 2:
                raise _luca_oto_hata("Authenticator kodu iki kez kabul edilmedi", kalici=True)
            deneme += 1
            kod = _totp_kod(ad, kayit, self._iptal_mi)
            if self._iptal_mi():
                raise Iptal()
            durum, mesaj = luca.giris_kod(self.ctx, m, k, pr, kod, yeniden_baslat=False)
        if durum in ("hata", "robot"):
            raise _luca_oto_hata("Luca girişi kabul edilmedi: " + luca._ayikla(str(mesaj)[:160], gizli), kalici=True)
        if durum != "tamam":
            raise _luca_oto_hata(f"Luca girişi {durum}: " + luca._ayikla(str(mesaj)[:160], gizli))
        self._on_kaydet()
        luca.uygulama_ac(self.ctx, gunluk=self._log)

    def _g_luca_oto_giris(self):
        """Açılışta / oturum düşünce: kayıtlı bilgi + Authenticator ile Luca'ya otomatik giriş. Sonuç 'luca_oto_sonuc' olayıyla."""
        durum, mesaj = "tamam", ""
        try:
            if not self._luca_kontrol():
                if not self._acik_mi() or not (self.gorunur or self.ekran_disi):
                    self._tarayici_kapat()          # gizli (headless) tarayıcıda Luca açılmıyor: ekran dışı gerçek pencere
                    self.ekran_disi_tercih = True
                    self._tarayici_baslat(False, ekran_disi=True)
                self._luca_oto_oturum()
                self._log("Luca: otomatik giriş yapıldı.")
        except Iptal:
            durum, mesaj = "hata", "iptal edildi"
        except GirisYapilamadi as e:
            durum, mesaj = "hata", str(e)
        except Exception as e:
            ilk = str(e).splitlines()[0][:200] if str(e) else ""
            durum = "hata"
            mesaj = str(_luca_oto_hata(f"{type(e).__name__}: " + luca._ayikla(ilk, tuple(x for x in luca_kasasi.oku() if x))))
        finally:
            try:
                self._ekran_disi_denetle()
            except Exception:
                pass
            self._luca_guncelle(sessiz=True)
            self._durum_bildir()
        if durum != "tamam":
            self._log(f"Luca otomatik girişi yapılamadı: {mesaj}")
        self._olay("luca_oto_sonuc", {"durum": durum, "mesaj": mesaj, "durdu": LUCA_OTO["dur"]})

    def _g_luca_giris(self, musteri_no, kullanici, parola, kod=None, gorunur=False, hesap="ana"):
        """gorunur=False (27.11.2026): giriş önce arka plandaki (gizli) tarayıcıda denenir — 19.11'deki 'gizli tarayıcıda paket 500'
        bulgusu girişin fill() ile yapılmasından olabilir. Paket açılmazsa sonuçta 'gizli_basarisiz' döner; arayüz görünür pencerede
        yeniden dener. gorunur=True: giriş görünür pencerede yapılır (açık tarayıcı gizliyse kapatılıp görünür açılır)."""
        if hesap == "ikinci" and self.luca_hesap != "ikinci":       # ikinci hesap: yan oturumda (ayrı profil)
            return self._yan_al()._g_luca_giris(musteri_no, kullanici, parola, kod=kod, gorunur=gorunur)
        gizli = (musteri_no, kullanici, parola, kod)
        asama = "tarayıcı"
        try:
            if gorunur and (not self._acik_mi() or not self.gorunur):
                self._tarayici_kapat()
                self._tarayici_baslat(True)
                self._log("Luca girişi için tarayıcı penceresi açıldı.")
            elif not gorunur and (not self._acik_mi() or not (self.gorunur or self.ekran_disi)):
                self._tarayici_kapat()              # gizli (headless) tarayıcıda Luca paketi açılmıyor: ekran dışı gerçek pencere
                self.ekran_disi_tercih = True
                self._tarayici_baslat(False, ekran_disi=True)
                self._log("Luca girişi için tarayıcı arka planda açıldı (pencere ekranın dışında).")
            if self._luca_kontrol():
                durum, mesaj = "tamam", ""
            elif kod is None and luca.portal_sayfasi(self.ctx) is not None and self._luca_paketi_dene():
                durum, mesaj = "tamam", ""          # ortak ekran hâlâ açıktı: yeniden giriş (ve kod) gerekmedi
            else:
                if kod is None:
                    asama = "giriş formu"
                    durum, mesaj = luca.giris_yap(self.ctx, musteri_no, kullanici, parola)
                else:
                    asama = "kod gönderme"
                    durum, mesaj = luca.giris_kod(self.ctx, musteri_no, kullanici, parola, kod)
                self._olay("ayrinti", f"{time.strftime('%d.%m.%Y %H:%M:%S')} Luca giriş süreleri ({asama}): {luca.sure_ozeti() or '-'}")
                if durum == "dogrulama":            # kullanıcıdan kod beklenir
                    self._log("Luca girişi: Luca güvenlik/doğrulama kodu istiyor.")
                    self._olay("ayrinti", "Luca doğrulama sayfası yapısı (değer içermez): " + str(mesaj.get("yapi", "")))
                    self._durum_bildir()            # tarayıcı görünür açıldı
                    self._olay("luca_giris_dogrulama", {"resim": mesaj["resim"], "mesaj": mesaj.get("mesaj", ""),
                                                        "iki_asamali": bool(mesaj.get("iki_asamali"))})
                    return
                if durum == "robot":
                    durum = "hata"
                if durum == "tamam":
                    asama = "Luca paketini açma (giriş kabul edildi)"
                    self._log("Luca girişi kabul edildi; Luca Mali Müşavir Paketi açılıyor…")
                    self._on_kaydet()               # paket yeni pencerede açılır ve öne geçer: odak geri verilecek pencere
                    t_paket = time.perf_counter()
                    luca.uygulama_ac(self.ctx, gunluk=self._log)
                    self._olay("ayrinti", f"{time.strftime('%d.%m.%Y %H:%M:%S')} Luca paketi {time.perf_counter() - t_paket:.1f} sn'de açıldı.")
            self._log("Luca girişi: " + {"tamam": "başarılı.", "hata": "kabul edilmedi.", "belirsiz": "sonuç anlaşılamadı."}[durum])
            if durum == "belirsiz":                 # tanı (giriş bilgisi içermez) günlük dosyasına
                self._olay("ayrinti", "Luca giriş tanısı: " + str(mesaj))
            self._luca_guncelle()
            if durum == "tamam" and not self.luca:
                durum, mesaj = "belirsiz", "Luca açıldı ama oturum doğrulanamadı. 'Tarayıcıda elle giriş' ile deneyin."
            self._durum_bildir()
            self._olay("luca_giris_sonuc", {"durum": durum, "mesaj": mesaj})
        except Exception as e:
            m = luca._ayikla(str(e).splitlines()[0] if str(e) else type(e).__name__, gizli)
            self._luca_guncelle(sessiz=True)
            self._durum_bildir()
            gizli_basarisiz = asama.startswith("Luca paketini açma") and not self.gorunur
            if gizli_basarisiz:
                self._log("Luca paketi arka planda (ekran dışı pencerede) açılmadı; görünür pencerede yeniden denenecek.")
                self._olay("ayrinti", f"Gizli tarayıcıda Luca paketi: {m}")
            else:
                self._log(f"HATA: Luca girişi tamamlanamadı (aşama: {asama}): {m}")
            self._olay("luca_giris_sonuc", {"durum": "hata", "mesaj": f"Luca girişi yapılamadı (aşama: {asama}): {m}",
                                            "gizli_basarisiz": gizli_basarisiz})
        finally:
            self._ekran_disi_denetle()              # paket penceresi yerinde, görev çubuğunun dışında ve odaksız kalsın

    def _captcha_al(self, sayfa):
        sayfa.wait_for_selector("#captcha-image", state="visible", timeout=30_000)
        sayfa.wait_for_function("() => { const i = document.querySelector('#captcha-image'); return i && i.complete && i.naturalWidth > 0 }",
                                timeout=30_000)
        return sayfa.locator("#captcha-image").screenshot()

    def _g_giris_formu(self, mesaj=""):
        """Giriş sayfasını (yeniden) yükler ve captcha resmini arayüze gönderir."""
        try:
            if not self._acik_mi():
                self._tarayici_baslat(False)
            if emukellef.oturum_var_mi(self.ctx):
                self._olay("giris_sonuc", {"durum": "tamam"})
                self._g_giris_kontrol()
                return
            if emukellef.son_engel:                 # Cloudflare engeli: giriş sayfası 30 sn beklenip "zaman aşımı" denmesin
                self._olay("giris_sonuc", {"durum": "hata", "mesaj": emukellef.son_engel})
                return
            sayfa = self._giris_sayfa()
            yanit = sayfa.goto(emukellef.YONETIM + "giris", timeout=60_000)
            if yanit and emukellef._bot_engeli_mi(yanit):
                self._olay("giris_sonuc", {"durum": "hata", "mesaj": emukellef.ENGEL_MESAJI})
                return
            self._olay("giris_formu", {"captcha": self._captcha_al(sayfa), "mesaj": mesaj})
        except Exception as e:
            self._olay("giris_sonuc", {"durum": "hata", "mesaj": f"Giriş sayfası açılamadı: {str(e).splitlines()[0]}"})

    # Sayfa içi yardımcılar. Doldurulabilir alan: görünür, etkin, yazılabilir giriş (düğme / işaret kutusu değil).
    # Giriş formunun (1. adım) alanları: kul_adi, sifre, captcha. Bunların dışındaki doldurulabilir alan = doğrulama kodu kutusu adayı.
    _JS_YARDIMCI = """
        const gorunur = e => { const s = getComputedStyle(e);
            return s.display !== 'none' && s.visibility !== 'hidden' && !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length); };
        const yazilir = i => !['hidden', 'submit', 'button', 'checkbox', 'radio', 'file', 'image', 'reset'].includes(i.type)
            && !i.disabled && !i.readOnly && gorunur(i);
        const giris_alani = i => ['kul_adi', 'sifre', 'captcha'].includes(i.name);
    """
    _FORM_DURUMU = "(kutu) => {" + _JS_YARDIMCI + """
        const k = document.querySelector(kutu);
        if (!k) return {giris: false, kod: 0, uyari: '', hata: '', metin: ''};
        const girdiler = [...k.querySelectorAll('input')].filter(yazilir);
        const metin = s => [...k.querySelectorAll(s)].filter(gorunur).map(e => e.innerText.trim()).filter(Boolean).join(' ');
        return {giris: girdiler.some(i => i.name === 'sifre' || i.name === 'captcha'), kod: girdiler.filter(i => !giris_alani(i)).length,
                uyari: metin('.form-msg, .alert'), hata: metin('.form-msg.alert-danger, .alert-danger'),
                metin: k.innerText.replace(/\\s+/g, ' ').trim()};
    }"""
    _KOD_ADAYI = "(i) => {" + _JS_YARDIMCI + " return yazilir(i) && !giris_alani(i); }"
    _FORM_YAPISI = """(kutu) => {
        const k = document.querySelector(kutu);
        if (!k) return '';
        const f = k.querySelector('form');
        const yol = f && f.action ? new URL(f.action, location.href).pathname : '';
        return 'action=' + yol + '; ' + [...k.querySelectorAll('input, button, select, a')].map(e => e.tagName.toLowerCase() + ':' +
            (e.type || '') + ':' + (e.name || '') + ':' + (e.id || '') + (e.maxLength > 0 ? ':max' + e.maxLength : '')).join(', ');
    }"""

    @staticmethod
    def _yanit_coz(j):
        """Sitenin form eklentisinin okuduğu iki yanıt biçimi -> (başarı: True | False | 'no_action' | None (bilinmiyor), mesaj)."""
        if not isinstance(j, dict):
            return None, ""
        if "success" in j:
            b, mesaj = j.get("success"), emukellef._mesaj(j)
        else:                                       # eski biçim: {durum: 'success'|'error'|…, mesaj}
            b = {"success": True, "error": False}.get(j.get("durum"), j.get("durum"))
            mesaj = emukellef._html_metin(j.get("mesaj"))
        if b is False:
            return False, mesaj
        if b is True or (not isinstance(b, bool) and b in (1, "1")):
            return True, mesaj
        return ("no_action" if b == "no_action" else None), mesaj

    def _gonder_ve_bekle(self, sayfa, ilk):
        """Formu gönderir, sonucu bekler -> ('tamam'|'kod'|'hata'|'belirsiz', mesaj).
        Yanıt biçimi (sitenin kendi form eklentisi): {success: true|false|'no_action', data: {msg, func}}.
        DİKKAT: site BAŞARIDA da formun uyarı kutusuna mesaj yazar (ör. 'kod gönderildi', yeşil) ve doğrulama formunu ~200 ms sonra
        AYRI bir istekle aynı kutuya yükler. Bu yüzden uyarı metni tek başına hata sayılmaz: yalnız sunucunun 'false' yanıtı, kırmızı
        (alert-danger) uyarı ya da sonraki adımın yüklenememesi sorun sayılır; başarıda formun değişmesi beklenir."""
        onceki = sayfa.evaluate(self._FORM_DURUMU, self.FORM)
        adres = sayfa.evaluate("(kutu) => { const f = document.querySelector(kutu + ' form'); return f && f.action ? f.action.split('?')[0] : ''; }",
                               self.FORM)
        captcha_adresi = sayfa.evaluate("() => { const i = document.querySelector('#captcha-image'); return i ? i.src : ''; }")
        uyarilar, aksayan = [], []

        def formun(istek):                          # formun kendi gönderimi mi
            return istek.method == "POST" and (istek.url.split("?")[0] == adres if adres else "/ajax/" in istek.url)

        def dinle(d):                               # sitenin alert() pencereleri
            uyarilar.append(d.message)
            d.dismiss()

        def yanit(r):                               # sonraki adımın (ör. doğrulama formunun yüklenmesi) başarısız isteği
            if r.request.method == "POST" and r.status >= 400 and not formun(r.request):
                aksayan.append(f"HTTP {r.status}")

        def kopan(istek):
            if istek.method == "POST" and not formun(istek):
                aksayan.append("bağlantı hatası")
        sayfa.on("dialog", dinle)
        sayfa.on("response", yanit)
        sayfa.on("requestfailed", kopan)
        try:
            j, yanit_geldi = None, False
            try:
                with sayfa.expect_response(lambda r: formun(r.request), timeout=45_000) as bilgi:
                    sayfa.locator(f"{self.FORM} button[type=submit], {self.FORM} input[type=submit]").first.click()
                yanit_geldi = True
                try:
                    j = bilgi.value.json()
                except Exception:
                    j = None
            except Exception:
                pass                                # yanıt yakalanamadı: yine de sayfanın durumuna (kısa süre) bakılır
            basari, mesaj = self._yanit_coz(j)
            if basari is False:
                try:                                # site captcha'yı kendisi yeniler; yeni resim beklenir
                    sayfa.wait_for_function("(eski) => { const i = document.querySelector('#captcha-image');"
                                            " return !i || (i.src !== eski && i.complete && i.naturalWidth > 0); }", arg=captcha_adresi, timeout=3_000)
                except Exception:
                    pass
                return "hata", mesaj or "Giriş bilgileri kabul edilmedi."
            kabul = basari is True or basari == "no_action"
            son = time.time() + (45 if kabul else 30 if yanit_geldi else 12)
            while time.time() < son:
                sayfa.wait_for_timeout(400)
                try:
                    if not emukellef._giris_sayfasi_mi(sayfa.url):
                        if emukellef.oturum_var_mi(self.ctx, zaman_asimi=15_000):
                            return "tamam", ""
                        if emukellef.son_engel:     # giriş olmuş olabilir ama program E-Mükellef'e erişemiyor
                            return "belirsiz", emukellef.son_engel
                        continue
                    d = sayfa.evaluate(self._FORM_DURUMU, self.FORM)
                except Exception:
                    continue                        # sayfa geçiş hâlinde
                if ilk and not d["giris"] and d["kod"]:         # giriş formu gitti, doğrulama kodu formu geldi
                    return "kod", d["uyari"] or mesaj or d["metin"][:300]
                if not ilk and d["giris"]:
                    return "hata", d["hata"] or d["uyari"] or "Doğrulama kabul edilmedi; giriş formuna dönüldü."
                if d["hata"] and d["hata"] != onceki["hata"]:
                    return "hata", d["hata"]
                if aksayan:
                    return "belirsiz", f"E-Mükellef'in sonraki adımı yüklenemedi ({aksayan[-1]}). Yeniden deneyin."
                if uyarilar and not kabul:
                    return "hata", uyarilar[-1]
            if emukellef.oturum_var_mi(self.ctx, zaman_asimi=15_000):
                return "tamam", ""
            engel = emukellef.son_engel             # oturum_tani son_engel'i değiştirmez; yine de önce alınır
            self._olay("ayrinti", "E-Mükellef giriş tanısı: " + emukellef.oturum_tani(self.ctx))
            if engel:
                return "belirsiz", engel
            if not yanit_geldi:
                return "belirsiz", "E-Mükellef yanıt vermedi."
            return "belirsiz", uyarilar[-1] if uyarilar else "Sonuç anlaşılamadı. 'Tarayıcıda elle giriş' ile deneyin."
        finally:
            for olay, isleyici in (("dialog", dinle), ("response", yanit), ("requestfailed", kopan)):
                try:
                    sayfa.remove_listener(olay, isleyici)
                except Exception:
                    pass

    def _giris_sonucu(self, sayfa, durum, mesaj):
        if durum == "tamam":
            self._olay("giris_sonuc", {"durum": "tamam"})
            self._g_giris_kontrol()
        elif durum == "kod":
            try:                                    # tanı için formun yapısı (değer içermez) ayrıntı günlüğüne
                self._olay("ayrinti", "E-Mükellef doğrulama formu yapısı (değer içermez): " + str(sayfa.evaluate(self._FORM_YAPISI, self.FORM))[:600])
            except Exception:
                pass
            self._olay("giris_kod", {"mesaj": mesaj})
        else:                                       # hata / belirsiz
            d = sayfa.evaluate(self._FORM_DURUMU, self.FORM)
            if d["kod"] and not d["giris"]:         # hâlâ doğrulama kodu adımında
                red = durum == "hata" and bool(re.search(r"kod|do[gğ]rulama|hatal|ge[cç]ersiz|yanl[ıi][sş]", str(mesaj), re.I))
                self._olay("giris_kod", {"mesaj": mesaj, "tekrar": red})   # tekrar: kod açıkça reddedildi
                return
            if durum == "hata" and d["giris"]:      # giriş formu duruyor; site captcha'yı yeniledi
                try:
                    self._olay("giris_formu", {"captcha": self._captcha_al(sayfa), "mesaj": mesaj})
                    return
                except Exception:
                    pass
            self._g_giris_formu(mesaj=mesaj)        # belirsiz ya da form bozuk: sayfa baştan yüklenir

    def _g_giris_yap(self, kul_adi, sifre, captcha):
        gizli = [x for x in (sifre, captcha) if x]
        try:
            if not self._acik_mi():
                self._tarayici_baslat(False)
            sayfa = self._giris_sayfa()
            if not emukellef._giris_sayfasi_mi(sayfa.url) or not sayfa.locator(f"{self.FORM} input[name=sifre]").count():
                self._g_giris_formu(mesaj="Giriş formu yenilendi; güvenlik kodunu yeniden yazın.")
                return
            sayfa.fill(f"{self.FORM} input[name=kul_adi]", kul_adi)
            sayfa.fill(f"{self.FORM} input[name=sifre]", sifre)
            sayfa.fill(f"{self.FORM} input[name=captcha]", captcha)
            durum, mesaj = self._gonder_ve_bekle(sayfa, ilk=True)
            self._log("E-Mükellef girişi: " + {"tamam": "başarılı.", "kod": "doğrulama kodu isteniyor.", "hata": "kabul edilmedi.",
                                              "belirsiz": "sonuç anlaşılamadı."}[durum])
            self._giris_sonucu(sayfa, durum, mesaj)
        except Exception as e:
            m = str(e).splitlines()[0] if str(e) else type(e).__name__
            for g in gizli:
                m = m.replace(g, "•••")
            self._olay("giris_sonuc", {"durum": "hata", "mesaj": f"Giriş yapılamadı: {m}"})

    def _g_giris_kod(self, kod):
        try:
            sayfa = self._giris_sayfa()
            kutular = ([el for el in sayfa.locator(f"{self.FORM} input").all() if el.evaluate(self._KOD_ADAYI)]
                       if emukellef._giris_sayfasi_mi(sayfa.url) else [])
            if not kutular:
                self._g_giris_formu(mesaj="Doğrulama adımı bulunamadı; girişi baştan yapın.")
                return
            if len(kutular) > 1 and len(kutular) == len(kod) and all((el.get_attribute("maxlength") or "") == "1" for el in kutular):
                for el, harf in zip(kutular, kod):  # her hane ayrı kutuda
                    el.fill(harf)
            else:                                   # birden fazla aday varsa adı koda benzeyen, yoksa ilki
                benzer = [el for el in kutular if re.search(r"kod|code|do[gğ]rula|otp|2fa|token|pin", " ".join(
                    el.get_attribute(a) or "" for a in ("name", "id", "placeholder")), re.I)]
                (benzer or kutular)[0].fill(kod)
            durum, mesaj = self._gonder_ve_bekle(sayfa, ilk=False)
            self._log("E-Mükellef doğrulama: " + {"tamam": "giriş yapıldı.", "kod": "kod yeniden isteniyor.", "hata": "kabul edilmedi.",
                                                 "belirsiz": "sonuç anlaşılamadı."}[durum])
            self._giris_sonucu(sayfa, durum, mesaj)
        except Exception as e:
            m = (str(e).splitlines()[0] if str(e) else type(e).__name__).replace(kod, "•••") if kod else type(e).__name__
            self._olay("giris_sonuc", {"durum": "hata", "mesaj": f"Doğrulama gönderilemedi: {m}"})

    # ------------------------------------------------------------ faturalar: tek tek indir + kaydet + döküm kaydı
    def _fatura_isleyici(self, f, ay, yil, yon, tur, secim, dokum_kayitlari, dosyalar, xml_al=None, pdf_al=None):
        """xml_al(fa) -> bayt|None ve pdf_al(fa, xml) -> bayt|None verilirse belge E-Mükellef yerine onlarla alınır (Luca yedeği);
        doğrulama, diskteki dosyayı yeniden indirmeme, kayıt ve döküm kaydı aynıdır. xml_al başarısızlık nedenini fa["neden"]e yazar."""
        firma_vkn = f.get("vkn") or None
        pdf_iste = secim.get("pdf", False)
        uyari_say = [0]

        def uygun(bayt, fa, kesin=False):
            """XML bu belge mi: belge no + firmanın tarafı + (listede varsa) karşı tarafın VKN'si.
            GİB portal e-arşiv numaraları satıcıya göre baştan başladığından karşı VKN kontrolü şarttır.
            kesin=True (diskte bulunan eski dosya): XML'de karşı VKN boşsa da kabul edilmez."""
            ok, neden = dokum.xml_dogrula(bayt, fa["belge_no"], firma_vkn, yon)
            if not ok:
                return False, neden
            beklenen = re.sub(r"\D", "", str(fa["liste"].get("karsi_vkn") or ""))
            if beklenen or fa.get("ettn"):
                try:
                    x = dokum.xml_coz(bayt)
                except ValueError as e:
                    return False, str(e)
                if fa.get("ettn") and (x.get("ettn") or "").strip().lower() != fa["ettn"]:
                    return False, "XML'deki ETTN listedekiyle aynı değil"
            if beklenen:
                gercek = x["satici_vkn"] if yon == "gelen" else x["alici_vkn"]
                if (gercek or kesin) and gercek != beklenen:
                    return False, f"karşı taraf VKN'si tutmuyor ({gercek} ≠ {beklenen})"
            return True, ""

        def isle(fa, indir=True):
            hedef = cikti.fatura_klasoru(f["klasor"], yil, ay, yon, tur, self._log)
            xml_yol = pdf_yol = None
            xml, xml_d = None, None
            adaylar = cikti.mevcut_faturalar(hedef, f["ad"], yil, ay, yon, tur, fa["belge_no"])
            for ax, ap in adaylar:
                if ax is None:
                    continue
                try:
                    b = ax.read_bytes()
                except OSError:
                    continue
                if uygun(b, fa, kesin=True)[0]:
                    xml_yol, pdf_yol, xml, xml_d = ax, ap, b, "vardı"
                    break
            if xml_yol is None:                     # yalnız PDF'i olan aday: dosya adındaki karşı taraf adı listedekiyle tutuyorsa kabul
                on_ek = cikti._fatura_on_ek(f["ad"], yil, ay, yon, tur, fa["belge_no"]) + " "
                karsi_ad = cikti.temiz_ad(fa["liste"].get("karsi") or "")
                for ax, ap in adaylar:
                    ek = ap.stem[len(on_ek):] if ap is not None and ax is None and ap.stem.startswith(on_ek) else ""
                    if karsi_ad and len(ek) >= min(12, len(karsi_ad)) and karsi_ad.startswith(ek):   # ad kısaltılmış olabilir
                        pdf_yol = ap
                        break
            if xml is None:
                if not indir:
                    xml_d = "iptal"
                elif not fa["id"]:
                    xml_d = "İNDİRİLEMEDİ"
                else:
                    xb = xml_al(fa) if xml_al else emukellef.fatura_belgesi(self.ctx, tur, fa["id"], "xml")
                    ok, neden = uygun(xb, fa) if xb else (False, fa.get("neden") or "boş yanıt")
                    if not ok:
                        fa["neden"] = neden
                    if ok:
                        xml, xml_d = xb, "indirildi"
                    else:
                        xml_d = "İNDİRİLEMEDİ"
                        uyari_say[0] += 1
                        if uyari_say[0] <= 5:
                            self._log(f"    UYARI: {fa['belge_no']} XML kontrolü geçmedi: {neden}")
                        elif uyari_say[0] == 6:
                            self._log("    UYARI: … diğer XML uyarıları gizlendi (sonuç dosyasında hepsi 'İNDİRİLEMEDİ' görünür).")
            pdf = None
            if pdf_yol:
                pdf_d = "vardı"
            elif not pdf_iste:
                pdf_d = "istenmedi"
            elif not indir:
                pdf_d = "iptal"
            elif not fa["id"]:
                pdf_d = "İNDİRİLEMEDİ"
            else:
                pdf = pdf_al(fa, xml) if pdf_al else emukellef.fatura_belgesi(self.ctx, tur, fa["id"], "pdf")
                pdf_d = "indirildi" if pdf else "İNDİRİLEMEDİ"
            dosya = (xml_yol or pdf_yol).name if (xml_yol or pdf_yol) else ""
            mevcut = xml_yol or pdf_yol
            if mevcut is not None and (xml_d == "indirildi" or pdf is not None):
                # Belgenin bir parçası zaten kayıtlı: eksik parçayı AYNI adla yanına koy (satıcı adı farklı yazılsa da)
                for bayt, uz in ((xml if xml_d == "indirildi" else None, ".xml"), (pdf, ".pdf")):
                    hedef_yol = mevcut.with_suffix(uz)
                    if bayt is not None and not hedef_yol.exists():
                        dosyalar.append(cikti.guvenli_yaz(hedef_yol, bayt))
            elif xml_d == "indirildi" or pdf is not None:
                kayit = {"belge_no": fa["belge_no"], "karsi": fa["liste"].get("karsi"), "karsi_vkn": fa["liste"].get("karsi_vkn"),
                         "pdf": pdf, "xml": xml}
                yollar, _ = cikti.fatura_kaydet(f["ad"], f["klasor"], yil, ay, kayit, self._log, yon=yon, tur=tur)
                dosyalar.extend(yollar)
                if yollar:
                    dosya = yollar[0].name
            for d in (pdf_d, xml_d):
                sayac[d] = sayac.get(d, 0) + 1
            # Sonuç dosyasında "indirildi"/"vardı" ayrımı yapılmaz (yoksa her çalıştırmada içerik değişir); ikisi de "var"
            pdf_s, xml_s = ("var" if d in ("indirildi", "vardı") else d for d in (pdf_d, xml_d))
            dokum_kayitlari.append(dokum.kayit_olustur(yon, tur, fa["belge_no"], xml, fa["liste"], dosya,
                                                       durum=f"PDF {pdf_s}, XML {xml_s}"))
            return pdf_s, xml_s
        sayac = {}
        isle.sayac = sayac
        return isle

    # ------------------------------------------------------------ faturalar: Luca Akıllı Entegrasyon yedeği (kullanıcı kararı 23.11.2026)
    _BOS_SAYFA = '<!DOCTYPE html><html><head><meta charset="utf-8"></head><body></body></html>'
    _XSLT_JS = r"""async ([xml, varsayilan]) => {
        if (typeof XSLTProcessor === 'undefined') return {hata: 'xslt_destegi_yok'};
        const d = new DOMParser().parseFromString(xml, 'text/xml');
        if (d.getElementsByTagName('parsererror').length) return {hata: 'xml_okunamadi'};
        let x = null;
        if (!varsayilan) {
            for (const e of d.getElementsByTagName('*')) {
                if (e.localName === 'EmbeddedDocumentBinaryObject' && /\.xslt$/i.test(e.getAttribute('filename') || '')) { x = e.textContent; break; }
            }
            if (!x) return {hata: 'xslt_yok'};
            try {
                const b = Uint8Array.from(atob(x.replace(/\s+/g, '')), c => c.charCodeAt(0));
                x = new TextDecoder('utf-8').decode(b);
            } catch (e) { return {hata: 'xslt_yok'}; }
        } else {
            x = varsayilan;
        }
        const xs = new DOMParser().parseFromString(x.replace(/^﻿/, ''), 'text/xml');
        if (xs.getElementsByTagName('parsererror').length) return {hata: 'xslt_yok'};
        if (xs.getElementsByTagNameNS('http://www.w3.org/1999/XSL/Transform', 'import').length) return {hata: 'xslt_yok'};
        let f = null;
        try { const p = new XSLTProcessor(); p.importStylesheet(xs); f = p.transformToFragment(d, document); } catch (e) { f = null; }
        if (!f || !f.childNodes.length) return {hata: 'xslt_yok'};
        document.body.innerHTML = '';
        document.body.appendChild(f);
        await Promise.all(Array.from(document.images).map(i => i.decode ? i.decode().catch(() => {}) : null));
        return {hata: null, uzunluk: document.body.innerText.trim().length};
    }"""

    @staticmethod
    def _yedek_satiri(kolonlar, kayit, pdf_s, xml_s):
        """Luca'dan alınan belgenin sonuç satırı, E-Mükellef listesinin kolon düzeninde (değerler XML'den; XML yoksa listeden)."""
        def f(v):
            try:
                return round(float(v), 2)
            except (TypeError, ValueError):
                return 0.0
        kdv = kayit.get("kdv") or {}

        def oran_toplam(*oranlar):
            return (f(sum((kdv[o][0] for o in kdv if o in oranlar), 0)), f(sum((kdv[o][1] for o in kdv if o in oranlar), 0)))
        t = str(kayit.get("tarih") or "")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
            t = f"{t[8:10]}.{t[5:7]}.{t[:4]}"
        vergi = f(sum((v for _, v in kdv.values()), 0) + sum((kayit.get("diger_vergi") or {}).values(), 0))
        m20, k20 = oran_toplam("18", "20")
        m10, k10 = oran_toplam("8", "10")
        m1, k1 = oran_toplam("1")
        deger = {"Satıcı": kayit.get("satici") or "", "Satıcı VKN": kayit.get("satici_vkn") or "", "Alıcı": kayit.get("alici") or "",
                 "Alıcı VKN": kayit.get("alici_vkn") or "", "Senaryo": kayit.get("senaryo") or "", "Tip": kayit.get("tip") or "",
                 "Belge no": kayit.get("no") or "", "Düzenleme tarihi": t, "Para birimi": kayit.get("para") or "",
                 "Vergi hariç": f(kayit.get("vergi_haric")), "Vergiler": vergi, "Vergi": vergi, "İskonto": f(kayit.get("iskonto")),
                 "Ödenecek": f(kayit.get("odenecek")), "KDV oranı": ", ".join("%" + o for o in sorted(kdv, key=lambda o: (len(o), o))),
                 "Tevkifat": kayit.get("tevkifat_kodu") or "", "Tevkifat matrahı": f(kayit.get("tevkifat_matrah")),
                 "Matrah %18-20": m20, "KDV %18-20": k20, "Matrah %8-10": m10, "KDV %8-10": k10, "Matrah %1": m1, "KDV %1": k1}
        return [deger.get(k, "") for k in kolonlar] + [pdf_s, xml_s]

    def _luca_getir(self, pg, sid, donem_id, ekran_tur, ay, yil, ad, toplam_sn=2700, bitis=None, son_gun=15, aralik=None):
        """Luca'da 'GİB'den Getir' (kullanıcı kararı 23.11.2026): beyan ayı + sonraki ayın 1'i–15'i (bugünü geçmez), ekranın kendi
        işleviyle; belgeler Luca'nın Akıllı Entegrasyon listesine eklenir (muhasebe fişi kesilmez). Döner: {not, sorun, tam}.
        Aynı firma/dönem/tür için sonuç 20 dk saklanır: otomatik tekrar denemeleri getirmeyi yeniden BAŞLATMAZ (kısmi kayıttan
        sonra üst üste getirme olmasın; önbellekten dönen sonuçta "onbellek": True). Ek alanlar (11.12.2026): "eksik" (getirilmeyen
        ya da atlanan aralık var), "yeni" (bu getirmede eklenen). bitis: time.monotonic() son tarihi (tüm çağrılara ortak süre).
        Sonraki ayın aralığı açık mali dönemin dışındaysa (Aralık dönemi) o aralığı içeren döneme geçilip orada getirilir ve
        çıkışta asıl döneme dönülür; dönülemezse LucaHatasi çağırana çıkar (25.12.2026).
        aralik=(bas, bit) (günlük artımlı çekim, 25.12.2026; (yil, ay) ayının içinde): beyan ayı + sonraki ay yerine yalnız bu günler
        getirilir. Ek alanlar: "kesildi" (süre/durgunluk nedeniyle kesildi), "bitis" (getirmesi tamamlanan son gün, ISO metin;
        mali dönem aralığı kırptıysa kırpılmış son gün) — çağıran durumunu yalnız oraya kadar ilerletir."""
        if self.salt_okuma:
            return {"not": "İkinci Luca hesabında GİB'den Getir yapılmadı (yalnız okuma; liste Luca'da olanla sınırlı).",
                    "sorun": False, "tam": False, "eksik": True, "yeni": 0}
        onbellek = self.__dict__.setdefault("_getir_onbellek", {})
        k = (str(sid), yil, ay, ekran_tur) + (tuple(aralik) if aralik else ())
        e = onbellek.get(k)
        if e and time.time() - e[0] < 1200:
            return {**e[1], "onbellek": True}
        if aralik:
            araliklar, notlar = [tuple(aralik)], []
        else:
            araliklar, notlar = luca_sorgu.getir_araliklari(ay, yil, son_gun)  # e-SMM: son_gun=10 (12.12.2026)
        son_bit = None                              # getirmesi tamamlanan son aralığın (kırpılmış) son günü
        yapilan, sorun, yeni, kayitli = [], False, 0, 0
        sure_kesti = False                          # getirme başladı ama süre/durgunluk nedeniyle kesildi (luca.ae_getir "kesildi_sure")
        baska_donem = False                         # sonraki ay aralığı için başka mali döneme geçildi: çıkışta asıl döneme dönülür
        yayiliyor = True                            # try bloğundan istisna (İptal vb.) yayılıyor mu

        def asil_doneme_don():
            geri = luca.firma_sec(pg, sid, yil, ay, self._log)
            if str(geri) != str(donem_id):
                raise luca.LucaHatasi(f"Luca'da {ay:02d}/{yil} mali dönemine geri dönülemedi (açık dönem {geri}, beklenen {donem_id}).")
        try:
            d = luca.donem_bilgisi(self.ctx, pg, sid, donem_id)
            d_bas, d_bit = luca_sorgu._donem_tarihi(d, "donem_bas"), luca_sorgu._donem_tarihi(d, "donem_bit")
            for bas, bit in araliklar:
                g_donem = donem_id                  # bu aralığın getirileceği mali dönem
                if d_bas and d_bit:                 # ay ortasında başlayan/biten mali dönemde aralığın dönem içindeki kısmı getirilir
                    k_bas, k_bit = max(bas, d_bas), min(bit, d_bit)
                    if k_bas > k_bit and bas.month == ay:
                        notlar.append(f"{bas:%d.%m}–{bit:%d.%m.%Y} Luca'da açık mali dönemin dışında; bu aralık getirilmedi.")
                        sorun = True                # beyan ayının kendisi getirilmedi: liste eksik
                        continue
                    if k_bas > k_bit:
                        # Sonraki ayın aralığı açık mali dönemin dışında (Aralık dönemi: Ocak 1–15 yeni yılın mali dönemindedir).
                        # O aralığı içeren döneme geçilip orada getirilir (UTTS'deki gibi; 25.12.2026). Dönem Luca'da yoksa aralık
                        # atlanır ("eksik" kalır, nedeni nota yazılır); beyan ayı etkilenmediğinden "sorun" sayılmaz.
                        aralik = f"{bas:%d.%m}–{bit:%d.%m.%Y}"
                        baska_donem = True
                        try:
                            g_donem = luca.firma_sec(pg, sid, bas.year, bas.month, self._log, self._iptal_mi)
                            d2 = luca.donem_bilgisi(self.ctx, pg, sid, g_donem)
                            b2, e2 = luca_sorgu._donem_tarihi(d2, "donem_bas"), luca_sorgu._donem_tarihi(d2, "donem_bit")
                        except (luca.Iptal, luca.LucaKilitli):
                            raise
                        except luca.DonemYok:
                            notlar.append(f"{aralik}: Luca'da bu aralığı içeren mali dönem açılmamış; getirilmedi. Dönem Luca'da "
                                          "açılınca sorguyu yeniden çalıştırın (beklemekle düzelmez).")
                            continue
                        except luca.LucaHatasi as e:     # geçici hata (bağlantı, pencere): dönem yok SAYILMAZ, sonraki denemede yinelenir
                            notlar.append(f"{aralik}: Luca'da bu aralığın mali dönemine geçilemedi ({str(e).splitlines()[0][:120]}); "
                                          "getirilmedi.")
                            continue
                        if str(g_donem) == str(donem_id) or not (b2 and e2) or max(bas, b2) > min(bit, e2):
                            notlar.append(f"{aralik}: Luca'da bu aralığı içeren mali dönem bulunamadı; getirilmedi.")
                            continue
                        k_bas, k_bit = max(bas, b2), min(bit, e2)
                        notlar.append(f"{k_bas:%d.%m}–{k_bit:%d.%m.%Y} Luca'nın {b2:%d.%m.%Y}–{e2:%d.%m.%Y} mali döneminde getiriliyor.")
                    elif (k_bas, k_bit) != (bas, bit):
                        notlar.append(f"Mali dönem {d_bas:%d.%m.%Y}–{d_bit:%d.%m.%Y}: {k_bas:%d.%m}–{k_bit:%d.%m.%Y} getiriliyor.")
                    bas, bit = k_bas, k_bit
                if bitis is not None:
                    kalan = bitis - time.monotonic()
                    if kalan < 60:
                        notlar.append(f"{bas:%d.%m}–{bit:%d.%m.%Y}: süre doldu, getirilmedi.")
                        if bas.month == ay:
                            sorun = True
                        break
                    toplam_sn = min(toplam_sn, int(kalan))
                fr = luca.ae_belge_ekrani(pg, sid, g_donem, ekran_tur)
                self._log(f"  {ad}: Luca'da GİB'den getiriliyor ({bas:%d.%m.%Y}–{bit:%d.%m.%Y})…")
                r = luca.ae_getir(pg, fr, ekran_tur, sid, g_donem, bas, bit, self._log, self._iptal_mi, toplam_sn=toplam_sn, ad=ad + ": ")
                yeni += r["kaydedilen"]
                kayitli += r["kayitli"]
                if r["tamam"]:
                    yapilan.append(f"{bas:%d.%m}–{bit:%d.%m.%Y}")
                    son_bit = bit
                else:
                    notlar.append(f"{bas:%d.%m}–{bit:%d.%m.%Y}: " + r["not"])
                    sure_kesti = sure_kesti or bool(r.get("kesildi_sure"))
                    if bas.month == ay:             # beyan ayının kendisi tam getirilemedi: liste eksik olabilir
                        sorun = True
                    break
            yayiliyor = False
        except luca.Iptal:
            raise
        except luca.LucaHatasi as e:
            yayiliyor = False
            sorun = True
            notlar.append("Luca 'GİB'den Getir' yapılamadı: " + str(e).splitlines()[0][:200])
        finally:
            if baska_donem and yayiliyor:           # İptal vb. yayılırken: asıl döneme en iyi çabayla dön, yayılan istisnayı maskeleme
                try:
                    asil_doneme_don()
                except Exception:
                    pass
        metin = (f"Luca'da GİB'den Getir yapıldı ({', '.join(yapilan)}): {yeni} yeni belge, {kayitli} zaten kayıtlı. " if yapilan else "") \
            + " ".join(notlar)
        sonuc = {"not": metin.strip(), "sorun": sorun, "tam": bool(yapilan) and not sorun, "eksik": len(yapilan) < len(araliklar),
                 "yeni": yeni, "kesildi": sure_kesti, "bitis": son_bit.isoformat() if son_bit else None}
        self._log(f"  {ad}: " + (sonuc["not"] or "GİB'den getirilecek aralık yok."))
        # Hiç başlamamış getirme (ekran/firma hatası, GİB'in hemen dönen hatası) saklanmaz: otomatik tekrar yeniden dener; kısmen
        # yapılmış getirme saklanır (üst üste getirme olmasın) (21.12.2026). Süre/durgunluk nedeniyle kesilen getirme hiç belge
        # kaydetmemiş olsa da saklanır (25.12.2026): aynı koşuda öbür sorgu/şerit aynı beklemeyi yeniden yaşamasın (24.12.2026:
        # bir firmada AE satış 45 dk + giden e-arşiv 45 dk). Kesilme Luca oturumunun düşmesindense saklanmaz.
        if yapilan or yeni or kayitli or not sorun or (sure_kesti and self._luca_kontrol()):
            onbellek[k] = (time.time(), sonuc)
        if baska_donem:
            # Çağıranlar donem_id ile sürer (liste, belge ekranı, yazma): asıl döneme dönülmeden çıkılmaz. Dönülemezse hata ÇAĞIRANA
            # çıkar (oturum düştüyse çağıran LucaOturumYok'a çevirir). Sonuç önce önbelleğe yazıldı: yapılan getirme yeniden başlamaz.
            asil_doneme_don()
        return sonuc

    def _luca_fatura_yedegi(self, anahtar, f, ay, yil, secim, s, kayitlar, dosyalar, gib_mesaj, sayac, on_indir=False, getir_yap=True):
        """E-Mükellef'te GİB fatura sorgusu İZNİ olmayan firmada (müşavir sözleşmesi/yetkisi yok) belgeleri Luca Akıllı
        Entegrasyon'daki GİB e-Belge kayıtlarından alır: XML Luca'nın "göster" isteğiyle (salt okunur), PDF (istenirse) XML'in
        görünüm şablonundan üretilir. Belgeler E-Mükellef sonucuyla belge bazında birleştirilir. Luca kullanılamıyorsa ya da
        liste boşsa mevcut (hata) sonuç korunur, nedeni mesaja eklenir. Tüm belgeler alınırsa sonuç "veri" olur; mesaj kaynağı ve
        sınırını söyler. Listelemeden önce Luca'da 'GİB'den Getir' yapılır (_luca_getir; getir_yap=False ise yapılmaz).
        on_indir=True (Luca öncelikli XML, kullanıcı kararı 19.12.2026): yalnız günlük metni değişir; sonucu çağıran kullanmaz."""
        yon, tur = FATURA_SORGULARI[anahtar]
        ad = s["sorgu"]

        getir = {"not": "", "sorun": False, "tam": False}

        def koru(neden):
            s["mesaj"] += " Luca yedeği kullanılamadı: " + neden + (" " + getir["not"] if getir["not"] else "")
            self._log(f"    Luca yedeği kullanılamadı: {neden}")
            return s

        sid = str(f.get("luca_sirket_id") or "").strip()
        firma_vkn = re.sub(r"\D", "", str(f.get("vkn") or ""))
        if not sid:
            return koru("bu firma için Luca firması tanımlı değil.")
        if not firma_vkn:
            return koru("firmanın VKN/TCKN'si tanımlı değil (belgeler doğrulanamaz).")
        if not self._luca_guncelle(sessiz=True):
            self._durum_bildir()
            return koru("Luca'ya giriş yapılmamış ('Luca girişi' ile girip sorguyu yeniden çalıştırın).")
        self._durum_bildir()
        pg = luca.luca_sayfasi(self.ctx)
        if pg is None or pg.frame(name="frm4") is None:
            return koru("Luca penceresi açık değil.")
        luca_yon = "alis" if yon == "gelen" else "satis"
        ekran_tur = luca.AE_BELGE_TURLERI[(luca_yon, tur)]
        diger_turler = set(luca.AE_BELGE_TURLERI.values()) - {ekran_tur}
        self._log(f"  {ad}: " + ("XML'ler önce Luca Akıllı Entegrasyon'dan alınıyor…" if on_indir else
                                  "E-Mükellef'te GİB sorgu izni yok; belgeler Luca Akıllı Entegrasyon'dan alınıyor…"))
        try:
            donem_id = luca.firma_sec(pg, sid, yil, ay, self._log, self._iptal_mi)
            if getir_yap:
                getir.update(self._luca_getir(pg, sid, donem_id, ekran_tur, ay, yil, ad))
            bas, bit = luca_sorgu.ay_araligi(ay, yil)
            liste = luca.akilli_entegrasyon_listesi(self.ctx, pg, sid, luca_yon, bas, bit, self._iptal_mi)
            bu = [b for b in liste if str(b.get("entegrasyon_tur") or "") == ekran_tur]
            baska_belgeler = [b for b in liste if str(b.get("entegrasyon_tur") or "") not in diger_turler | {ekran_tur}]
            if not bu:
                return koru(f"Luca Akıllı Entegrasyon'da {cikti.AYLAR[ay - 1]} {yil} için bu türde GİB e-Belge kaydı yok "
                            "(Luca'da 'GİB'den Getir' yapılmamış olabilir).")
            fr = luca.ae_belge_ekrani(pg, sid, donem_id, ekran_tur)
        except luca.Iptal:
            raise
        except luca.LucaHatasi as e:
            if not self._luca_kontrol():
                self.luca = False
                self._durum_bildir()
                return koru("Luca oturumu düştü.")
            return koru("Luca: " + str(e).splitlines()[0][:200])

        kolon_tanimi = emukellef.EARSIV_KOLON if tur == "earsiv" else emukellef.EFATURA_KOLON
        tutar_kolon = emukellef.EARSIV_TUTAR if tur == "earsiv" else emukellef.EFATURA_TUTAR
        kolonlar = list(kolon_tanimi.values())
        pdf_iste = secim.get("pdf", False)
        i_no, i_svkn, i_tarih = kolonlar.index("Belge no"), kolonlar.index("Satıcı VKN"), kolonlar.index("Düzenleme tarihi")

        def sira(t):
            t = str(t)
            return t[6:10] + t[3:5] + t[:2]
        # E-Mükellef'in (eski) listesindeki satırlar korunur; aynı belge (satıcı VKN + belge no) Luca'dan alınırsa yerine geçer
        satir = {(re.sub(r"\D", "", str(r[i_svkn])), str(r[i_no])): r for r in (s.get("satirlar") or []) if len(r) == len(kolonlar) + 2}
        liste_okunamadi = not s.get("kolonlar")     # E-Mükellef listesi hiç okunamadı (istek hatası): oradaki belgeler bilinmiyor

        def karsi_no(b):
            """Luca listesinde "alici_*" = karşı taraf. Luca baştaki sıfırı düşürüyor (0730433545 -> 730433545): VKN 10 haneye tamamlanır."""
            kv = re.sub(r"\D", "", str(b.get("alici_vkn_tckn") or ""))
            return kv.zfill(10) if kv and len(kv) < 10 else kv

        def belge_anahtari(b):
            kv = karsi_no(b)
            return ((kv if yon == "gelen" else firma_vkn), str(b.get("belge_numarasi") or ""))
        baska = {}                                  # GİB e-Belge dışı kaynaklar (TÜRMOB, İşnet, QR…): buradan indirilemez
        for b in baska_belgeler:
            e = satir.get(belge_anahtari(b))
            if e is not None and e[-1] == "var":    # E-Mükellef'ten zaten alınmış
                continue
            kaynak = luca_sorgu.KAYNAK_ADI.get(str(b.get("entegrasyon_tur") or ""), str(b.get("entegrasyon_tur") or "?"))
            baska[kaynak] = baska.get(kaynak, 0) + 1
        durum = {"durdu": None, "pes": 0, "pdf_tarayici": None, "pdf_sayfa": None, "varsayilan": None, "pdf_notu": None}

        def xml_al(fa):
            b, hata = luca.ae_belge_xml(fr, fa["luca"], ekran_tur, sid, donem_id)
            if b is None:
                fa["neden"] = "Luca: " + hata
                return None
            try:
                ettn = (dokum.xml_coz(b).get("ettn") or "").strip().lower()
            except ValueError as e:
                fa["neden"] = f"Luca yanıtı fatura XML'i değil ({e})"
                return None
            beklenen = str(fa["id"]).split("#")[0].strip().lower()
            if beklenen and ettn != beklenen:       # belge kimliği: XML'deki UUID, Luca listesindeki ETTN ile aynı olmalı
                fa["neden"] = "XML'deki ETTN, Luca listesindekiyle aynı değil"
                return None
            return b

        def pdf_al(fa, xml):
            """PDF, XML'in kendi görünüm şablonundan (yoksa Luca'nın varsayılan şablonundan) ayrı, profilsiz, ağa kapalı bir
            Chrome'da üretilir (GİB'in/entegratörün PDF'i değildir)."""
            if not xml or durum["pdf_notu"]:
                return None
            try:
                if durum["pdf_tarayici"] is None:
                    t = self.p.chromium.launch(channel="chrome", headless=True, **sistem.chrome_ek())
                    durum["pdf_tarayici"] = t
                    c = t.new_context(offline=True)
                    c.route("**/*", lambda r: r.abort())       # faturadaki şablon dışarıya hiçbir istek yapamaz
                    durum["pdf_sayfa"] = c.new_page()
                sayfa = durum["pdf_sayfa"]
                try:
                    metin = xml.decode("utf-8-sig")
                except UnicodeDecodeError:
                    metin = xml.decode("cp1254", "replace")
                sayfa.set_content(self._BOS_SAYFA)
                r = sayfa.evaluate(self._XSLT_JS, [metin, None])
                if r.get("hata") == "xslt_yok":
                    if durum["varsayilan"] is None:
                        durum["varsayilan"] = luca.ae_varsayilan_xslt(fr) or ""
                    if durum["varsayilan"]:
                        sayfa.set_content(self._BOS_SAYFA)
                        r = sayfa.evaluate(self._XSLT_JS, [metin, durum["varsayilan"]])
                if r.get("hata") == "xslt_destegi_yok":
                    durum["pdf_notu"] = "Bu bilgisayardaki Chrome'da XSLT desteği kapalı; PDF üretilemedi (XML'ler alındı)."
                    return None
                if r.get("hata") or not r.get("uzunluk"):
                    return None
                bayt = sayfa.pdf(format="A4", print_background=True, margin={"top": "8mm", "bottom": "8mm", "left": "8mm", "right": "8mm"})
                return bayt if bayt[:4] == b"%PDF" else None
            except Exception as e:
                self._olay("ayrinti", f"Luca yedeği PDF üretimi: {type(e).__name__}: {str(e).splitlines()[0][:200]}")
                return None

        isle = self._fatura_isleyici(f, ay, yil, yon, tur, secim, kayitlar, dosyalar, xml_al=xml_al, pdf_al=pdf_al)
        alinan = atlanan = 0
        self._log(f"  {ad}: Luca'da {len(bu)} belge; indiriliyor/kaydediliyor…")
        try:
            for n, b in enumerate(bu, 1):
                no = str(b.get("belge_numarasi") or "")
                unvan = str(b.get("alici_unvan_ad_soyad") or "").strip(" -")
                karsi_vkn = karsi_no(b)
                k = belge_anahtari(b)
                eski = satir.get(k)
                if eski is not None and eski[-1] == "var" and (not pdf_iste or eski[-2] == "var"):
                    atlanan += 1                    # E-Mükellef listesinden zaten tam alınmış
                    continue
                if not durum["durdu"] and self._iptal_mi():
                    durum["durdu"] = "İndirme iptal edildi; kalan belgeler indirilmedi."
                fa = {"id": str(b.get("ettn") or ""), "belge_no": no, "luca": b,
                      "ettn": str(b.get("ettn") or "").split("#")[0].strip().lower(),
                      "liste": {"tarih": str(b.get("belge_tarihi") or "").replace("/", "."), "karsi": unvan, "karsi_vkn": karsi_vkn,
                                "vergi_haric": None, "odenecek": None,
                                "satici_vkn": karsi_vkn if yon == "gelen" else firma_vkn, "satici": unvan if yon == "gelen" else "",
                                "alici_vkn": firma_vkn if yon == "gelen" else karsi_vkn, "alici": "" if yon == "gelen" else unvan}}
                try:
                    pdf_s, xml_s = isle(fa, indir=not durum["durdu"])
                except luca.LucaHatasi as e:        # ekran/firma değişti ya da oturum düştü: kalanlar indirilmez
                    durum["durdu"] = "Luca: " + str(e).splitlines()[0][:200]
                    if not self._luca_kontrol():
                        self.luca = False
                        self._durum_bildir()
                    pdf_s, xml_s = isle(fa, indir=False)
                if eski is not None and xml_s != "var":
                    kayitlar.pop()                  # Luca'dan alınamadı: E-Mükellef'in satırı ve döküm kaydı (bilinen tutarlar) korunur
                else:
                    if eski is not None:            # alındı: aynı belgenin eski döküm kaydı yenisiyle değişir
                        yeni = kayitlar.pop()
                        kayitlar[:] = [x for x in kayitlar
                                       if not (str(x.get("no")) == no and re.sub(r"\D", "", str(x.get("satici_vkn") or "")) == k[0])]
                        kayitlar.append(yeni)
                    satir[k] = self._yedek_satiri(kolonlar, kayitlar[-1], pdf_s, xml_s)
                if xml_s == "var":
                    alinan += 1
                    durum["pes"] = 0
                elif not durum["durdu"]:
                    durum["pes"] += 1
                    if durum["pes"] >= 8:           # art arda 8 belge alınamadı: binlerce boş istek yapılmasın
                        durum["durdu"] = f"Art arda 8 belge Luca'dan alınamadı ({fa.get('neden') or 'neden bilinmiyor'}); kalanlar denenmedi."
                if n % 50 == 0:
                    self._log(f"  {ad}: {n}/{len(bu)} belge işlendi ({alinan} XML alındı).")
        finally:
            if durum["pdf_tarayici"] is not None:
                try:
                    durum["pdf_tarayici"].close()
                except Exception:
                    pass
        for k2, v in isle.sayac.items():
            sayac[k2] = sayac.get(k2, 0) + v
        satirlar = sorted(satir.values(), key=lambda r: (sira(r[i_tarih]), str(r[i_no])))
        sorunlu = sum(1 for r in satirlar if r[-1] in emukellef.SORUN_DURUMU or r[-2] in emukellef.SORUN_DURUMU)
        son = max((str(r[i_tarih]) for r in satirlar if len(str(r[i_tarih])) == 10), key=sira, default="")
        notlar = [f"E-Mükellef GİB sorgusu yapılamadı ({gib_mesaj}); belgeler LUCA AKILLI ENTEGRASYON'dan alındı: Luca'da {len(bu)} belge"
                  + (f", {atlanan} tanesi E-Mükellef listesinde zaten vardı" if atlanan else "")
                  + (f" (son belge tarihi {son})." if getir["tam"] and not getir.get("eksik") else
                     " (beyan ayı Luca'da GİB'den getirildi, sonraki ayın aralığı getirilemedi: geç düşen belge eksik olabilir"
                     + (f"; son belge tarihi {son}" if son else "") + ")." if getir["tam"] else
                     " (yalnız Luca'ya getirilmiş belgeler; Luca'da 'GİB'den Getir' tamamlanmadığı için eksik olabilir"
                     + (f"; son belge tarihi {son}" if son else "") + ").")]
        if getir["not"]:
            notlar.append(getir["not"])
        if pdf_iste:
            notlar.append(durum["pdf_notu"] or "PDF'ler XML'in görünüm şablonundan program tarafından üretildi.")
        if baska:
            notlar.append("UYARI: Luca'da GİB e-Belge dışı kaynaklı belgeler var, buradan indirilemedi: "
                          + ", ".join(f"{v} {k2}" for k2, v in sorted(baska.items())) + ".")
        if durum["durdu"]:
            notlar.append(durum["durdu"])
        if liste_okunamadi:
            notlar.append("UYARI: E-Mükellef'teki fatura listesi okunamadı; yalnız Luca'daki belgeler var.")
        notlar.append("Oran kırılımı için Fatura Dökümü Excel'ine bakın (XML'den).")
        return emukellef._fatura_sonucu(ad, s["kapsam"], kolon_tanimi, tutar_kolon, satirlar, sorunlu,
                                        bool(durum["durdu"] or baska or liste_okunamadi or getir["sorun"]), notlar, "Belge yok.")

    # ------------------------------------------------------------ faturalar: XML önce Luca'dan (kullanıcı kararı 19.12.2026)
    def _fatura_luca_oncelikli(self, f):
        """Ayar fatura_xml_kaynagi: 'luca' (varsayılan) | 'emukellef'. Luca firması tanımlı değilse eski akış (yalnız E-Mükellef)."""
        try:
            kaynak = str((ayar.ayarlari_oku() or {}).get("fatura_xml_kaynagi", "luca")).lower()
        except Exception:
            kaynak = "luca"
        return kaynak == "luca" and bool(str(f.get("luca_sirket_id") or "").strip())

    @staticmethod
    def _fatura_getir_acik(secim):
        """Fatura sorgularının Luca ön indirmesinde 'GİB'den Getir' yapılsın mı: "Önce GİB'den yeniden sorgula" (earsiv_gib) açık VE
        --ae-getir-yok verilmemiş olmalı (25.12.2026: --ae-getir-yok Luca'daki TÜM GİB'den Getir'leri kapatır)."""
        return bool(secim.get("earsiv_gib", True)) and secim.get("ae_getir", True) is not False

    def _luca_fatura_on_indir(self, anahtar, f, ay, yil, secim, dosyalar):
        """E-Mükellef'ten önce, belgelerin XML'ini Luca Akıllı Entegrasyon'dan (Luca sunucusunun GİB görüntüleme isteği) aynı fatura
        klasörüne indirir; E-Mükellef geçişi bunları diskte bulup ("vardı") yalnız eksikleri indirir. PDF bu geçişte üretilmez.
        "Önce GİB'den yeniden sorgula" kapalıysa ya da --ae-getir-yok verildiyse Luca'da da GİB'den Getir yapılmaz. Hiçbir hata E-Mükellef akışını bozmaz.
        Döner: {"kayitlar": [döküm kayıtları], "xml_var": n, "xml_yok": k, "not": str}."""
        ad = dict(SORGULAR).get(anahtar, anahtar)
        kayitlar, sayac = [], {}
        s_bos = {"sorgu": ad, "mesaj": "", "satirlar": [], "kolonlar": [], "kapsam": "", "durum": "hata"}
        sonuc = {"kayitlar": kayitlar, "xml_var": 0, "xml_yok": 0, "not": "", "satirlar": [], "kolonlar": []}
        try:
            hedef = self._luca_hedef(f)
            with hedef._gib_sirasi(f.get("luca_sirket_id")):
                r = hedef._luca_fatura_yedegi(anahtar, f, ay, yil, {**secim, "pdf": False}, s_bos, kayitlar, dosyalar,
                                              "Luca öncelikli", sayac, on_indir=True,
                                              getir_yap=self._fatura_getir_acik(secim))
            sonuc["satirlar"], sonuc["kolonlar"] = list(r.get("satirlar") or []), list(r.get("kolonlar") or [])
            if not kayitlar:
                sonuc["not"] = (r.get("mesaj") or "").replace("Luca yedeği kullanılamadı:", "").strip()[:300]
        except luca.Iptal:
            raise
        except Exception as e:
            sonuc["not"] = f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}"
            self._log(f"    Luca'dan XML alınamadı ({sonuc['not']}); E-Mükellef'ten indirilecek.")
        for k in kayitlar:
            if "XML var" in str(k.get("durum") or ""):
                sonuc["xml_var"] += 1
            else:
                sonuc["xml_yok"] += 1
        return sonuc

    @staticmethod
    def _luca_on_birlestir(on, s, kayitlar):
        """Luca ön indirmesinin döküm kayıtlarından E-Mükellef geçişinde olmayanları (belge no + satıcı VKN) dökümle birleştirir;
        sonuç mesajına XML kaynağını ekler."""
        def anahtar(x):                             # ortak kural: VKN'de baştaki sıfır, no'da büyük/küçük harf farkı aynı belgedir
            return emukellef._vkn_no_anahtari(x.get("satici_vkn"), x.get("no"))
        mevcut = {anahtar(x) for x in kayitlar}
        ek = [x for x in on["kayitlar"] if "XML var" in str(x.get("durum") or "") and anahtar(x) not in mevcut]
        kayitlar.extend(ek)
        if on["xml_var"] or on["xml_yok"]:
            m = f" XML kaynağı Luca (öncelikli): {on['xml_var']} belgenin XML'i Luca'dan alındı/vardı"
            if on["xml_yok"]:
                m += f", {on['xml_yok']} belge Luca'dan alınamadı (E-Mükellef listesinde varsa oradan indirildi)"
            if ek:
                m += f"; {len(ek)} belge yalnız Luca'da var, döküme eklendi"
            s["mesaj"] = (s.get("mesaj") or "") + m + "."
        elif on["not"]:
            s["mesaj"] = (s.get("mesaj") or "") + f" Luca'dan XML alınamadı ({on['not']}); XML'ler E-Mükellef'ten."

    @staticmethod
    def _gib_belge_hatasini_luca_ile_kapat(on, s, bilgi):
        """E-arşiv: GİB toplu sorguda listelenen ama ayrıntısı E-Mükellef'e alınamayan ("Fatura bulunamadı") belgelerin HEPSİNİN
        XML'i Luca'dan alındıysa ve başka GİB/indirme sorunu yoksa, belgeler Luca satırlarıyla listeye eklenir ve sorgu hata
        sayılmaz (kullanıcı kararı 21.12.2026). Herhangi bir koşul tutmazsa sonuç değişmez. Döner: kapatıldıysa True."""
        hatalar = bilgi.get("gib_belge_hatasi") or []
        if s.get("durum") != "hata" or not hatalar or bilgi.get("diger_gib_sorun"):
            return False
        if not all(re.search(r"bulunamad", str(m or ""), re.I) for _, _, m in hatalar):
            return False                            # yalnız GİB'in "Fatura bulunamadı" ayrıntı hatası kapatılır
        kolonlar = list(s.get("kolonlar") or [])
        if not kolonlar or list(on.get("kolonlar") or []) != kolonlar or "Belge no" not in kolonlar or "Satıcı VKN" not in kolonlar:
            return False
        i_no, i_vkn, i_xml = kolonlar.index("Belge no"), kolonlar.index("Satıcı VKN"), len(kolonlar) - 1

        def k(vkn, no):
            return emukellef._vkn_no_anahtari(vkn, no)
        i_tutar = kolonlar.index("Ödenecek") if "Ödenecek" in kolonlar else None
        luca_satir = {k(x[i_vkn], x[i_no]): x for x in on.get("satirlar") or [] if len(x) == len(kolonlar) and x[i_xml] == "var"}
        hatalar = list({k(v, n): (v, n, m) for v, n, m in hatalar}.values())       # aynı belge iki kez hata verdiyse tek
        if i_tutar is None or any(k(v, n) not in luca_satir for v, n, _ in hatalar):
            return False
        if any(not isinstance(luca_satir[k(v, n)][i_tutar], (int, float)) or luca_satir[k(v, n)][i_tutar] <= 0 for v, n, _ in hatalar):
            return False                            # XML'den tutar okunamadı: kapatılmaz
        satirlar = list(s.get("satirlar") or [])
        mevcut = {k(x[i_vkn], x[i_no]) for x in satirlar}
        ek = [luca_satir[k(v, n)] for v, n, _ in hatalar if k(v, n) not in mevcut]
        satirlar += ek
        tutar_indis = [j for j, ad in enumerate(kolonlar) if ad in {emukellef.EARSIV_KOLON[i] for i in emukellef.EARSIV_TUTAR}]
        toplam = ["TOPLAM"] + [""] * (len(kolonlar) - 1)
        for j in tutar_indis:
            toplam[j] = emukellef._topla(x[j] for x in satirlar)
        s.update(durum="veri", satirlar=satirlar, toplam=toplam)
        s["mesaj"] = (s.get("mesaj") or "") + (
            f" GİB'in ayrıntısını vermediği {len(hatalar)} belge (" + ", ".join(n for _, n, _ in hatalar[:5])
            + f") Luca'dan XML'iyle alındı; {len(ek)} satır Luca'dan listeye eklendi, sorgu tamam sayıldı.")
        return True

    # ------------------------------------------------------------ asıl iş
    def _luca_ae_on_getir(self, pg, sid, anahtar, ay, yil, ad):
        """luca_ae_alis/satis'tan önce Luca'da 'GİB'den Getir' (kullanıcı kararı 11.12.2026: AE listesi yalnız Luca'ya getirilmiş
        belgeleri gösterir; getirme Luca'nın AE listesine yazar, muhasebe fişi KESMEZ). E-fatura sonra e-arşiv; aralıklar ve 20 dk
        önbellek _luca_getir'de (fatura yedeğiyle ortak). Döner: {"efatura": {not, sorun, tam}, "earsiv": {...}, "tam": bool}."""
        yon = "alis" if anahtar == "luca_ae_alis" else "satis"
        donem_id = luca.firma_sec(pg, sid, yil, ay, self._log, self._iptal_mi)
        bitis = time.monotonic() + 1200             # yön başına toplam 20 dk (iki tür × iki aralık)
        bekleme = self.__dict__.get("_gib_bekleme", 0.0)
        sonuc = {}
        for tur in ("efatura", "earsiv"):
            ekran = luca.AE_BELGE_TURLERI[(yon, tur)]
            with self._gib_sirasi(sid):
                # paralel koşuda aynı getirmeyi fatura sorgusu da kullanacaksa onun süre sınırı (aralık başına 45 dk) geçerlidir
                ortak = (yon, tur) in self.__dict__.get("_getir_ortak", ())
                r = self._luca_getir(pg, sid, donem_id, ekran, ay, yil, f"{ad} ({tur})", **({} if ortak else {
                    "toplam_sn": 1200, "bitis": bitis + self.__dict__.get("_gib_bekleme", 0.0) - bekleme}))    # sıra bekleme süreden düşülmez
                sonuc[tur] = r
                if r["sorun"] and not r.get("onbellek") and not self._luca_kontrol():
                    self.__dict__.get("_getir_onbellek", {}).pop((str(sid), yil, ay, ekran), None)     # oturum kaybı sonucu saklanmasın
                    raise LucaOturumYok("Luca oturumu GİB'den Getir sırasında düştü")
        sonuc["tam"] = all(sonuc[t]["tam"] and not sonuc[t].get("eksik") for t in ("efatura", "earsiv"))
        return sonuc

    def _luca_esmm_on_getir(self, pg, sid, anahtar, ay, yil, ad):
        """luca_esmm_alis/satis'tan önce Luca'da 'GİB'den Getir' (kullanıcı kararı 12.12.2026): beyan ayı + sonraki ayın 1'i–10'u.
        Döner: _luca_ae_on_getir biçiminde {"esmm": {...}, "tam": bool}."""
        donem_id = luca.firma_sec(pg, sid, yil, ay, self._log, self._iptal_mi)
        ekran = luca.AE_ESMM_TURLERI[luca_sorgu.ESMM_SORGULARI[anahtar]]
        r = self._luca_getir(pg, sid, donem_id, ekran, ay, yil, ad, toplam_sn=1200, bitis=time.monotonic() + 1200,
                             son_gun=luca_sorgu.ESMM_SON_GUN)
        if r["sorun"] and not r.get("onbellek") and not self._luca_kontrol():
            self.__dict__.get("_getir_onbellek", {}).pop((str(sid), yil, ay, ekran), None)
            raise LucaOturumYok("Luca oturumu GİB'den Getir sırasında düştü")
        return {"esmm": r, "tam": r["tam"] and not r.get("eksik")}

    @staticmethod
    def _ae_getir_isaretle(s, getir, turler=("efatura", "earsiv")):
        """AE / e-SMM sorgu sonucuna GİB'den Getir durumunu yazar. getir None: kapalıydı."""
        if getir is None:
            s["mesaj"] = "GİB'den Getir yapılmadı (kapalı); yalnız Luca'ya daha önce getirilmiş belgeler. " + s["mesaj"]
            return s
        s["getir"] = {"tam": getir["tam"], **{t: {k: getir[t].get(k) for k in ("not", "sorun", "eksik", "yeni", "onbellek")}
                                              for t in turler}}
        ad = {"efatura": "e-fatura", "earsiv": "e-arşiv", "esmm": "e-SMM"}
        sorunlu = [t for t in turler if getir[t]["sorun"] or not getir[t]["tam"] or getir[t].get("eksik")]

        def not_(t):
            return (getir[t]["not"] or "") + (" (son 20 dk içinde yapılmış getirmenin sonucu)" if getir[t].get("onbellek") else "")
        if not sorunlu:
            s["mesaj"] += " " + " ".join(f"{ad[t]}: {not_(t)}" for t in turler if getir[t]["not"])
            s["kapsam"] = str(s.get("kapsam") or "").replace("(Luca'ya getirilmiş belgeler)", "(Luca'da GİB'den getirildikten sonra)")
            if s["durum"] == "kayit_yok" and "esmm" not in turler:      # e-SMM'nin kendi mesajı (dönem dışı uyarıları) korunur
                s["mesaj"] = "Luca'da GİB'den Getir yapıldı; bu ay için belge yok."
            return s
        uyari = "UYARI: GİB'den Getir tamamlanamadı (" + "; ".join(f"{ad[t]}: {not_(t) or 'yapılamadı'}" for t in sorunlu) + \
            "); liste eksik olabilir — 20 dk sonra yeniden çalıştırın. "
        s["mesaj"] = uyari + s["mesaj"]
        s["kapsam"] = str(s.get("kapsam") or "") + " — " + ", ".join(ad[t] for t in sorunlu) + " getirilemedi"
        if s["durum"] == "kayit_yok":           # boş liste + getirilemedi: "belge yok" demek yanlış güven verir
            s["durum"] = "hata"
        return s

    def _luca_sorgu(self, anahtar, f, ay, yil, dosyalar, secim=None):
        ad = luca_sorgu.AD[anahtar]
        sid = str(f.get("luca_sirket_id") or "").strip()
        if not sid:
            return emukellef.calistirilmadi(ad, "Bu firma için Luca firması tanımlı değil (Başlat'ta sorulur).")
        if self.salt_okuma and anahtar == "luca_utts":
            return emukellef.calistirilmadi(ad, "İkinci Luca hesabında UTTS sorgusu çalıştırılmaz (GİB'den getirip Luca'ya kaydeder; "
                                                "bu hesapta şimdilik yalnız okuma).")
        pg = luca.luca_sayfasi(self.ctx)
        if pg is not None and luca.engel_bak(pg) == "parola":       # ekran kilitli: bir kez kayıtlı bilgiyle yeniden gir
            try:
                self._luca_oto_oturum()
                self._log("Luca: ekran kilitlenmişti, oturum yeniden açıldı.")
            except (GirisYapilamadi, luca.LucaHatasi) as e:
                raise LucaOturumYok(f"Luca ekranı zaman aşımıyla kilitlenmiş; yeniden giriş yapılamadı ({str(e).splitlines()[0][:150]})")
            pg = luca.luca_sayfasi(self.ctx)
        if pg is None or pg.frame(name="frm4") is None:
            raise LucaOturumYok("Luca penceresi açık değil")
        self._luca_canli_t = time.monotonic()       # bu sorgu frm3'te sayfa açar / oturumu kullanır
        luca.oturum_yenile(pg)
        ae = anahtar in ("luca_ae_alis", "luca_ae_satis")
        esmm = anahtar in luca_sorgu.ESMM_SORGULARI
        getir_acik = (secim or {}).get("ae_getir", True) is not False and not self.salt_okuma
        getir = None
        try:
            if ae and getir_acik:
                getir = self._luca_ae_on_getir(pg, sid, anahtar, ay, yil, ad)
            with self._gib_sirasi(sid) if esmm or anahtar == "luca_utts" else contextlib.nullcontext():
                if esmm and getir_acik:
                    getir = self._luca_esmm_on_getir(pg, sid, anahtar, ay, yil, ad)
                s, dosya = luca_sorgu.calistir(anahtar, self.ctx, pg, sid, ay, yil, self._log, self._iptal_mi,
                                               onbellek=self._luca_onbellek, yaz=getir_acik)
            if ae:
                s = self._ae_getir_isaretle(s, getir)
            elif esmm:
                s = self._ae_getir_isaretle(s, getir, ("esmm",))
        except luca.Iptal:
            raise
        except luca.LucaHatasi as e:
            if isinstance(e, luca.LucaKilitli) or not self._luca_kontrol():     # hata oturum kaybından / ekran kilidinden mi
                raise LucaOturumYok(str(e))
            raise
        if dosya:
            yol, durum = cikti.luca_kaydet(f["ad"], f["klasor"], yil, ay, dosya["tur"], dosya["bayt"], dosya["bas"], dosya["bit"], self._log)
            dosyalar.append(yol)
            self._log(f"    {yol.name}: {'zaten vardı (aynı)' if durum == 'ayni' else 'kaydedildi'}")
            s["mesaj"] += f" Dosya: {yol.name}."
        return s

    def _mihsap_hazir(self):
        """Mihsap oturumu açık mı; değilse kayıtlı bilgiyle girer. Döner: None (hazır) ya da engel nedeni."""
        if MIHSAP_OTO["dur"]:
            self.mihsap = False
            return f"Mihsap girişi durduruldu ({MIHSAP_OTO['dur']}); Ayarlar → Mihsap giriş bilgilerini yeniden kaydedin"
        pg = mihsap.sayfa(self.ctx)
        with mihsap.Koruma(self.ctx, self._log):    # oturum yoklaması da salt okunur (giriş formu gönderimi hariç)
            acik = mihsap.oturum_var_mi(pg)
        if acik:
            self.mihsap = True
            return None
        kul, sifre = mihsap_kasasi.oku()
        if not sifre:
            self.mihsap = False
            return "Mihsap giriş bilgisi kayıtlı değil (Ayarlar → Mihsap giriş bilgileri)"
        self._log("Mihsap: oturum açılıyor (kayıtlı bilgiyle)…")
        try:
            mihsap.giris(pg, kul, sifre)
        except mihsap.MihsapGirisHatasi as e:
            MIHSAP_OTO["dur"] = str(e)[:150]
            self.mihsap = False
            return str(e)
        except Exception as e:
            self.mihsap = False
            return f"Mihsap girişi yapılamadı ({type(e).__name__})"
        self.mihsap = True
        self._log("Mihsap: giriş yapıldı.")
        return None

    def _sorgu_calistir(self, anahtar, f, ay, yil, secim, dosyalar, dokum_kayitlari=None):
        if anahtar == "mihsap_ent":
            return mihsap_masaustu.calistir(self.p, f, ay, yil, self._log, self._iptal_mi)
        if anahtar in LUCA_SORGULARI:
            return self._luca_hedef(f)._luca_sorgu(anahtar, f, ay, yil, dosyalar, secim)
        if anahtar in MIHSAP_SORGULARI:
            return mihsap.calistir(anahtar, self.ctx, f, ay, yil, self._log, self._iptal_mi)
        ctx, mid, iptal = self.ctx, f["emukellef_id"], self._iptal_mi
        if anahtar == "kdv2":
            return emukellef.kdv2_odeme(ctx, mid, ay, yil)
        if anahtar == "sgk6661":
            return emukellef.asgari_destek(ctx, mid, ay, yil, iptal=iptal)
        if anahtar == "sgk_giris_cikis":
            return self._giris_cikis_tek(f, ay, yil, dosyalar)
        if anahtar == "s109":
            return emukellef.sorumlu_109(ctx, mid, ay, yil)
        if anahtar == "okc":
            return emukellef.okc(ctx, mid, ay, yil)
        if anahtar == "pos":
            return emukellef.pos(ctx, mid, ay, yil, iptal=iptal)
        if anahtar == "todeb":
            return emukellef.todeb(ctx, mid, ay, yil, iptal=iptal)
        if anahtar == "ithalat":
            return emukellef.ithalat(ctx, mid, ay, yil)
        if anahtar == "arac":
            return emukellef.arac(ctx, mid)
        if anahtar == "arac_gecmis":
            return emukellef.arac_gecmis(ctx, mid)
        if anahtar == "arac_alim":
            return emukellef.arac_alim_satim(ctx, mid, yil)
        if anahtar == "adina":
            return emukellef.adina_duzenlenen(ctx, mid, ay, yil, guncelle=secim["earsiv_gib"], iptal=iptal)
        if anahtar == "iptal_itiraz":
            return emukellef.iptal_itiraz(ctx, mid, ay, yil)
        if anahtar == "alindi":
            return emukellef.odeme_alindi(ctx, mid, ay, yil)
        if anahtar == "tahsilat":
            return emukellef.tahsilat(ctx, mid, ay, yil)
        if anahtar == "borc":
            return emukellef.vergi_borcu(ctx, mid)
        if anahtar == "bildirim":
            return emukellef.bildirimler(ctx, mid)
        if anahtar == "karsit":
            return emukellef.karsit_inceleme(ctx, mid)
        if anahtar == "etebligat":
            s, belgeler = emukellef.etebligat(ctx, mid, guncelle=secim["earsiv_gib"], iptal=iptal)
            say, pdfsiz = {}, []
            for b in belgeler:
                pdf = emukellef.imzali_pdf_cikar(b["bayt"])
                yollar, d = cikti.tebligat_kaydet(f["ad"], f["klasor"], b, pdf, self._log)
                dosyalar.extend(yollar)
                say[d] = say.get(d, 0) + 1
                if pdf is None:
                    pdfsiz.append(f"{b['zaman']:%d.%m.%Y} {b['aciklama']}")
                if d != "ayni":
                    self._log(f"    {yollar[-1].name}: {'PDF tamamlandı' if d == 'tamamlandi' else 'kaydedildi'}")
            if belgeler:
                self._log(f"    E-tebligat dosyaları: {say.get('yeni', 0)} yeni, {say.get('ayni', 0)} zaten vardı"
                          + (f", {say['tamamlandi']} PDF'i tamamlandı" if say.get("tamamlandi") else "") + ".")
            if pdfsiz:
                s["mesaj"] += (f" UYARI: {len(pdfsiz)} tebligatın PDF'i imzalı paketten çıkarılamadı (imzalı .imz dosyası kaydedildi, "
                               "e-imza görüntüleyiciyle açın): " + "; ".join(pdfsiz[:5]))
            return s
        if anahtar in ("beyan", "muhsgk", "gecici_kurumlar"):
            fn = {"beyan": emukellef.beyanname_tahakkuk, "muhsgk": emukellef.muhsgk, "gecici_kurumlar": emukellef.gecici_kurumlar}[anahtar]
            s, belgeler = fn(ctx, mid, ay, yil, iptal=iptal)
            yabanci = self._yabanci_vkn(f, belgeler)
            if yabanci:                             # başka mükellefin belgesi firma klasörüne yazılmaz
                kimlik = {id(b) for b in yabanci}
                belgeler = [b for b in belgeler if id(b) not in kimlik]
                s["durum"] = "hata"
                s["mesaj"] += (f" UYARI: {len(yabanci)} belge başka VKN'li ({', '.join(sorted({str(b['vkn']) for b in yabanci}))}) olduğu için "
                               "KAYDEDİLMEDİ; E-Mükellef'te elle kontrol edin.")
            cikti.beyanname_adlari(belgeler)          # asıl + düzeltme varsa düzeltmelere kalıcı ek
            kaydedilen = 0
            try:
                for b in belgeler:
                    yol, durum = cikti.beyanname_kaydet(f["ad"], f["klasor"], b, self._log)
                    dosyalar.append(yol)
                    kaydedilen += 1
                    self._log(f"    {yol.name}: {'zaten vardı (aynı)' if durum == 'ayni' else 'kaydedildi'}")
            finally:
                if kaydedilen and anahtar != "gecici_kurumlar":
                    takip.tetikle(self._log)          # Beyanname Takip panelinde hemen "verildi" görünsün
            return s
        if anahtar in FATURA_SORGULARI:
            yon, tur = FATURA_SORGULARI[anahtar]
            kayitlar = []
            on = None
            if self._fatura_luca_oncelikli(f) and not iptal():
                on = self._luca_fatura_on_indir(anahtar, f, ay, yil, secim, dosyalar)
                if iptal():
                    raise luca.Iptal("İptal edildi.")
            isle = self._fatura_isleyici(f, ay, yil, yon, tur, secim, kayitlar, dosyalar)
            bilgi = {}
            aralik = secim.get("gib_aralik")        # günlük artımlı çekim: GİB yalnız bu günler için sorgulanır (bkz. _g_gunluk_cek)
            if tur == "earsiv":
                s = emukellef.e_arsiv(ctx, mid, ay, yil, yon=yon, guncelle=secim["earsiv_gib"], iptal=iptal, gunluk=self._log, isle=isle,
                                      bilgi=bilgi, aralik=aralik)
            else:
                s = emukellef.e_fatura(ctx, mid, ay, yil, yon=yon, guncelle=secim["earsiv_gib"], iptal=iptal, gunluk=self._log, isle=isle,
                                       bilgi=bilgi, aralik=aralik)
            if s["durum"] == "hata" and bilgi.get("gib_yetki_yok") and not iptal():
                # GİB bu mükellef için müşavire sorgu izni vermiyor (kalıcı): belgeler Luca Akıllı Entegrasyon'dan alınır
                l_hedef = self._luca_hedef(f)
                with l_hedef._gib_sirasi(f.get("luca_sirket_id")):
                    s = l_hedef._luca_fatura_yedegi(anahtar, f, ay, yil, secim, s, kayitlar, dosyalar, bilgi["gib_yetki_yok"], isle.sayac,
                                                    getir_yap=secim.get("ae_getir", True) is not False)
            if on is not None:
                self._luca_on_birlestir(on, s, kayitlar)
                if tur == "earsiv":
                    self._gib_belge_hatasini_luca_ile_kapat(on, s, bilgi)
                dosyalar[:] = list(dict.fromkeys(dosyalar))     # iki geçişte aynı dosya iki kez eklenmesin
            if aralik:                              # Luca yedeği yeni sonuç sözlüğü döndürebilir: bilgi en sonda eklenir
                gb = bilgi.get("gib_bitis")
                s["gunluk"] = {"gib_bitis": gb.isoformat() if gb else None, "gib_yetki_yok": bool(bilgi.get("gib_yetki_yok")),
                               "belge_hatasi": [no for _, no, _ in bilgi.get("gib_belge_hatasi") or []]}
            if dokum_kayitlari is not None:
                onceki = dokum_kayitlari.get(anahtar) or []
                if s["durum"] != "hata" or len(kayitlar) >= len(onceki):
                    dokum_kayitlari[anahtar] = kayitlar       # tekrar denemede öncekinin yerine geçer
                # hatalı ve daha az kayıtlı tekrar, öncekinde alınmış faturaları dökümden silmez
            if kayitlar:
                say = isle.sayac
                self._log(f"    Dosyalar (PDF+XML): {say.get('indirildi', 0)} indirildi, {say.get('vardı', 0)} zaten vardı, "
                          f"{say.get('İNDİRİLEMEDİ', 0)} indirilemedi" + (f", {say.get('istenmedi', 0)} PDF istenmedi" if say.get('istenmedi') else "") + ".")
            return s
        raise ValueError(anahtar)

    def _ozet_yaz(self, f, ay, yil, secim, sonuclar, kayitlar):
        """Kontrol özeti MD: sorgu sonuçları + XML dökümü + önceki dönem beyanname PDF'leri + dosya listesi."""
        firma_k = cikti.firma_klasoru(f["klasor"])
        oy, oa = (yil, ay - 1) if ay > 1 else (yil - 1, 12)
        onceki_beyan = firma_k / "KDV" / f"{oy}-{oa:02d}" / "04_Beyannameler"          # klasör açılmaz, varsa okunur
        muhsgk_onceki = firma_k / "Beyannameler" / "MUHSGK" / f"{oy}-{oa:02d}"
        muhsgk_bu = firma_k / "Beyannameler" / "MUHSGK" / f"{yil}-{ay:02d}"
        ek = [("Önceki dönem beyannameleri", onceki_beyan), (f"MUHSGK {oa:02d}/{oy}", muhsgk_onceki),
              (f"MUHSGK {ay:02d}/{yil}", muhsgk_bu), ("E-Tebligat", firma_k / "E-Tebligat")]
        var = {s["sorgu"] for s in sonuclar}
        secilmeyen = [ad for k, ad in SORGULAR if ad not in var]      # dönemde hiç çalıştırılmamış sorgular
        metin = ozet.ozet_metni(f, f"{cikti.AYLAR[ay - 1]} {yil}", sonuclar, kayitlar, [onceki_beyan, muhsgk_onceki],
                                cikti.donem_klasoru(f["klasor"], yil, ay, gunluk=self._log), secilmeyen, ek)
        return cikti.ozet_kaydet(f["klasor"], yil, ay, f["ad"], metin, self._log)

    def _hazir_mi(self, anahtarlar, luca_hesap="ana"):
        """Çalışacak sorguların hizmetlerine göre giriş denetimi -> {'emukellef': engel|None, 'luca': engel|None}.
        Gereken hizmetlerin HİÇBİRİNE giriş yoksa hata verir; biri eksikse yalnız onun sorguları çalıştırılmaz.
        luca_hesap='ikinci': Luca denetimi ikinci hesabın yan oturumunda yapılır (ana tarayıcı Luca için açılmaz)."""
        gerek = {hizmet(k) for k in anahtarlar}
        ana_gerek = gerek - {"mihsap_md"} - ({"luca"} if luca_hesap == "ikinci" else set())
        if ana_gerek and not self._acik_mi():       # yalnız Mihsap Desktop sorgusu: Chrome gerekmez
            self._tarayici_baslat(False)
            self._log("Tarayıcı arka planda açıldı.")
        engel = bos_engel()
        if "emukellef" in gerek:
            self.oturum = emukellef.oturum_var_mi(self.ctx)
            if not self.oturum:
                engel["emukellef"] = emukellef.son_engel or "E-Mükellef'e giriş yapılmamış"
        if "luca" in gerek and luca_hesap == "ikinci":
            yan = self._yan_al()
            if yan.ctx is None or not yan._luca_guncelle():
                engel["luca"] = "Luca ikinci hesabına giriş yapılmamış"
        elif "luca" in gerek and not self._luca_guncelle():
            engel["luca"] = "Luca'ya giriş yapılmamış"
        if "mihsap" in gerek:
            engel["mihsap"] = self._mihsap_hazir()
        if "mihsap_md" in gerek:
            engel["mihsap_md"] = mihsap_masaustu.hazirla(self._log, yeniden=bool(ayar.ayarlari_oku().get("mihsap_md_yeniden")))
        self._durum_bildir()
        if gerek and all(engel[h] for h in gerek):
            mesaj = " / ".join(engel[h] for h in sorted(gerek))
            if engel.get("emukellef") == emukellef.ENGEL_MESAJI:
                raise RuntimeError(mesaj)
            raise RuntimeError(mesaj + ". Giriş yapıp tekrar Başlat'a basın.")
        for h in sorted(gerek):
            if engel[h]:
                self._log(f"UYARI: {engel[h]}; bu hizmetin sorguları çalıştırılmayacak.")
        return engel

    def _g_luca_islem(self, istek):
        """komut.py luca: Claude'un Luca'daki işi (bkz. luca_islem.py). Sonuç 'luca_islem_sonuc' olayıyla döner."""
        if istek.get("hesap") == "ikinci" and self.luca_hesap != "ikinci":
            if istek.get("robot"):                  # arayüz denetiminin yedeği; yazma/js/betik açık (kullanıcı kararı 18.12.2026)
                self._olay("luca_islem_sonuc", {"id": istek.get("id"), "ozet": {"durum": "hata",
                           "hata": "ikinci Luca hesabında robot (LucaProxy) kapalı"}})
                return
            return self._yan_al()._g_luca_islem(istek)
        basladi = False
        try:
            if self.ctx is None or luca.luca_sayfasi(self.ctx) is None:
                raise luca.LucaHatasi("Luca penceresi açık değil (Luca girişi gerekiyor)")
            basladi = True
            ozet = luca_islem.calistir(self.ctx, istek, self._log, self._iptal_mi)
            if ozet.get("durum") == "hata" and not self._luca_kontrol():
                ozet["hata"] = "Luca oturumu düşmüş olabilir: " + str(ozet.get("hata"))
                self._luca_guncelle(sessiz=True)
                self._durum_bildir()
        except luca.Iptal:                          # belirsiz: yazma isteği gitmiş olabilir (havuz işçisiyle aynı kural)
            ozet = {"durum": "hata", "hata": "iptal edildi", "belirsiz": basladi and bool(istek.get("yazma"))}
        except Exception as e:
            ozet = {"durum": "hata", "hata": f"{type(e).__name__}: {str(e).splitlines()[0][:400] if str(e) else ''}",
                    "belirsiz": basladi and bool(istek.get("yazma"))}
        self._olay("luca_islem_sonuc", {"id": istek.get("id"), "ozet": ozet})

    def _g_baslat(self, secim):
        f = secim["firma"]
        ay, yil = secim["ay"], secim["yil"]
        self._log(f"===== {f['ad']} — {cikti.AYLAR[ay - 1]} {yil} =====")
        cikti.firma_klasoru(f["klasor"])          # klasör yoksa en başta dur
        secilen = [(k, ad) for k, ad in SORGULAR if secim.get(k)]
        if any(hizmet(k) == "emukellef" for k, _ in secilen) and not f.get("emukellef_id"):
            raise RuntimeError(f"{f['ad']} için firmalar.json'da emukellef_id yok.")
        engel = self._hazir_mi([k for k, _ in secilen], f.get("luca_hesap") or "ana")
        self.son = None                             # yarım kalan önceki çalıştırma artık tekrar edilemez
        self._calistir_kaydet({"secim": secim, "secilen": secilen, "sonuclar": [None] * len(secilen), "deneme": [0] * len(secilen),
                               "dokum_kayitlari": {}, "dosyalar": [], "engel": engel}, list(range(len(secilen))))
        # firma bilgileri ayda bir kendiliğinden yenilenir (kullanıcı kararı 27.11.2026): E-Mükellef sorgusu çalıştıysa ve oturum açıksa
        if (any(hizmet(k) == "emukellef" for k, _ in secilen) and self.oturum and not self._iptal_mi()
                and firma_bilgi.eski_mi(f["klasor"])):
            self._log(f"Firma bilgileri {firma_bilgi.YENILEME_GUN} günden eski ya da hiç alınmamış; GİB'den güncelleniyor…")
            self._olay("firma_bilgi_bitti", self._firma_bilgi_yap(f, otomatik=True))

    @staticmethod
    def _yabanci_vkn(f, belgeler):
        """Firmanın VKN/TCKN'siyle AYNI UZUNLUKTA ama farklı numara taşıyan belgeler (başka mükellefin belgesi). Firma numarası
        bilinmiyorsa ya da tür farklıysa (VKN 10, TCKN 11 hane) karşılaştırılamaz: o belgeler yabancı sayılmaz."""
        fv = re.sub(r"\D", "", str(f.get("vkn") or ""))
        return [b for b in belgeler if fv and b.get("vkn") and len(str(b["vkn"])) == len(fv) and str(b["vkn"]) != fv]

    # ------------------------------------------------------------ SGK işe giriş / işten çıkış bildirgeleri (kullanıcı isteği 17.12.2026)
    def _giris_cikis_kaydet(self, f, kayitlar, dosyalar=None):
        """Bir firmanın bildirgeleri: VKN denetimi, eksik PDF'leri indir, ay başına Excel. Kişi verisi günlüğe yazılmaz (yalnız adet).
        Döner: {yeni, ayni, indirilemedi, yabanci, excel: [(yol, durum)]}"""
        say = {"yeni": 0, "ayni": 0, "indirilemedi": 0, "yabanci": 0, "excel": []}
        fv = re.sub(r"\D", "", str(f.get("vkn") or ""))
        temiz = []
        for k in kayitlar:                          # başka mükellefin bildirgesi firma klasörüne yazılmaz
            if fv and k["vkn"] and len(k["vkn"]) == len(fv) and k["vkn"] != fv:
                say["yabanci"] += 1
            else:
                temiz.append(k)
        aylar = {}
        for k in temiz:
            aylar.setdefault((int(k["tarih"][6:]), int(k["tarih"][3:5])), []).append(k)
        for (y, a), ks in sorted(aylar.items()):
            hedef = cikti.giris_cikis_klasoru(f["klasor"], y, a, gunluk=self._log)
            adlar = {}
            for k in ks:
                if self._iptal_mi():
                    raise luca.Iptal("İptal edildi.")
                var = cikti.giris_cikis_mevcut(hedef, k["id"])
                if var is None:
                    try:
                        bayt = emukellef.giris_cikis_pdf(self.ctx, k)
                        var, durum = cikti.giris_cikis_pdf_kaydet(f["ad"], f["klasor"], k, bayt, gunluk=self._log)
                        say["ayni" if durum == "ayni" else "yeni"] += 1
                    except emukellef.OturumYok:
                        raise
                    except Exception:
                        say["indirilemedi"] += 1
                        continue
                else:
                    say["ayni"] += 1
                adlar[k["id"]] = var.name
                if dosyalar is not None:
                    dosyalar.append(var)
            bayt = cikti.giris_cikis_excel(f["ad"], f.get("vkn", ""), y, a, ks, adlar)
            yol, durum = cikti.giris_cikis_excel_kaydet(f["ad"], f["klasor"], y, a, bayt, gunluk=self._log)
            say["excel"].append((yol, durum))
            if dosyalar is not None:
                dosyalar.append(yol)
        return say

    def _giris_cikis_tek(self, f, ay, yil, dosyalar):
        """Sorgu 'sgk_giris_cikis': önceki ay + dönem ayının bildirgeleri (PDF + aylık Excel). Sonuçta kişi verisi yok."""
        sorgu, kolon = emukellef.GIRIS_CIKIS, emukellef.GIRIS_CIKIS_KOLON
        aylar = emukellef.giris_cikis_aylari(ay, yil)
        kapsam = " – ".join(f"{cikti.AYLAR[a - 1]} {y}" for a, y in aylar) + " (giriş/ayrılış tarihine göre)"
        try:
            kayitlar, hatalar = [], []
            for a, y in aylar:
                k, h = emukellef.ise_giris_cikis_liste(self.ctx, [f["emukellef_id"]], a, y, iptal=self._iptal_mi)
                kayitlar += k
                hatalar += h
            say = self._giris_cikis_kaydet(f, kayitlar, dosyalar)
        except (emukellef.OturumYok, luca.Iptal):
            raise
        except Exception as e:
            return emukellef._sonuc(sorgu, kapsam, "hata", str(e).splitlines()[0][:300] if str(e) else type(e).__name__, kolon)
        ozet_ = emukellef.giris_cikis_ozeti(kayitlar)
        bu = [k for k in kayitlar if k["tarih"][3:] == f"{ay:02d}.{yil}"]
        son_islem = max((k["islem_tarihi"][6:] + k["islem_tarihi"][3:5] + k["islem_tarihi"][:2] for k in kayitlar
                         if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", k["islem_tarihi"])), default="")
        mesaj = (f"{cikti.AYLAR[ay - 1]} {yil}: {sum(k['tur'] == 'İşe Giriş' for k in bu)} işe giriş, "
                 f"{sum(k['tur'] == 'İşten Çıkış' for k in bu)} işten çıkış; önceki ayla birlikte {len(kayitlar)} bildirge. "
                 f"PDF: {say['yeni']} yeni, {say['ayni']} zaten vardı.")
        if son_islem:
            mesaj += f" Listedeki en son işlem tarihi {son_islem[6:]}.{son_islem[4:6]}.{son_islem[:4]} (E-Mükellef SGK'yı haftada bir sorgular)."
        mesaj += " Bordro karşılaştırması: scripts\\muhsgk_giris_cikis_kontrol.py."
        sorun = []
        if say["indirilemedi"]:
            sorun.append(f"{say['indirilemedi']} bildirgenin PDF'i indirilemedi (Excel'de 'İNDİRİLEMEDİ')")
        if say["yabanci"]:
            sorun.append(f"{say['yabanci']} bildirge başka VKN'li olduğu için KAYDEDİLMEDİ")
        if hatalar:
            sorun.append(f"{len(hatalar)} liste satırı tanınmadı ({'; '.join(hatalar[:3])})")
        if sorun:
            return emukellef._sonuc(sorgu, kapsam, "hata", "UYARI: " + "; ".join(sorun) + ". " + mesaj, kolon, ozet_, len(kayitlar))
        if not kayitlar:
            return emukellef._sonuc(sorgu, kapsam, "kayit_yok", "E-Mükellef'in işe giriş/çıkış listesinde bu aylar için bildirge yok.", kolon)
        return emukellef._sonuc(sorgu, kapsam, "veri", mesaj, kolon, ozet_, len(kayitlar))

    def _g_giris_cikis_toplu(self, firmalar, ay, yil):
        """Toplu: verilen mükelleflerin (programdaki tüm mükellefler) dönem ayı bildirgeleri tek liste isteğiyle alınır, firmalara
        dağıtılır. Klasörü tanımlı firmalara PDF + Excel; tüm mükelleflerin listesi _Genel altındaki toplu Excel'e.
        firmalar: [{id, ad, klasor|None, vkn, unvan}]. Sonuç ("giris_cikis_bitti", {...})."""
        donem = f"{cikti.AYLAR[ay - 1]} {yil}"
        bilgi = {"donem": donem, "durum": "hata", "mesaj": "", "firmalar": [], "klasorsuz": [], "toplu_excel": None, "bildirge": 0}
        self._log(f"===== SGK işe giriş / işten çıkış — {donem}: {len(firmalar)} mükellef (toplu) =====")
        try:
            if not self._acik_mi():
                self._tarayici_baslat(False)
                self._log("Tarayıcı arka planda açıldı.")
            self.oturum = emukellef.oturum_var_mi(self.ctx)
            self._durum_bildir()
            if not self.oturum:
                raise RuntimeError(emukellef.son_engel or "E-Mükellef'e giriş yapılmamış.")
            kayitlar, hatalar = emukellef.ise_giris_cikis_liste(self.ctx, [x["id"] for x in firmalar], ay, yil, iptal=self._iptal_mi)
            bilgi["bildirge"] = len(kayitlar)
            self._log(f"Liste alındı: {len(kayitlar)} bildirge, {len({k['mid'] for k in kayitlar})} mükellef.")
            fb = {x["id"]: x for x in firmalar}
            gruplar = {}
            for k in kayitlar:
                gruplar.setdefault(k["mid"], []).append(k)
            sorunlu = []
            for mid, ks in gruplar.items():
                f = fb[mid]
                ad = f.get("ad") or f.get("unvan") or str(mid)
                satir = {"ad": ad, "giris": sum(k["tur"] == "İşe Giriş" for k in ks), "cikis": sum(k["tur"] == "İşten Çıkış" for k in ks)}
                klasor_var = False
                if f.get("klasor"):
                    try:
                        cikti.firma_klasoru(f["klasor"])
                        klasor_var = True
                    except Exception:
                        pass
                if not klasor_var:
                    bilgi["klasorsuz"].append(f"{ad} ({len(ks)})")
                    continue
                say = self._giris_cikis_kaydet(f, ks)
                satir.update({k: say[k] for k in ("yeni", "ayni", "indirilemedi", "yabanci")})
                bilgi["firmalar"].append(satir)
                if say["indirilemedi"] or say["yabanci"]:
                    sorunlu.append(ad)
                self._log(f"    {ad}: {satir['giris']} giriş, {satir['cikis']} çıkış — PDF {say['yeni']} yeni, {say['ayni']} vardı"
                          + (f", {say['indirilemedi']} İNDİRİLEMEDİ" if say["indirilemedi"] else "")
                          + (f", {say['yabanci']} başka VKN (kaydedilmedi)" if say["yabanci"] else ""))
            if kayitlar:
                yol, durum = cikti.giris_cikis_toplu_excel_kaydet(
                    yil, ay, kayitlar, {x["id"]: (x.get("ad") or x.get("unvan"), x.get("klasor")) for x in firmalar}, gunluk=self._log)
                bilgi["toplu_excel"] = str(yol)
                self._log(f"Toplu liste: {yol} ({'aynısı vardı' if durum == 'ayni' else 'kaydedildi'})")
            mesaj = (f"{len(kayitlar)} bildirge, {len(gruplar)} mükellef; {len(bilgi['firmalar'])} firmanın klasörüne kaydedildi"
                     + (f", {len(bilgi['klasorsuz'])} mükellefin klasörü tanımsız (yalnız toplu Excel'de)" if bilgi["klasorsuz"] else "") + ".")
            if hatalar:
                mesaj += f" {len(hatalar)} liste satırı tanınmadı ({'; '.join(hatalar[:3])})."
            if sorunlu:
                mesaj += f" Sorunlu firmalar: {', '.join(sorunlu[:10])}."
            bilgi.update(durum="hata" if (hatalar or sorunlu) else ("veri" if kayitlar else "kayit_yok"),
                         mesaj=mesaj if kayitlar or hatalar else f"{donem} için E-Mükellef listesinde bildirge yok.")
        except emukellef.OturumYok as e:
            self.oturum = False
            self._durum_bildir()
            bilgi["mesaj"] = str(e)
        except (Iptal, luca.Iptal):
            bilgi["mesaj"] = "İptal edildi; kaydedilenler klasörlerde kaldı."
        except Exception as e:
            bilgi["mesaj"] = (str(e).splitlines()[0] if str(e) else type(e).__name__)[:400]
        self._log(("İşe giriş/çıkış (toplu): " if bilgi["durum"] != "hata" else "HATA: işe giriş/çıkış (toplu): ") + bilgi["mesaj"])
        self._olay("giris_cikis_bitti", bilgi)

    def _g_verilen_beyanname(self, firma, ay, yil):
        """'Verilen beyannameyi indir' düğmesi: seçilen dönemin VERİLMİŞ KDV1/KDV2/MUHSGK beyanname + tahakkuklarını indirir.
        Başka sorgu çalıştırmaz; sonuç dosyası / Kontrol Özeti yazmaz. Sonuç ("beyanname_bitti", {...}) olayıyla arayüze gider."""
        f, donem = firma, f"{cikti.AYLAR[ay - 1]} {yil}"
        bilgi = {"firma": f["ad"], "donem": donem, "durum": "hata", "mesaj": "", "belgeler": [], "klasorler": [], "yeni": 0, "ayni": 0}
        self._log(f"===== {f['ad']} — {donem}: verilen beyanname indiriliyor =====")
        try:
            cikti.firma_klasoru(f["klasor"])        # klasör yoksa en başta dur
            if not f.get("emukellef_id"):
                raise RuntimeError(f"{f['ad']} için firmalar.json'da emukellef_id yok.")
            if not self._acik_mi():
                self._tarayici_baslat(False)
                self._log("Tarayıcı arka planda açıldı.")
            self.oturum = emukellef.oturum_var_mi(self.ctx)
            self._durum_bildir()
            if not self.oturum:
                raise RuntimeError(emukellef.son_engel or "E-Mükellef'e giriş yapılmamış. Giriş yapıp düğmeye yeniden basın.")
            s, belgeler = emukellef.verilen_beyanname(self.ctx, f["emukellef_id"], ay, yil, iptal=self._iptal_mi)
            yabanci = self._yabanci_vkn(f, belgeler)
            if yabanci:                             # başka mükellefin belgesi geldiyse hiçbiri kaydedilmez
                raise RuntimeError(f"E-Mükellef başka VKN'li belge döndürdü ({', '.join(sorted({str(b['vkn']) for b in yabanci}))}; firmanın "
                                   f"numarası {f.get('vkn')}). Hiçbir belge kaydedilmedi; E-Mükellef'te elle kontrol edin.")
            cikti.beyanname_adlari(belgeler)        # asıl + düzeltme varsa düzeltmelere kalıcı ek
            for b in belgeler:
                yol, durum = cikti.beyanname_kaydet(f["ad"], f["klasor"], b, self._log)
                bilgi["ayni" if durum == "ayni" else "yeni"] += 1
                bilgi["belgeler"].append(f"{b['tur']} {b['belge']}" + (f" ({b['ek']})" if b.get("ek") else ""))
                if str(yol.parent) not in bilgi["klasorler"]:
                    bilgi["klasorler"].append(str(yol.parent))
                self._log(f"    {yol.name}: {'zaten vardı (aynı)' if durum == 'ayni' else 'kaydedildi'}")
            bilgi.update(durum=s["durum"], mesaj=s["mesaj"])
        except emukellef.OturumYok as e:
            self.oturum = False
            self._durum_bildir()
            bilgi["mesaj"] = str(e)
        except Exception as e:
            bilgi["mesaj"] = (str(e).splitlines()[0] if str(e) else type(e).__name__)[:400]
        if bilgi["yeni"] or bilgi["ayni"]:
            takip.tetikle(self._log)                 # Beyanname Takip panelinde hemen "verildi" görünsün
        if bilgi["durum"] == "veri":
            self._log(f"Verilen beyanname ({donem}): {len(bilgi['belgeler'])} belge — {bilgi['yeni']} yeni kaydedildi, {bilgi['ayni']} zaten vardı.")
        elif bilgi["durum"] == "kayit_yok":
            self._log(f"Verilen beyanname ({donem}): {bilgi['mesaj']}")
        else:
            self._log(f"HATA: verilen beyanname indirilemedi ({donem}): {bilgi['mesaj']}")
        self._olay("beyanname_bitti", bilgi)

    def _g_gunluk_cek(self, firma, bugun=None):
        """Günlük artımlı fatura çekme (kullanıcı isteği 25.12.2026; bkz. gunluk_cekim.py): bir firmanın faturaları, her kaynağın
        son sorgulanan gününden bugüne çekilir.
          1) Luca (ana hesap, firma tanımlıysa): dört GİB e-Belge ekranında 'GİB'den Getir' (fiş kesilmez), XML kaynağı ayarından
             bağımsız. Hiçbir belge kaydedemeden kesilen ekran ATLA_GUN gün atlanır (entegratör adresinden indirilemeyen belgeler).
          2) E-Mükellef: GİB sorgusu + aktarım yalnız yeni günler için; ardından ilgili ayların listesi taranıp EKSİK XML'ler iner
             (olağan fatura sorgusunun aynısı: Luca öncelikli XML, doğrulama, aynı klasör).
        Sonuç dosyası / Kontrol Özeti / döküm YAZILMAZ (bunlar KDV koşusunda oluşur); yalnız XML'ler dönem klasörüne iner ve durum
        dosyası ilerler. Sonuç ("gunluk_cek_bitti", {firma, durum, ozet, satirlar, durdu}) olayıyla arayüze gider."""
        f = firma
        # e-arşivde GİB'in o anki son günü: gece 00:00–03:00 arası yerel tarihe göre bir gün geridedir (emukellef._gib_earsiv_son_gun)
        ust = {"earsiv": emukellef._gib_earsiv_son_gun()} if bugun is None else {}
        bugun = bugun or date.today()
        bilgi = {"firma": f["ad"], "durum": "hata", "ozet": "", "satirlar": [], "indirilen": 0, "durdu": None}
        basla, dosyalar = time.time(), []
        self._log(f"===== {f['ad']}: günlük fatura çekme =====")

        def satir(kaynak, durum, mesaj):
            bilgi["satirlar"].append({"kaynak": kaynak, "durum": durum, "mesaj": mesaj})
            self._log(f"  {kaynak}: {durum.upper() if durum == 'hata' else durum} — {mesaj}")
        try:
            cikti.firma_klasoru(f["klasor"])        # klasör yoksa en başta dur
            if not f.get("emukellef_id"):
                raise RuntimeError(f"{f['ad']} için firmalar.json'da emukellef_id yok.")
            if not self._acik_mi():
                self._tarayici_baslat(False)
                self._log("Tarayıcı arka planda açıldı.")
            self.oturum = emukellef.oturum_var_mi(self.ctx)
            self._durum_bildir()
            if not self.oturum:
                raise emukellef.OturumYok(emukellef.son_engel or "E-Mükellef'e giriş yapılmamış")
            anahtar_d = gunluk_cekim.firma_anahtari(emukellef.ADRES, f["emukellef_id"])
            self._gunluk_luca(f, anahtar_d, bugun, satir, ust)
            self._gunluk_emk(f, anahtar_d, bugun, satir, dosyalar, ust)
            hatali = sum(1 for x in bilgi["satirlar"] if x["durum"] == "hata")
            bilgi["durum"] = "hata" if hatali else "tamam"
        except emukellef.OturumYok as e:
            self.oturum = False
            self._durum_bildir()
            bilgi["durdu"] = ("E-Mükellef erişimi engellendi (Cloudflare)" if isinstance(e, emukellef.ErisimEngeli) else
                              "E-Mükellef oturumu kapalı")
            self._log(f"HATA: {bilgi['durdu']} ({str(e).splitlines()[0][:150]}).")
        except luca.Iptal:
            bilgi["durdu"] = "İptal edildi"
            self._log("İşlem iptal edildi.")
        except Exception as e:
            satir("Günlük çekim", "hata", (str(e).splitlines()[0] if str(e) else type(e).__name__)[:300])
            self._olay("ayrinti", traceback.format_exc())
        for y in dict.fromkeys(dosyalar):           # bu görevde yeni yazılan XML'ler
            try:
                if str(y).lower().endswith(".xml") and Path(y).stat().st_mtime >= basla - 2:
                    bilgi["indirilen"] += 1
            except OSError:
                pass
        hatali = [x["kaynak"] for x in bilgi["satirlar"] if x["durum"] == "hata"]
        bilgi["ozet"] = (f"{bilgi['indirilen']} yeni XML" + (f", {len(hatali)} SORUN ({', '.join(hatali)[:200]})" if hatali else "")
                         + (f" — {bilgi['durdu']}" if bilgi["durdu"] else ""))
        self._log(f"Günlük fatura çekme — {f['ad']}: {bilgi['ozet']}.")
        self._olay("gunluk_cek_bitti", bilgi)

    def _gunluk_luca(self, f, anahtar_d, bugun, satir, ust=None):
        """Günlük çekimin Luca adımı: dört GİB e-Belge ekranında, her ekranın kendi son gününden itibaren 'GİB'den Getir'.
        Luca kullanılamıyorsa (firma tanımsız, ikinci hesap, giriş yok) E-Mükellef adımı yine çalışır; Luca'nın durumu ilerlemez."""
        sid = str(f.get("luca_sirket_id") or "").strip()
        if not sid:
            return
        if (f.get("luca_hesap") or "ana") == "ikinci":
            self._log("  Luca: ikinci hesaptaki firma (salt okunur); GİB'den Getir yapılmaz.")
            return
        if not self._luca_guncelle(sessiz=True):
            self._durum_bildir()
            satir("Luca", "atlandı", "Luca'ya giriş yapılmamış; GİB'den Getir yapılmadı (giriş yapılınca kaldığı günden sürer).")
            return
        self._durum_bildir()
        pg = luca.luca_sayfasi(self.ctx)
        if pg is None or pg.frame(name="frm4") is None:
            satir("Luca", "atlandı", "Luca penceresi açık değil; GİB'den Getir yapılmadı.")
            return
        ekran_adi = {("alis", "efatura"): "Luca gelen e-fatura", ("satis", "efatura"): "Luca giden e-fatura",
                     ("alis", "earsiv"): "Luca gelen e-arşiv", ("satis", "earsiv"): "Luca giden e-arşiv"}
        for (luca_yon, tur), ekran in luca.AE_BELGE_TURLERI.items():
            ad, kaynak = ekran_adi[(luca_yon, tur)], gunluk_cekim.luca_kaynagi(ekran)
            kayit = gunluk_cekim.firma_durumu(anahtar_d)
            atla = gunluk_cekim.luca_atlanir(kayit, ekran, bugun)
            if atla:
                self._log(f"  {ad}: GİB'den Getir {atla:%d.%m.%Y} gününe kadar atlanıyor (son denemede hiçbir belge kaydedilemedi).")
                continue
            ar = gunluk_cekim.aralik(gunluk_cekim.son_tarih(kayit, kaynak), bugun, tur, (ust or {}).get(tur))
            if ar is None:
                continue
            bas, bit, atlanan = ar
            if atlanan:
                self._log(f"  {ad}: {atlanan[0]:%d.%m.%Y}–{atlanan[1]:%d.%m.%Y} günlük çekimde getirilmedi (uzun ara; KDV koşusunda getirilir).")
            yeni, sorun, donemsiz = 0, None, []
            for yil, ay, b, e in gunluk_cekim.parcalar(bas, bit):
                if self._iptal_mi():
                    raise luca.Iptal("İptal edildi.")
                self._luca_canli()
                try:
                    with self._gib_sirasi(sid):
                        donem_id = luca.firma_sec(pg, sid, yil, ay, self._log, self._iptal_mi)
                        r = self._luca_getir(pg, sid, donem_id, ekran, ay, yil, ad, aralik=(b, e))
                except luca.Iptal:
                    raise
                except luca.DonemYok:               # o ayın mali dönemi Luca'da yok: parça atlanır, sonraki aylar sürer
                    donemsiz.append(f"{ay:02d}/{yil}")
                    continue
                except luca.LucaHatasi as ex:
                    if not self._luca_kontrol():
                        self.luca = False
                        self._durum_bildir()
                        satir("Luca", "atlandı", "Luca oturumu düştü; kalan ekranlarda GİB'den Getir yapılmadı.")
                        return
                    sorun = ("hata", "Luca: " + str(ex).splitlines()[0][:200])
                    break
                yeni += r.get("yeni") or 0
                if r.get("bitis"):
                    gunluk_cekim.ilerlet(anahtar_d, kaynak, date.fromisoformat(r["bitis"]), luca_ac=ekran)
                if not r.get("tam") or (r.get("bitis") and date.fromisoformat(r["bitis"]) < e):
                    if r.get("kesildi") and not r.get("yeni"):
                        gunluk_cekim.ilerlet(anahtar_d, luca_atla=ekran, bugun=bugun)
                        sorun = ("hata", f"{r.get('not') or 'getirme kesildi'} Bu ekran {gunluk_cekim.ATLA_GUN} gün atlanacak.")
                    else:
                        sorun = ("hata", r.get("not") or "GİB'den Getir tamamlanamadı.")
                    break
            ek = (f" Luca'da mali dönemi açılmamış ay(lar) getirilmedi: {', '.join(donemsiz)}." if donemsiz else "")
            if sorun:
                satir(ad, sorun[0], sorun[1] + ek)
            else:
                satir(ad, "tamam", f"{bas:%d.%m}–{bit:%d.%m.%Y} getirildi, {yeni} yeni belge." + ek)

    def _gunluk_emk(self, f, anahtar_d, bugun, satir, dosyalar, ust=None):
        """Günlük çekimin E-Mükellef adımı: dört fatura sorgusu, GİB yalnız yeni günler için sorgulanır (gunluk_cekim.emk_cagrilari);
        her çağrı ilgili ayın listesini tarayıp eksik XML'leri indirir. Durum, tüm çağrılarda kesintisiz sorgulanan güne ilerler."""
        adlar = dict(SORGULAR)
        for anahtar in gunluk_cekim.ANAHTARLAR:
            yon, tur = FATURA_SORGULARI[anahtar]
            ad = adlar.get(anahtar, anahtar)
            son = gunluk_cekim.son_tarih(gunluk_cekim.firma_durumu(anahtar_d), anahtar)
            ar = gunluk_cekim.aralik(son, bugun, tur, (ust or {}).get(tur))
            if ar is None:
                continue
            bas, bit, atlanan = ar
            if atlanan:
                self._log(f"  {ad}: {atlanan[0]:%d.%m.%Y}–{atlanan[1]:%d.%m.%Y} günlük çekimde sorgulanmadı (uzun ara; KDV koşusunda sorgulanır).")
            sonuclar, hatalar, belge_hatasi, yetki_yok = [], [], [], False
            for yil, ay, b, e in gunluk_cekim.emk_cagrilari(bas, bit, tur, onceki_ay=son is not None):
                if self._iptal_mi():
                    raise luca.Iptal("İptal edildi.")
                self._luca_canli()
                self._log(f"E-Mükellef: {ad} — {cikti.AYLAR[ay - 1]} {yil} (GİB {b:%d.%m}–{e:%d.%m.%Y}) …")
                secim = {"firma": f, "ay": ay, "yil": yil, "earsiv_gib": True, "pdf": False, "ae_getir": False, "gib_aralik": (b, e)}
                try:
                    s = self._sorgu_calistir(anahtar, f, ay, yil, secim, dosyalar)
                except (emukellef.OturumYok, luca.Iptal):
                    raise
                except Exception as ex:
                    s = {"durum": "hata", "mesaj": f"{type(ex).__name__}: {str(ex).splitlines()[0][:200] if str(ex) else ''}"}
                    self._olay("ayrinti", traceback.format_exc())
                g = s.get("gunluk") or {}
                gb = date.fromisoformat(g["gib_bitis"]) if g.get("gib_bitis") else None
                sonuclar.append((b, e, gb))
                yetki_yok = yetki_yok or bool(g.get("gib_yetki_yok"))
                belge_hatasi += g.get("belge_hatasi") or []
                if s.get("durum") == "hata":
                    hatalar.append(f"{cikti.AYLAR[ay - 1]} {yil}: {str(s.get('mesaj') or '')[:220]}")
            ileri = gunluk_cekim.son_tam_gun(bas, bit, sonuclar)
            if ileri:
                gunluk_cekim.ilerlet(anahtar_d, anahtar, ileri)
            ek = (f" GİB'de listelenip ayrıntısı alınamayan belge: {', '.join(dict.fromkeys(belge_hatasi))[:200]}." if belge_hatasi else "")
            if hatalar:
                satir(ad, "hata", " | ".join(hatalar)[:600] + ek)
            elif yetki_yok:
                satir(ad, "tamam", "E-Mükellef'te GİB sorgu izni yok; belgeler Luca Akıllı Entegrasyon'dan alındı." + ek)
            elif ileri is None or ileri < bit:
                satir(ad, "hata", f"GİB sorgusu {bit:%d.%m.%Y} gününe kadar tamamlanamadı"
                      + (f" ({ileri:%d.%m.%Y} gününe kadar tamam)" if ileri else "") + "; sonraki çekimde yeniden denenir." + ek)
            else:
                satir(ad, "tamam", f"GİB {bas:%d.%m}–{bit:%d.%m.%Y} sorgulandı." + ek)

    def _g_firma_bilgi(self, firma):
        """'Firma bilgilerini güncelle' (pano): E-Mükellef'te GİB'den sorgu + mükellef kartı -> firma klasörüne (Genel) yazılır."""
        self._log(f"===== {firma['ad']}: firma bilgileri GİB'den güncelleniyor =====")
        self._olay("firma_bilgi_bitti", self._firma_bilgi_yap(firma))

    def _firma_bilgi_yap(self, f, otomatik=False):
        """Firma bilgilerini alıp kaydeder; hata vermez -> sonuç sözlüğü (arayüze 'firma_bilgi_bitti' ile gider)."""
        bilgi = {"firma": f["ad"], "klasor": f["klasor"], "durum": "hata", "mesaj": "", "yol": None, "degisenler": [], "otomatik": otomatik}
        try:
            if f.get("vkn_uyusmazligi"):            # kayıtlı eşleme başka mükellefe ait olabilir: klasöre hiçbir şey yazılmaz
                raise RuntimeError(f"VKN uyuşmazlığı ({f['vkn_uyusmazligi']}): firma bilgileri güncellenmedi, klasöre yazılmadı.")
            cikti.firma_klasoru(f["klasor"])        # klasör yoksa en başta dur
            if not f.get("emukellef_id"):
                raise RuntimeError(f"{f['ad']} için firmalar.json'da emukellef_id yok.")
            if not otomatik:                        # otomatik yenilemede oturum az önceki sorgularla biliniyor (toplu akış bozulmasın)
                if not self._acik_mi():
                    self._tarayici_baslat(False)
                    self._log("Tarayıcı arka planda açıldı.")
                self.oturum = emukellef.oturum_var_mi(self.ctx)
                self._durum_bildir()
                if not self.oturum:
                    raise RuntimeError(emukellef.son_engel or "E-Mükellef'e giriş yapılmamış. Giriş yapıp yeniden deneyin.")
            self._log("E-Mükellef: GİB'den sorgulanıyor (vergi dairesi, vergi türleri, e-defter, NACE, ortak/yönetici, sicil)…")
            b = firma_bilgi.topla(self.ctx, f["emukellef_id"], beklenen_vkn=f.get("vkn", ""), iptal=self._iptal_mi)
            fv = re.sub(r"\D", "", str(f.get("vkn") or ""))
            kv = re.sub(r"\D", "", str(b["kimlik"].get("VKN / TCKN") or ""))
            if fv and kv and fv != kv:              # başka mükellefin kartı geldiyse hiçbir şey yazılmaz
                raise RuntimeError(f"E-Mükellef başka VKN'li mükellef kartı döndürdü ({kv}; firmanın numarası {fv}). Kaydedilmedi.")
            yol, degisen = firma_bilgi.kaydet(f["klasor"], b, f["ad"])
            sorunlu = ([x for x in b["gib_sorgusu"] if x["durum"] == "hata"]
                       or ([] if b["gib_basarili"] else [{"baslik": "GİB sorgusu", "mesaj": "sonuç alınamadı"}]))
            bilgi.update(durum="tamam", yol=str(yol), degisenler=degisen,
                         mesaj=(f"{len(sorunlu)} GİB sorgusu hata verdi: " + ", ".join(x["baslik"] for x in sorunlu)) if sorunlu else "")
            self._log(f"Firma bilgileri kaydedildi: {yol}" + (f" — {len(degisen)} değişiklik (dosyada)" if degisen else ""))
            for x in sorunlu:
                self._log(f"UYARI: GİB sorgusu ({x['baslik']}): {x['mesaj'][:200]}")
        except emukellef.OturumYok as e:
            self.oturum = False
            self._durum_bildir()
            bilgi["mesaj"] = str(e)
        except Exception as e:
            bilgi["mesaj"] = (str(e).splitlines()[0] if str(e) else type(e).__name__)[:400]
            if isinstance(e, firma_bilgi.KartYapisi):       # tanı: sayfanın yapısı (değer içermez) ayrıntı günlüğüne
                self._olay("ayrinti", "Mükellef kartı yapısı (değer içermez): " + e.yapi)
        if bilgi["durum"] != "tamam":
            self._log(f"HATA: firma bilgileri alınamadı: {bilgi['mesaj']}")
        return bilgi

    def _g_emk_aktar(self, tarih_bas, tarih_bit, sgk=True, yalniz_listele=False):
        """'GİB'den E-Mükellef'e aktar' düğmesi (kullanıcı isteği 25.11.2026): E-Mükellef masaüstü programını sürerek GİB'de verilmiş,
        siteye henüz yüklenmemiş beyanname / tahakkukları aktarır (emk_masaustu.py). Mükelleflere gönderim YAPILMAZ.
        Sonuç ("aktar_bitti", {...}) olayıyla arayüze gider."""
        self._log(f"===== GİB → E-Mükellef beyanname aktarma ({tarih_bas} – {tarih_bit})" + (" — yalnız listeleme" if yalniz_listele else "") + " =====")
        try:
            b = emk_masaustu.aktar(self._log, tarih_bas, tarih_bit, sgk=sgk, yalniz_listele=yalniz_listele, iptal=self._iptal_mi)
        except Exception as e:                      # beklenmeyen hata: ayrıntı (sayfa içeriği olabilir) günlüğe yazılmaz
            b = {"durum": "hata", "mesaj": f"Beklenmeyen hata ({type(e).__name__}).", "bulunan": 0, "isaretli": 0, "evraklar": [],
                 "evrak_ayrinti": [], "yuklenen": []}
        self._log(("HATA: aktarma tamamlanamadı: " if b["durum"] == "hata" else "Aktarma: ") + b["mesaj"])
        self._olay("aktar_bitti", b)

    # ------------------------------------------------------------ KDV ve kâr/zarar raporu (kullanıcı isteği 20.11.2026)
    def _g_kdv_kar_raporu(self, firma, ay, yil):
        """Luca'dan ayın mizanı, dönem başından mizan ve Defteri Kebir indirilir (dosyalar firma klasörüne kaydedilir), KDV ve
        kâr/zarar durumu hesaplanır (kdv_kar.py). Sonuç ("kdvkar_bitti", {...}) olayıyla arayüze gider; ekranda gösterilir."""
        if (firma or {}).get("luca_hesap") == "ikinci" and self.luca_hesap != "ikinci":
            return self._yan_al()._g_kdv_kar_raporu(firma, ay, yil)
        f, donem = firma, f"{cikti.AYLAR[ay - 1]} {yil}"
        bilgi = {"firma": f["ad"], "klasor": f["klasor"], "ay": ay, "yil": yil, "donem": donem, "durum": "hata", "mesaj": "", "rapor": None}
        self._log(f"===== {f['ad']} — {donem}: KDV ve kâr/zarar raporu =====")
        try:
            cikti.firma_klasoru(f["klasor"])        # klasör yoksa en başta dur
            sid = str(f.get("luca_sirket_id") or "").strip()
            if not sid:
                raise RuntimeError("Bu firma için Luca firması tanımlı değil.")
            if not self._acik_mi():
                self._tarayici_baslat(False)
                self._log("Tarayıcı arka planda açıldı.")
            luca_var = self._luca_guncelle()
            self._durum_bildir()
            pg = luca.luca_sayfasi(self.ctx) if luca_var else None
            if pg is None or pg.frame(name="frm4") is None:
                raise RuntimeError("Luca'ya giriş yapılmamış. 'Luca girişi' ile giriş yapıp düğmeye yeniden basın.")
            veri, notlar, onbellek = {}, [], {}
            for anahtar in ("luca_kebir", "luca_mizan_ay", "luca_mizan_yil"):    # kebir önce: mizanlar ondan hesaplanır
                if self._iptal_mi():
                    raise Iptal()
                ad = luca_sorgu.AD[anahtar]
                self._log(f"{ad} …")
                try:
                    s, dosya = luca_sorgu.calistir(anahtar, self.ctx, pg, sid, ay, yil, self._log, self._iptal_mi, onbellek=onbellek)
                except luca.Iptal:
                    raise Iptal()
                except luca.LucaHatasi as e:
                    if anahtar != "luca_kebir" or not self._luca_kontrol():
                        raise                       # mizan olmadan rapor olmaz; oturum düştüyse de dur
                    notlar.append(f"Defteri Kebir alınamadı ({str(e)[:120]}); kâr/zarar hesaplanamadı, KDV tutarları brüt alındı.")
                    self._log(f"UYARI: {ad} alınamadı: {str(e)[:160]}")
                    continue
                if dosya:
                    yol, durum = cikti.luca_kaydet(f["ad"], f["klasor"], yil, ay, dosya["tur"], dosya["bayt"], dosya["bas"], dosya["bit"], self._log)
                    self._log(f"    {yol.name}: {'zaten vardı (aynı)' if durum == 'ayni' else 'kaydedildi'}")
                veri[anahtar] = (s, dosya)
            s_ay, _ = veri["luca_mizan_ay"]
            s_yil, d_yil = veri["luca_mizan_yil"]
            kebir = veri.get("luca_kebir")
            donem_bas = d_yil["bas"]
            if s_yil["durum"] != "veri":
                bilgi.update(durum="kayit_yok", mesaj=f"Luca'da {donem_bas:%d.%m.%Y} – {donem} sonu arasında hiç hareket yok; rapor düzenlenemedi.")
            else:
                if s_ay["durum"] != "veri":
                    notlar.append(f"{donem} içinde Luca'da hiç hareket yok (kayıtlar henüz işlenmemiş olabilir).")
                rapor = kdv_kar.rapor_kur(f["ad"], ay, yil, donem_bas, s_ay["satirlar"], s_yil["satirlar"],
                                          luca.xlsx_satirlari(kebir[1]["bayt"]) if kebir and kebir[1] else None, notlar)
                bilgi.update(durum="veri", rapor=rapor)
                # rapor kendiliğinden PDF olarak kaydedilir (kullanıcı isteği 20.11.2026); kayıt hatası raporu engellemez
                bilgi["kayit"] = self._rapor_dosyasi(rapor, f["ad"], f["klasor"], yil, ay, "pdf")
        except Iptal:
            raise
        except Exception as e:
            if isinstance(e, luca.LucaHatasi) and not self._luca_kontrol():
                self.luca = False
                self._durum_bildir()
            bilgi["mesaj"] = (str(e).splitlines()[0] if str(e) else type(e).__name__)[:400]
        if bilgi["durum"] == "veri":
            self._log(f"KDV ve kâr/zarar raporu hazır ({donem}): " + "; ".join(f"{e_}: {d_}" for e_, d_, _ in bilgi["rapor"]["ozet"]))
        else:
            self._log(("HATA: " if bilgi["durum"] == "hata" else "") + f"KDV ve kâr/zarar raporu ({donem}): {bilgi['mesaj']}")
        self._olay("kdvkar_bitti", bilgi)

    def _rapor_dosyasi(self, rapor, firma, klasor, yil, ay, tur):
        """Raporu dönemin 02_Raporlar klasörüne PDF ya da Excel olarak yazar -> {tur, yol, durum, hata}. Aynı içerikli dosya varsa
        yeniden yazılmaz (PDF'te metin, Excel'de hücreler karşılaştırılır; yalnız logo değiştiyse aynı sayılır). PDF, ayrı
        (profilsiz, penceresiz) bir Chrome'da HTML'den üretilir; programın kendi tarayıcısına dokunulmaz. Hata yükseltmez."""
        sonuc = {"tur": tur, "yol": None, "durum": "", "hata": ""}
        try:
            if tur == "xlsx":
                bayt = kdv_kar.excel(rapor)

                def ayni(eski, yeni):
                    try:
                        return cikti._xlsx_hucre_ozeti(eski) == cikti._xlsx_hucre_ozeti(yeni)
                    except Exception:
                        return False
            else:
                tarayici = self.p.chromium.launch(channel="chrome", headless=True, **sistem.chrome_ek())
                try:
                    sayfa = tarayici.new_page()
                    sayfa.set_content(kdv_kar.html(rapor, ayar.logo_oku()), wait_until="load")
                    bayt = sayfa.pdf(format="A4", print_background=True,
                                     margin={"top": "14mm", "bottom": "14mm", "left": "13mm", "right": "13mm"})
                finally:
                    tarayici.close()
                ayni = cikti._pdf_ayni
            hedef = cikti.donem_klasoru(klasor, yil, ay, "02_Raporlar", gunluk=self._log)
            ad = cikti.temiz_ad(f"{firma} {yil}-{ay:02d} KDV ve Kar-Zarar Durumu")
            yol, durum = cikti.belge_kaydet(hedef, ad, "." + tur, bayt, ayni_mi=ayni, gunluk=self._log)
            sonuc.update(yol=str(yol), durum=durum)
            self._log(f"Rapor {'zaten kayıtlı (aynı içerik)' if durum == 'ayni' else 'kaydedildi'}: {yol}")
        except Exception as e:
            sonuc["hata"] = (str(e).splitlines()[0] if str(e) else type(e).__name__)[:300]
            self._log(f"HATA: rapor kaydedilemedi: {sonuc['hata']}")
        return sonuc

    def _g_rapor_kaydet(self, rapor, firma, klasor, yil, ay, tur):
        """Rapor penceresindeki 'PDF' / 'Excel' düğmeleri: dosyayı yazar (aynısı varsa yazmaz) ve arayüze bildirir (dosya açılır)."""
        self._olay("rapor_kaydedildi", self._rapor_dosyasi(rapor, firma, klasor, yil, ay, tur))

    def _g_mihsap_md_baslat(self, yeniden=False):
        """Ayarlar menüsü / komut: Mihsap Desktop'u bağlantı portuyla açar (yeniden=True: portsuz açıksa nazikçe kapatıp açar)."""
        neden = mihsap_masaustu.hazirla(self._log, yeniden=yeniden)
        self._log("Mihsap Desktop hazır (bağlantı portuyla açık)." if neden is None else f"UYARI: {neden}.")

    def _g_son_unut(self, sessiz=True):
        """Kayıt klasörü değişti: son çalıştırmanın 'yalnız hatalıları tekrar dene' durumu unutulur (eski sonuçlar yeni klasöre yazılmasın)."""
        self.son = None

    def _g_tekrar(self, firma_ek=None):
        """Son çalıştırmada hata veren / çalıştırılmayan sorguları yeniden çalıştırır; öncekilerle birleştirip dosyaları yeniden yazar.
        firma_ek: çalıştırmadan sonra tanımlanan firma bilgisi (ör. {'luca_sirket_id': ...}) eski seçime aktarılır."""
        d = self.son
        if not d:
            self._log("Tekrar denenecek bir çalıştırma yok; Başlat'a basın.")
            return
        if firma_ek:
            d["secim"]["firma"].update(firma_ek)
        hedef = [i for i, s in enumerate(d["sonuclar"]) if s["durum"] in ("hata", "calistirilmadi")]
        if not hedef and not d.get("yazma_hatalari"):
            self._log("Tekrar denenecek hatalı sorgu yok.")
            return
        f, ay, yil = d["secim"]["firma"], d["secim"]["ay"], d["secim"]["yil"]
        ne = f"{len(hedef)} sorgu tekrar deneniyor" if hedef else "dosya kaydı yeniden deneniyor"
        self._log(f"===== {f['ad']} — {cikti.AYLAR[ay - 1]} {yil}: {ne} =====")
        d["engel"] = self._hazir_mi([d["secilen"][i][0] for i in hedef], f.get("luca_hesap") or "ana") if hedef else bos_engel()
        for i in hedef:
            d["deneme"][i] = 0
        self._calistir_kaydet(d, hedef)

    def _calistir_kaydet(self, d, hedef):
        """d: çalıştırma durumu; hedef: çalıştırılacak sorgu indisleri. Sonunda TÜM sonuçlarla dosyalar yazılır."""
        secim, secilen, sonuclar, deneme = d["secim"], d["secilen"], d["sonuclar"], d["deneme"]
        dokum_kayitlari, dosyalar = d["dokum_kayitlari"], d["dosyalar"]
        f, ay, yil = secim["firma"], secim["ay"], secim["yil"]
        self._luca_onbellek = d.setdefault("luca_onbellek", {})     # bu koşunun kebiri: mizanlar ondan hesaplanır (luca_sorgu)
        durdu = None                                # yalnız kullanıcı iptali: kalan her şeyi durdurur
        engel = {**bos_engel(), **(d.get("engel") or {})}     # hizmet -> neden (giriş yok / oturum düştü)
        dusen = []                                  # çalışma sırasında düşen oturumlar (sonuç panelinde görünür)

        def bildir(i, durum):
            veri = {"anahtar": secilen[i][0], "durum": durum}
            s = sonuclar[i]
            if s is not None and durum == s["durum"]:
                veri.update({"kisa": kisa_sonuc(secilen[i][0], s), "mesaj": s["mesaj"], "kapsam": s["kapsam"], "acil": bool(acil_metni(s))})
            self._olay("sorgu_durum", veri)

        for i in hedef:                             # arayüzde çalışacak kutular "bekliyor" olur
            bildir(i, "bekliyor")

        def calistir(i, isci=self, dosyalar=dosyalar):
            """i. sorguyu bir kez çalıştırır; sonuç sonuclar[i]'ye yazılır. İptalde durdurma nedeni döner. isci: self (ana işçi) ya da
            Luca şeridi (yalnız Luca sorguları, şeridin iş parçacığında, kendi dosya listesiyle; oturumu düşerse SERIT_DUSTU döner)."""
            anahtar, ad = secilen[i]
            deneme[i] += 1
            bildir(i, "calisiyor")
            for o in (self, self.yan) if isci is self else (isci,):    # uzun koşuda Luca ekranı kilitlenmesin (ana + ikinci hesap)
                if o is not None:
                    o._luca_canli()
            isci._log(("" if anahtar in LUCA_SORGULARI or anahtar in MIHSAP_SORGULARI else "E-Mükellef: ") + f"{ad} …" + (f" (deneme {deneme[i]})" if deneme[i] > 1 else ""))
            try:
                s = (self._sorgu_calistir(anahtar, f, ay, yil, secim, dosyalar, dokum_kayitlari) if isci is self else
                     isci._luca_sorgu(anahtar, f, ay, yil, dosyalar, secim))
                if anahtar in GIB_GUNCELLENEN and not secim.get("earsiv_gib") and s["durum"] != "calistirilmadi":
                    s["mesaj"] = "GİB'den yeniden sorgulanmadı (E-Mükellef'te kayıtlı liste; yeni belgeler eksik olabilir). " + s["mesaj"]
            except emukellef.OturumYok as e:
                self._log(f"HATA: {e}")
                deneme[i] -= 1                      # tamamlanmayan deneme sayılmaz
                neden = "E-Mükellef erişimi engellendi (Cloudflare)" if isinstance(e, emukellef.ErisimEngeli) else "E-Mükellef oturumu düştü"
                if sonuclar[i] is None or sonuclar[i]["durum"] == "calistirilmadi":
                    sonuclar[i] = emukellef.calistirilmadi(ad, neden)
                bildir(i, sonuclar[i]["durum"])
                self.oturum = False
                self._durum_bildir()
                engel["emukellef"] = neden          # yalnız E-Mükellef sorguları durur; Luca sürer
                dusen.append(engel["emukellef"])
                return None
            except LucaOturumYok as e:
                if isci is not self:                # paralel oturum: ana Luca oturumu etkilenmez, sorgu orada yeniden çalışır
                    isci._log(f"Luca şeridinin oturumu düştü ({str(e).splitlines()[0][:150]}); Luca sorguları ana oturumda sürecek.")
                    deneme[i] -= 1
                    bildir(i, "bekliyor")
                    return SERIT_DUSTU
                self._log(f"HATA: Luca oturumu düştü ({str(e).splitlines()[0][:150]}).")
                deneme[i] -= 1
                if sonuclar[i] is None or sonuclar[i]["durum"] == "calistirilmadi":
                    sonuclar[i] = emukellef.calistirilmadi(ad, "Luca oturumu düştü")
                bildir(i, sonuclar[i]["durum"])
                self._luca_hedef(f).luca = False
                self._durum_bildir()
                engel["luca"] = "Luca oturumu düştü"
                dusen.append(engel["luca"])
                return None
            except mihsap.MihsapOturumYok as e:
                self._log(f"HATA: Mihsap oturumu düştü ({str(e).splitlines()[0][:150]}).")
                deneme[i] -= 1
                if sonuclar[i] is None or sonuclar[i]["durum"] == "calistirilmadi":
                    sonuclar[i] = emukellef.calistirilmadi(ad, "Mihsap oturumu düştü")
                bildir(i, sonuclar[i]["durum"])
                self.mihsap = False
                self._durum_bildir()
                engel["mihsap"] = "Mihsap oturumu düştü"
                dusen.append(engel["mihsap"])
                return None
            except mihsap_masaustu.MasaustuEngel as e:
                self._log(f"HATA: {str(e).splitlines()[0][:200]}.")
                deneme[i] -= 1
                if sonuclar[i] is None or sonuclar[i]["durum"] == "calistirilmadi":
                    sonuclar[i] = emukellef.calistirilmadi(ad, str(e)[:150])
                bildir(i, sonuclar[i]["durum"])
                engel["mihsap_md"] = str(e)[:150]
                dusen.append(engel["mihsap_md"])
                return None
            except mihsap.MihsapHatasi as e:
                s = emukellef._sonuc(ad, "", "hata", f"Mihsap: {str(e).splitlines()[0]}")
            except luca.Iptal:
                deneme[i] -= 1
                if sonuclar[i] is None:
                    sonuclar[i] = emukellef.calistirilmadi(ad, "İptal edildi")
                bildir(i, sonuclar[i]["durum"])
                return "İptal edildi"
            except luca.LucaHatasi as e:            # Luca rapor/istek hatası: sonuç hata olur, otomatik tekrar denenir
                s = emukellef._sonuc(ad, "", "hata", f"Luca: {str(e).splitlines()[0]}")
            except Exception as e:                  # kayıt hatası vb.: sonucu hata olarak yaz, devam et
                s = emukellef._sonuc(ad, "", "hata", f"Kayıt/işlem hatası: {str(e).splitlines()[0]}")
                self._olay("ayrinti", traceback.format_exc())
            md_engel = s.pop("_md_engel", None)
            if md_engel:                            # Mihsap Desktop elle işlem istiyor: okunanlar sonuçta, bu hizmet durur
                engel["mihsap_md"] = md_engel[:150]
                dusen.append(engel["mihsap_md"])
            onceki = sonuclar[i]
            if (onceki and deneme[i] > 1 and s["durum"] == "hata" and onceki.get("durum") == "hata"
                    and len(onceki.get("satirlar") or []) > len(s.get("satirlar") or [])):
                # Tekrar denemesi daha AZ satırla hata verdi (ör. zaman aşımı): önceki denemenin satırları kaybolmasın (21.12.2026)
                isci._log(f"  {ad}: son deneme daha eksik sonuç verdi ({s['mesaj'][:150]}); önceki denemenin sonucu korunuyor.")
                onceki["mesaj"] = onceki["mesaj"].split(" [son deneme: ")[0] + f" [son deneme: {s['mesaj'][:200]}]"
                s = onceki
            sonuclar[i] = s
            bildir(i, s["durum"])
            ozet = cikti.DURUM_ADI.get(s["durum"], s["durum"]).upper() if s["durum"] in ("veri", "hata") else cikti.DURUM_ADI.get(s["durum"], s["durum"])
            tutar = f" — toplam {s['toplam']:,.2f}" if isinstance(s["toplam"], (int, float)) else ""
            isci._log(f"  {ad} ({s['kapsam']}): {ozet}{tutar}. {s['mesaj']}")
            return None

        def yurut(indisler, ilk, isci=self, dosyalar=dosyalar, durdu=None):
            """Sorguları verilen sırayla bir işçide çalıştırır (ilk: ilk tur; çalışmayanlar 'çalıştırılmadı' yazılır). -> (durdu, kalan)"""
            for n, i in enumerate(indisler):
                if durdu or isci._iptal_mi():
                    durdu = durdu or "İptal edildi"
                neden = durdu or engel[hizmet(secilen[i][0])]      # tekrar turunda oturumu düşen hizmet yeniden denenmez
                if neden:
                    if ilk:
                        if sonuclar[i] is None:
                            sonuclar[i] = emukellef.calistirilmadi(secilen[i][1], neden)
                        bildir(i, sonuclar[i]["durum"])
                    continue
                r = calistir(i, isci, dosyalar)
                if r is SERIT_DUSTU:
                    return None, indisler[n:]
                durdu = r
            return durdu, []

        serit_kapali = False                        # bu koşuda şerit bir kez kullanılamadıysa yeniden denenmez

        def tur_calistir(indisler, ilk):
            """Bir tur: Luca sorguları şeritte, diğerleri burada aynı anda; şerit yoksa hepsi burada sırayla. -> durdu"""
            nonlocal serit_kapali
            luca_i = [i for i in indisler if hizmet(secilen[i][0]) == "luca"]
            diger = [i for i in indisler if i not in luca_i]
            serit = None
            if (luca_i and not engel["luca"] and not serit_kapali and not self._iptal_mi()
                    and any(not engel[hizmet(secilen[i][0])] for i in diger)):
                try:
                    serit, neden = self._serit_al(f)
                except Exception as e:
                    neden = type(e).__name__
                if serit is None:
                    serit_kapali = True
                    if neden:
                        self._log(f"Luca sorguları paralel çalıştırılmıyor ({neden}); koşu sırayla yürüyor.")
            if serit is None:
                return yurut(indisler, ilk)[0]
            serit_dosyalari = []                    # şeridin kendi listesi: ana işçi 'dosyalar'ı koşu sırasında yeniden kurabiliyor
            ortak = {({"gelen": "alis", "giden": "satis"}[y], t) for y, t in (FATURA_SORGULARI[secilen[i][0]] for i in diger
                     if secilen[i][0] in FATURA_SORGULARI)} if self._fatura_getir_acik(secim) and self._fatura_luca_oncelikli(f) else set()

            def serit_islevi(isci):
                isci._luca_onbellek, isci._getir_ortak = self._luca_onbellek, ortak
                isci.salt_okuma = self.salt_okuma         # salt okunur koşuda şerit de Luca'ya yazmaz
                is_.durdu, is_.kalan = yurut(luca_i, ilk, isci, serit_dosyalari)
            is_ = SeritIsi(serit_islevi, luca_i)
            serit.gonder("kosu", is_=is_)
            try:
                durdu = yurut(diger, ilk)[0]
            finally:                                # şerit çalışırken koşudan çıkılmaz (sonraki firmaya taşmasın)
                bende = is_.al("ana")
                while not bende and not is_.bitti.wait(0.5):
                    self._iptal_mi()                # canlı önizleme eşitlemesi
                    self._luca_canli()
            dosyalar.extend(serit_dosyalari)
            if is_.hata or (is_.kalan and not bende):
                serit_kapali = True
            if bende and not (durdu or self._iptal_mi()):
                self._log(f"Luca sorguları ana oturumda sırayla çalışıyor (paralel oturum {'açılamadı: ' + is_.hata if is_.hata else 'henüz hazır değil'}).")
            durdu = durdu or is_.durdu
            return yurut(is_.kalan, ilk, durdu=durdu)[0] if is_.kalan else durdu

        durdu = tur_calistir(hedef, True)

        # Hata veren sorguları otomatik tekrar dene (en fazla 2 tur: 10 sn, 30 sn sonra)
        kalici_i = [i for i in hedef if sonuclar[i] and sonuclar[i]["durum"] == "hata"
                    and (sonuclar[i].get("kalici") or emukellef.kalici_hata(sonuclar[i].get("mesaj")))]
        if kalici_i:                                # kalıcı hata (parametre/yetki/tanımsız): beklemek düzeltmez (11.12.2026)
            self._log(f"{len(kalici_i)} sorgu kalıcı hata verdi, otomatik yeniden denenmeyecek: " + ", ".join(secilen[i][1] for i in kalici_i))
        for tur, bekle in enumerate((10, 30), start=2):
            hatali_i = [i for i in hedef if sonuclar[i] and sonuclar[i]["durum"] == "hata" and not engel[hizmet(secilen[i][0])]
                        and i not in kalici_i]
            if not hatali_i or durdu:
                break
            self._log(f"Hata veren {len(hatali_i)} sorgu {bekle} sn sonra tekrar denenecek ({tur}. deneme)…")
            for _ in range(bekle):
                if self._iptal_mi():
                    break
                time.sleep(1)
            durdu = tur_calistir(hatali_i, False)
        for i in hedef:
            s = sonuclar[i]
            if s and deneme[i] > 1:
                s["mesaj"] += (f" ({deneme[i]}. denemede alındı)" if s["durum"] != "hata" else f" ({deneme[i]} denemede de hata)")
        for i, s in enumerate(sonuclar):
            if s is None:
                sonuclar[i] = emukellef.calistirilmadi(secilen[i][1], durdu or engel[hizmet(secilen[i][0])] or "Çalıştırılmadı")
            if i in hedef:
                bildir(i, sonuclar[i]["durum"])    # son durum (tekrarlar dahil) arayüzde kesinleşir
        durdu = durdu or (" / ".join(dusen) if dusen else None)      # panelde: iptal ya da çalışırken düşen oturum
        bitis = {"durdu": durdu, "ozet": None, "dokum": None, "donem_klasoru": None, "tebligat_klasoru": None}
        yazma = d["yazma_hatalari"] = []            # dosya kaydı hataları: sonuç panelinde görünür, tekrar denenebilir
        if sonuclar:
            try:
                yollar = cikti.emukellef_kaydet(f["ad"], f["klasor"], yil, ay, sonuclar,
                                                {"emukellef_id": f.get("emukellef_id"), "luca_sirket_id": f.get("luca_sirket_id")}, self._log)
                dosyalar[:0] = [y for y in yollar if y not in dosyalar]
                self._olay("klasor", str(yollar[0].parent))
                if any(s.get("durum") == "veri" and str(s.get("sorgu", "")).startswith(("Ödeme / Alındı", "KDV 2 Ödeme")) for s in sonuclar):
                    takip.tetikle(self._log)         # ödeme görünüyorsa Beyanname Takip'te 'ödendi' işaretlensin
            except Exception as e:
                yazma.append(("Sonuç dosyası yazılamadı", str(e).splitlines()[0]))
                self._log(f"HATA: sonuç dosyası yazılamadı: {str(e).splitlines()[0]}")
                self._olay("ayrinti", traceback.format_exc())
        kayitlar = [k for liste in dokum_kayitlari.values() for k in liste]
        calisan = {FATURA_SORGULARI[k] for k in dokum_kayitlari}
        # Birikim (kullanıcı kararı 19.11.2026): özet ve döküm, dönemin tüm çalıştırmalarındaki en güncel başarılı sonuçlarla kurulur.
        birlesik, kayit_tum, tur_tum = sonuclar, kayitlar, calisan
        try:
            birlesik = birikim.birlestir(sonuclar, birikim.onceki_sonuclar(f["klasor"], yil, ay, self._log), [ad for _, ad in SORGULAR])
            kayit_tum, tur_tum = birikim.dokum_kayitlari(f, f["klasor"], yil, ay, birlesik, kayitlar)
        except Exception as e:                      # birikim kurulamazsa yalnız bu çalıştırmanın sonuçlarıyla sürer
            birlesik, kayit_tum, tur_tum = sonuclar, kayitlar, calisan
            self._log(f"UYARI: önceki çalıştırmaların sonuçları birleştirilemedi ({str(e).splitlines()[0]}); özet yalnız bu çalıştırmayı içeriyor.")
            self._olay("ayrinti", traceback.format_exc())
        if tur_tum:                                 # fatura sorgusu bu çalıştırmada olmasa da döküm dönemin tamamıyla güncel tutulur
            try:
                bayt, icerik, notlar = dokum.excel(f["ad"], f"{cikti.AYLAR[ay - 1]} {yil}", kayit_tum, tur_tum)
                yol, sonuc = cikti.dokum_kaydet(f["ad"], f["klasor"], yil, ay, bayt, icerik, self._log)
                bitis["dokum"] = str(yol)
                self._log(f"Fatura dökümü ({len(kayit_tum)} fatura, dönemin tamamı): {yol.name}" + (" — zaten vardı" if sonuc == "ayni" else ""))
                for n in notlar:
                    self._log("  Not: " + n)
            except Exception as e:
                yazma.append(("Fatura dökümü yazılamadı", str(e).splitlines()[0]))
                self._log(f"HATA: fatura dökümü yazılamadı: {str(e).splitlines()[0]}")
                self._olay("ayrinti", traceback.format_exc())
        if sonuclar:
            try:
                yol, sonuc = self._ozet_yaz(f, ay, yil, secim, birlesik, kayit_tum)
                bitis["ozet"] = str(yol)
                tasinan = sum(1 for s in birlesik if not s.get("bu_calistirma", True))
                self._log(f"Kontrol özeti (birikimli; KDV kontrolüne bununla başlayın): {yol.name}" + (" — zaten vardı" if sonuc == "ayni" else "")
                          + (f" — {tasinan} sorgunun sonucu önceki çalıştırmalardan alındı" if tasinan else ""))
            except Exception as e:
                yazma.append(("Kontrol özeti yazılamadı", str(e).splitlines()[0]))
                self._log(f"HATA: kontrol özeti yazılamadı: {str(e).splitlines()[0]}")
                self._olay("ayrinti", traceback.format_exc())
        hatali = [s["sorgu"] for s in sonuclar if s["durum"] == "hata"]
        sayim = {k: sum(s["durum"] == k for s in sonuclar) for k in ("veri", "kayit_yok", "hata", "calistirilmadi")}
        self._log(f"Özet: {sayim['veri']} veri var, {sayim['kayit_yok']} kayıt yok, {sayim['hata']} hata, {sayim['calistirilmadi']} çalıştırılmadı.")
        if hatali:
            self._log("HATA olan sorgular: " + ", ".join(hatali))
        self._log(f"Sonuç dosyası: {dosyalar[0] if dosyalar else '-'}")
        self._log("Bitti." if not durdu else f"Durduruldu: {durdu}.")
        try:
            firma_k = cikti.firma_klasoru(f["klasor"])
            donem = firma_k / "KDV" / f"{yil}-{ay:02d}"
            bitis["donem_klasoru"] = str(donem) if donem.is_dir() else None
            bitis["tebligat_klasoru"] = str(firma_k / "E-Tebligat") if (firma_k / "E-Tebligat").is_dir() else None
        except Exception:
            pass
        bitis.update({"sayim": sayim, "fatura_sayisi": len(kayitlar), "firma": f["ad"], "donem": f"{cikti.AYLAR[ay - 1]} {yil}",
                      "acil": [f"{s['sorgu']}: {acil_metni(s)}" for s in sonuclar if acil_metni(s)],
                      "hatalar": [(s["sorgu"], s["mesaj"][:220]) for s in sonuclar if s["durum"] == "hata"] + yazma,
                      "eksik": sayim["hata"] + sayim["calistirilmadi"] + len(yazma)})
        self.son = d
        self._olay("bitti", bitis)


class LucaYanOturum(Isci):
    """İkinci Luca hesabının oturumu (15.12.2026, kullanıcı isteği). Kendi iş parçacığı YOKTUR: ana işçinin iş parçacığında, onun
    sync_playwright'ıyla, ayrı kalıcı profilde (chrome-profil-luca-ikinci) çalışır; Luca yöntemleri self.ctx kullandığından Isci'ninkiler
    aynen geçerlidir. İptal ana işçiyle ortaktır. Otomatik giriş yoktur (kullanıcı kodu her girişte yazar); salt okunurdur
    (GİB'den Getir, ünvan yazma, UTTS kaydı, komut yazması kapalı). Olaylar ana işçinin kuyruğuna hesap bilgisiyle gider."""

    def __init__(self, ana):
        self.onizleme_adi = "Luca 2. hesap"
        super().__init__(ana.olaylar, profil=PROFIL.parent / "chrome-profil-luca-ikinci", baslat=False)
        self.ana = ana
        self.p = ana.p
        self.iptal_istendi = ana.iptal_istendi
        self.luca_hesap = "ikinci"
        self.salt_okuma = True
        self.ekran_disi_tercih = True               # Luca gizli (headless) tarayıcıda açılmıyor: hep ekran dışı gerçek pencere

    def _olay(self, tur, veri=None):
        if tur == "log":
            self._onizleme_not(veri)
        if tur == "durum":                          # durumu ana işçi bildirir (luca2 alanıyla)
            self.ana._durum_bildir()
            return
        if tur == "luca_firmalar":
            tur = "luca_firmalar_ikinci"
        elif tur in ("luca_giris_sonuc", "luca_giris_dogrulama") and isinstance(veri, dict):
            veri = {**veri, "hesap": "ikinci"}
        self.olaylar.put((tur, veri))

    def _yan_al(self):
        return self

    def _luca_hedef(self, f):
        return self

    def _luca_oto_oturum(self):
        raise GirisYapilamadi("ikinci Luca hesabında otomatik giriş yok; programdan 'Luca girişi (ikinci hesap)' ile girin")

    def _g_luca_oto_giris(self):
        raise GirisYapilamadi("ikinci Luca hesabında otomatik giriş yok")


class LucaSerit(Isci):
    """Paralel koşunun Luca şeridi (22.12.2026): kendi iş parçacığı + kendi sync_playwright'ı + kendi Chrome profili ve Luca oturumu olan
    işçi. YALNIZ koşunun Luca sorgularını (SeritIsi) çalıştırır; komut.py'nin yazma işleri buraya gelmez (onlar luca_havuz.py'de).
    Ana Luca hesabına kayıtlı bilgiyle kendisi girer (havuzla aynı yol: GIRIS_KILIDI, Authenticator adımı). Oturum ana oturumla aynı
    Luca hesabında değilse kullanılmaz. İptal işareti ve GİB'den Getir önbelleği ana işçiyle ortaktır."""

    def __init__(self, ana):
        self.onizleme_adi = "Luca şeridi"
        super().__init__(ana.olaylar, profil=PROFIL.parent / "chrome-profil-luca-kosu", baslat=False)
        self.ana = ana
        self.iptal_istendi = ana.iptal_istendi
        self._getir_onbellek = ana.__dict__.setdefault("_getir_onbellek", {})
        self.ceza, self.ceza_neden = 0.0, ""        # time.monotonic(): bu ana kadar kullanılmaz
        self.son_is = time.monotonic()
        self.thread = threading.Thread(target=self._calis, name="luca-serit", daemon=True)
        self.thread.start()

    def _olay(self, tur, veri=None):
        """Yalnız günlük: ana işçinin durum/giriş olayları karışmaz (sorgu durumlarını koşu, ana işçinin adıyla bildirir)."""
        if tur == "log":
            self._onizleme_not(veri)
        if tur in ("log", "ayrinti"):
            self.olaylar.put((tur, f"[Luca şeridi] {veri}"))

    def _yan_al(self):
        return self

    def _luca_hedef(self, f):
        return self

    def _calis(self):
        try:
            with sync_playwright() as p:
                self.p = p
                try:
                    son_canli = time.monotonic()
                    while True:
                        try:
                            _, gorev, kw = self.gorevler.get(timeout=30)
                        except queue.Empty:
                            if time.monotonic() - son_canli >= 240 or havuz_isci_sayisi() >= SERIT_HAVUZ_SINIRI:
                                son_canli = time.monotonic()
                                self._bosta()
                            continue
                        if gorev == "kapat":
                            break
                        if gorev == "onizle":
                            self._onizleme_esitle()
                        elif gorev == "kosu":
                            self._kosu(**kw)
                            self.son_is = time.monotonic()
                finally:
                    self._tarayici_kapat()
        except Exception as e:                      # alınmamış işi ana işçi kendisi yapar (SeritIsi.al)
            self._olay("ayrinti", f"durdu: {type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}")

    def _bosta(self):
        if self.ctx is None:
            return
        if time.monotonic() - self.son_is > SERIT_BOSTA_KAPAN or havuz_isci_sayisi() >= SERIT_HAVUZ_SINIRI:
            self._tarayici_kapat()                  # uzun süre boşta ya da havuz doldu: fazladan oturum tutulmaz
            return
        try:
            self._luca_kontrol()                    # salt okunur dönem sorgusu: oturumu da canlı tutar
            self._ekran_disi_denetle()
        except Exception:
            pass

    def _cezala(self, neden):
        self.ceza, self.ceza_neden = time.monotonic() + SERIT_CEZA, neden

    def _oturum_sagla(self):
        """Tarayıcı + Luca girişi + hesap doğrulaması; olmazsa istisna (şerit kullanılmaz)."""
        if not self._acik_mi():
            self._tarayici_kapat()
            self._tarayici_baslat(False, ekran_disi=True)
        self._luca_oto_oturum()
        try:
            ana_no = json.loads(LUCA_KIMLIK.read_text(encoding="utf-8")).get("ana")
        except (OSError, ValueError, AttributeError):
            ana_no = None
        if not ana_no or luca._musteri_id(luca.luca_sayfasi(self.ctx)) != ana_no:
            raise GirisYapilamadi("paralel oturumun Luca hesabı ana oturumla aynı doğrulanamadı")

    def _kosu(self, is_):
        if is_.sahip is not None or self._iptal_mi():
            return
        try:
            self._oturum_sagla()
        except Iptal:
            return
        except Exception as e:
            m = str(e).splitlines()[0][:200] if str(e) else ""
            if not isinstance(e, GirisYapilamadi):
                m = f"{type(e).__name__}: " + luca._ayikla(m, tuple(x for x in luca_kasasi.oku() if x))
            self._cezala(m)                         # önce neden, sonra çıkış: ana işçi işi alırken nedeni görür
            is_.hata = m
            self._tarayici_kapat()
            return
        if self._iptal_mi() or not is_.al("serit"):
            return                                  # ana işçi işi üstlendi; oturum sonraki koşu için açık kalır
        onizleme.DEPO.mesgul_yaz(self.onizleme_adi, True)
        try:
            is_.islev(self)
        except Exception:                           # sorgu hataları calistir'da sonuca yazılır; buraya düşen program hatasıdır
            self._olay("ayrinti", traceback.format_exc())
        finally:
            onizleme.DEPO.mesgul_yaz(self.onizleme_adi, False)
            if is_.kalan:
                self._cezala("paralel Luca oturumu az önce düştü")
            is_.bitti.set()
        if is_.kalan:
            self._tarayici_kapat()

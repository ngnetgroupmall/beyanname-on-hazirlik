"""Program ikonu, görev çubuğu kimliği ve masaüstü kısayolu (kullanıcı isteği 12.12.2026).

- ikon_yolu(): ikon_veri.py'deki ikonu %LOCALAPPDATA%\\KdvOnHazirlik\\ikon-<sha8>.ico olarak yazar (içerik değişince yeni ad: Explorer
  ikon önbelleği eski görüntüyü tutmasın).
- kimlik_ayarla(): görev çubuğunda Python ikonu yerine programın ikonu ve sabitlenen kısayolla aynı düğme (AppUserModelID).
  İlk pencereden ÖNCE çağrılmalı.
- arka_planda_kur(): masaüstü kısayolunu AYRI bir süreçte (pythonw kisayol.py --kur) kurar; ctypes COM hatası programı düşürmesin.
  O süreç başarısız olursa PowerShell (WScript.Shell) yedeği denenir (AppUserModelID'siz).
Karar (kisayol.json): ilk açılışta kurulur; kullanıcı silerse yeniden konmaz (Ayarlar > "Masaüstü kısayolu oluştur" zorla kurar);
kayıtlı program yolu artık yoksa (klasör taşındı) ve kısayol duruyorsa bu kopyaya çevrilir; ikon değişince kısayol yenilenir.
Yalnız stdlib + ctypes (taşınabilir pakette Pillow/pywin32 yok)."""
import base64
import ctypes
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import sistem

from ctypes import wintypes      # Python 3.12+ Linux'ta da içe aktarılabilir (yalnız tanımlar; çağrılar Windows'ta)

KLASOR = Path(__file__).resolve().parent
VERI = sistem.veri_klasoru()
DURUM = VERI / "kisayol.json"
GUNLUK = VERI / "kisayol_gunluk.txt"
KIMLIK = "NGNetGroup.BeyannameOnHazirlik"
KISAYOL_ADI = "Beyanname Ön Hazırlık.lnk"
ACIKLAMA = "Beyanname Ön Hazırlık — NG Net Group"
CREATE_NO_WINDOW = 0x08000000


def _yaz(m):
    try:
        VERI.mkdir(parents=True, exist_ok=True)
        with open(GUNLUK, "a", encoding="utf-8") as g:
            g.write(f"{time.strftime('%d.%m.%Y %H:%M:%S')} {m}\n")
    except OSError:
        pass


def _ikon_bayt():
    import ikon_veri
    return base64.b64decode(ikon_veri.IKON_B64)


def ikon_yolu():
    """İkon dosyasının yolu (gerekirse yazılır) ya da None."""
    try:
        b = _ikon_bayt()
        yol = VERI / f"ikon-{hashlib.sha256(b).hexdigest()[:8]}.ico"
        if not yol.is_file() or yol.read_bytes() != b:
            VERI.mkdir(parents=True, exist_ok=True)
            gecici = yol.with_suffix(".tmp")
            gecici.write_bytes(b)
            os.replace(gecici, yol)
        return yol
    except Exception as e:                          # ikon yoksa program yine açılır
        _yaz(f"ikon yazılamadı: {type(e).__name__}: {e}")
        return None


def kimlik_ayarla():
    if not sistem.WINDOWS:
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(KIMLIK))
    except Exception:
        pass


def pythonw_yolu():
    p = Path(sys.executable)
    w = p.with_name("pythonw.exe")
    return w if w.is_file() else p


def baslatici():
    return KLASOR / "baslat.pyw"


# ------------------------------------------------------------------ masaüstü yolu (OneDrive yönlendirmesi dahil)
class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, metin):
        super().__init__()
        ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(metin), ctypes.byref(self))


def masaustu():
    try:
        f = ctypes.windll.shell32.SHGetKnownFolderPath
        f.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
        f.restype = ctypes.HRESULT
        yol = ctypes.c_wchar_p()
        f(ctypes.byref(GUID("{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}")), 0, None, ctypes.byref(yol))
        try:
            return Path(yol.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(yol)
    except Exception:
        return Path.home() / "Desktop"


# ------------------------------------------------------------------ .lnk: IShellLinkW + IPropertyStore (AppUserModelID) + IPersistFile
class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class _PROPVARIANT(ctypes.Structure):               # x64'te 24 bayt: vt + 3 ayrılmış WORD + 16 baytlık birlik
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("p", ctypes.c_void_p), ("p2", ctypes.c_void_p)]


def _cagir(nesne, sira, *argtip):
    vtbl = ctypes.cast(nesne, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtip)(vtbl[sira])


def _qi(nesne, iid):
    out = ctypes.c_void_p()
    _cagir(nesne, 0, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(nesne, ctypes.byref(GUID(iid)), ctypes.byref(out))
    return out


def _birak(nesne):
    if nesne:
        ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(ctypes.cast(nesne, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0][2])(nesne)


def lnk_yaz_ctypes(lnk, hedef, argumanlar, calisma, ikon):
    ole = ctypes.oledll.ole32
    ole.CoInitialize(None)
    sl = ctypes.c_void_p()
    ps = pf = None
    try:
        ole.CoCreateInstance(ctypes.byref(GUID("{00021401-0000-0000-C000-000000000046}")), None, 1,
                             ctypes.byref(GUID("{000214F9-0000-0000-C000-000000000046}")), ctypes.byref(sl))
        w = ctypes.c_wchar_p
        _cagir(sl, 20, w)(sl, str(hedef))                       # SetPath
        _cagir(sl, 11, w)(sl, argumanlar)                       # SetArguments
        _cagir(sl, 9, w)(sl, str(calisma))                      # SetWorkingDirectory
        _cagir(sl, 7, w)(sl, ACIKLAMA)                          # SetDescription
        if ikon:
            _cagir(sl, 17, w, ctypes.c_int)(sl, str(ikon), 0)   # SetIconLocation
        ps = _qi(sl, "{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")  # IPropertyStore
        anahtar = _PROPERTYKEY(GUID("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"), 5)     # PKEY_AppUserModel_ID
        metin = ctypes.create_unicode_buffer(KIMLIK)
        deger = _PROPVARIANT(31, 0, 0, 0, ctypes.cast(metin, ctypes.c_void_p), None)  # VT_LPWSTR
        _cagir(ps, 6, ctypes.POINTER(_PROPERTYKEY), ctypes.POINTER(_PROPVARIANT))(ps, ctypes.byref(anahtar), ctypes.byref(deger))
        _cagir(ps, 7)(ps)                                       # Commit
        pf = _qi(sl, "{0000010B-0000-0000-C000-000000000046}")  # IPersistFile
        _cagir(pf, 6, w, wintypes.BOOL)(pf, str(lnk), True)     # Save
    finally:
        for n in (pf, ps, sl):
            _birak(n)
        un = ctypes.windll.ole32.CoUninitialize       # dönüşsüz işlev: oledll HRESULT sanıp sahte hata vermesin
        un.argtypes, un.restype = [], None
        un()


def lnk_yaz_powershell(lnk, hedef, argumanlar, calisma, ikon):
    """Yedek (AppUserModelID yazamaz). Yollar komut satırına değil ortam değişkenlerine konur (tırnak sorunu olmasın); .lnk önce
    ASCII adlı geçici dosyaya yazılıp Python'la taşınır."""
    for x in (hedef, argumanlar, calisma, ikon or "", Path(lnk).parent):
        try:
            str(x).encode("mbcs", "strict")         # WScript.Shell yolları sistem (ANSI) kod sayfasına çevirir: İ/ş → I/s, kısayol bozulur
        except UnicodeEncodeError:
            raise OSError(f"PowerShell yedeği kullanılamaz: yol sistem kod sayfasında yazılamıyor ({str(x)[:80]})")
    gecici = Path(lnk).with_name(f"boh_kisayol_{os.getpid()}.lnk")   # aynı klasör = aynı birim (os.replace)                # WScript.Shell ANSI dışı karakterli .lnk adını kaydedemiyor (12.12.2026)
    ortam = dict(os.environ, BOH_LNK=str(gecici), BOH_HEDEF=str(hedef), BOH_ARG=argumanlar, BOH_CALISMA=str(calisma),
                 BOH_IKON=f"{ikon},0" if ikon else "", BOH_ACIKLAMA=ACIKLAMA)
    komut = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:BOH_LNK);$s.TargetPath=$env:BOH_HEDEF;"
             "$s.Arguments=$env:BOH_ARG;$s.WorkingDirectory=$env:BOH_CALISMA;$s.Description=$env:BOH_ACIKLAMA;"
             "if($env:BOH_IKON){$s.IconLocation=$env:BOH_IKON};$s.Save()")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", komut], env=ortam, capture_output=True,
                       creationflags=CREATE_NO_WINDOW, timeout=60)
    if r.returncode != 0 or not gecici.is_file():
        gecici.unlink(missing_ok=True)
        raise OSError(f"PowerShell kısayol yazamadı ({r.returncode}): {r.stderr.decode('utf-8', 'replace')[:200]}")
    os.replace(gecici, lnk)


# ------------------------------------------------------------------ karar
def _durum_oku():
    try:
        return json.loads(DURUM.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _durum_yaz(d):
    VERI.mkdir(parents=True, exist_ok=True)
    gecici = DURUM.with_suffix(".tmp")
    gecici.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(gecici, DURUM)


def karar(durum, baslat, lnk_var, ikon_adi, zorla=False):
    """Saf karar işlevi (testlenir). Döner: (kur mu, neden)."""
    if zorla:
        return True, "kullanıcı istedi"
    if not durum:
        return True, "ilk kurulum"
    eski = str(durum.get("baslat") or "")
    if eski != str(baslat):
        if eski and Path(eski).is_file():
            return False, "kısayol başka bir (hâlâ duran) kopyayı gösteriyor"
        return (True, "program klasörü taşınmış") if lnk_var else (False, "kısayol kullanıcı tarafından silinmiş")
    if not lnk_var:
        return False, "kısayol kullanıcı tarafından silinmiş"
    if durum.get("ikon") != ikon_adi:
        return True, "ikon değişti"
    if durum.get("hedef") and not Path(durum["hedef"]).is_file():
        return True, "Python yolu değişmiş"
    return False, "güncel"


def _kilit_al():
    """Aynı anda tek kurulum (açılış + Ayarlar çakışmasın). 2 dk'dan eski kilit bayat sayılır."""
    VERI.mkdir(parents=True, exist_ok=True)
    kilit = VERI / "kisayol.lock"
    for _ in range(2):
        try:
            os.close(os.open(kilit, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return kilit
        except FileExistsError:
            try:
                if time.time() - kilit.stat().st_mtime > 120:
                    kilit.unlink()
                    continue
            except OSError:
                pass
            return None
    return None


def kur(zorla=False, yontem="ctypes"):
    for _ in range(30):                             # öbür kurulum bitene kadar en çok ~30 sn bekle
        kilit = _kilit_al()
        if kilit:
            break
        time.sleep(1)
    else:
        raise OSError("başka bir kısayol kurulumu sürüyor")
    try:
        return _kur(zorla, yontem)
    finally:
        kilit.unlink(missing_ok=True)


def _kur(zorla, yontem):
    ikon = ikon_yolu()
    lnk = masaustu() / KISAYOL_ADI
    durum = _durum_oku()
    kur_mu, neden = karar(durum, baslatici(), lnk.is_file(), ikon.name if ikon else "", zorla)
    if not kur_mu:
        return 0
    hedef, arg = pythonw_yolu(), f'-X utf8 "{baslatici()}"'
    (lnk_yaz_ctypes if yontem == "ctypes" else lnk_yaz_powershell)(lnk, hedef, arg, KLASOR, ikon)
    if not lnk.is_file():
        raise OSError("kısayol dosyası oluşmadı")
    _durum_yaz({"lnk": str(lnk), "baslat": str(baslatici()), "hedef": str(hedef), "ikon": ikon.name if ikon else "",
                "yontem": yontem, "tarih": time.strftime("%d.%m.%Y %H:%M:%S")})
    _yaz(f"masaüstü kısayolu kuruldu ({neden}, {yontem}): {lnk}")
    return 0


def arka_planda_kur(zorla=False, bitince=None):
    """Kısayolu ayrı süreçte kurar (beklemez). bitince(başarılı_mı) verilirse iş parçacığından çağrılır.
    Linux'ta (sunucu) masaüstü kısayolu yok: hiçbir şey yapılmaz."""
    if not sistem.WINDOWS:
        if bitince:
            bitince(False)
        return
    def is_():
        ok = False
        for yontem in ("ctypes", "powershell"):
            try:
                r = subprocess.run([str(pythonw_yolu()), "-X", "utf8", str(Path(__file__).resolve()), "--kur", yontem]
                                   + (["--zorla"] if zorla else []), cwd=str(KLASOR), creationflags=CREATE_NO_WINDOW, timeout=120)
                if r.returncode == 0:
                    ok = True
                    break
                _yaz(f"kısayol ({yontem}) başarısız: çıkış kodu {r.returncode}")
            except Exception as e:
                _yaz(f"kısayol ({yontem}) başlatılamadı: {type(e).__name__}: {e}")
        if bitince:
            bitince(ok)
    threading.Thread(target=is_, daemon=True).start()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--kur":
        try:
            sys.exit(kur(zorla="--zorla" in sys.argv, yontem=sys.argv[2]))
        except Exception as e:
            _yaz(f"kısayol ({sys.argv[2]}) hatası: {type(e).__name__}: {e}")
            sys.exit(1)

"""İşletim sistemine bağlı küçük yardımcılar (Windows ↔ Linux).

Program Windows'ta yazıldı; Linux sunucuda (VPS, Xvfb + openbox altında aynı Tk arayüzü) da çalışması için Windows'a özgü
çağrılar burada toplanır. Windows dalları bugünkü davranışın aynısıdır.

Linux'ta:
- veri klasörü: KDV_VERI_KLASORU, yoksa $XDG_DATA_HOME/KdvOnHazirlik (~/.local/share/KdvOnHazirlik), izin 0700;
- tek kopya kilidi fcntl.flock ile;
- program systemd servisiyle açılır (KDV_SERVIS, varsayılan "boh"); servis yoksa ayrık süreçle;
- şifre kasası kasa_linux.py (AES-256-GCM, anahtar systemd kimlik bilgisinden).
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

WINDOWS = os.name == "nt"
UYGULAMA = "KdvOnHazirlik"


def veri_klasoru():
    """Kullanıcı verisinin klasörü (ayarlar, kasa dosyaları, Chrome profili, komut kanalı, günlük)."""
    ozel = os.environ.get("KDV_VERI_KLASORU")
    if ozel:
        return Path(ozel)
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / UYGULAMA
    kok = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(kok) / UYGULAMA


def veri_klasoru_hazirla():
    """Veri klasörünü açar; Linux'ta yalnız sahibinin okuyabileceği izinle (0700)."""
    d = veri_klasoru()
    d.mkdir(parents=True, exist_ok=True)
    if not WINDOWS:
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    return d


def dosya_kilidi(f):
    """Açık dosyaya bekletmeyen özel kilit; alınamazsa OSError."""
    if WINDOWS:
        import msvcrt
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def surec_canli(pid):
    """pid'li süreç yaşıyor mu (yetki hatası = yaşıyor)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if WINDOWS:
        try:
            r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True,
                               text=True, errors="replace", timeout=15, creationflags=0x08000000)
        except (OSError, subprocess.SubprocessError):
            return False
        return f'"{pid}"' in (r.stdout or "")
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def surec_agacini_oldur(pid):
    """pid'li süreci alt süreçleriyle birlikte zorla kapatır (Chrome, Playwright sürücüsü)."""
    if WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30,
                       creationflags=0x08000000)
        return
    import signal
    pid = int(pid)
    try:
        grup_lideri = os.getpgid(pid) == pid and os.getpgid(pid) != os.getpgid(0)
    except OSError:
        grup_lideri = False
    try:
        if grup_lideri:                             # yalnız sürecin kendi grubu (systemd/ayrık başlatma); başkasının grubu değil
            os.killpg(pid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def ayrik_baslat(argv, cwd=None):
    """Bu süreçten bağımsız (onun kapanmasından etkilenmeyen) bir süreç başlatır."""
    if WINDOWS:
        return subprocess.Popen(argv, cwd=cwd, creationflags=0x08000000 | 0x00000200, close_fds=True)
    return subprocess.Popen(argv, cwd=cwd, start_new_session=True, close_fds=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def servis_adi():
    return os.environ.get("KDV_SERVIS", "boh")


def _systemctl(*arg):
    """systemctl --user çağrısı (servisler kurulum/linux altındaki kullanıcı servisleri). (dönüş kodu, çıktı)."""
    if not shutil.which("systemctl"):
        return 127, "systemctl yok"
    try:
        r = subprocess.run(["systemctl", "--user", *arg], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return r.returncode, (r.stdout if r.returncode == 0 else (r.stderr or r.stdout or "").strip())


def servis_var():
    """Linux'ta programın systemd servisi tanımlı mı."""
    if WINDOWS:
        return False
    kod, _ = _systemctl("cat", servis_adi())
    return kod == 0


def program_baslat(klasor):
    """Programı açar. Windows: 'Beyanname On Hazirlik.bat'. Linux: systemd servisi, yoksa baslat.pyw ayrık süreçle
    (DISPLAY tanımlı olmalı: Xvfb)."""
    klasor = Path(klasor)
    if WINDOWS:
        bat = klasor / "Beyanname On Hazirlik.bat"
        return subprocess.Popen(["cmd", "/c", str(bat)], cwd=str(klasor), creationflags=0x08000000 | 0x00000200,
                                close_fds=True)
    if servis_var():
        kod, metin = _systemctl("start", servis_adi())
        if kod != 0:
            raise RuntimeError(f"systemctl start {servis_adi()} başarısız: {metin}")
        return None
    if not os.environ.get("DISPLAY"):
        raise RuntimeError("Linux'ta program ekran ister: DISPLAY tanımlı değil (Xvfb servisi açık mı?) "
                           "ve 'boh' systemd servisi yok.")
    return ayrik_baslat([sys.executable, "-X", "utf8", str(klasor / "baslat.pyw")], cwd=str(klasor))


def servis_altinda_mi():
    """Bu süreç programın systemd servisi içinde mi çalışıyor (servis INVOCATION_ID verir)."""
    return (not WINDOWS) and bool(os.environ.get("INVOCATION_ID")) and servis_var()


def servisi_yeniden_baslat():
    """Linux: servisi beklemeden yeniden başlatır (çağıran süreç de kapanacağı için --no-block)."""
    return _systemctl("--no-block", "restart", servis_adi())


def dosya_ac(yol):
    """Dosyayı/klasörü sistemin varsayılan programıyla açar. Linux sunucuda (ekranı yok) yalnız False döner."""
    if WINDOWS:
        os.startfile(str(yol))
        return True
    if os.environ.get("DISPLAY") and shutil.which("xdg-open"):
        try:
            ayrik_baslat(["xdg-open", str(yol)])
            return True
        except OSError:
            return False
    return False


def chrome_yolu():
    """Kurulu Google Chrome'un yolu ya da None."""
    if WINDOWS:
        for ortam in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
            kok = os.environ.get(ortam)
            if kok:
                yol = Path(kok) / "Google" / "Chrome" / "Application" / "chrome.exe"
                if yol.is_file():
                    return yol
        return None
    for ad in ("google-chrome", "google-chrome-stable"):
        y = shutil.which(ad)
        if y:
            return Path(y)
    y = Path("/opt/google/chrome/chrome")
    return y if y.is_file() else None


def chrome_ek():
    """Playwright'ın Chrome açılışına ek seçenekler. Linux sunucuda Chrome kum havuzu (sandbox) açık; Playwright varsayılanı
    kapalıdır. Açılmazsa ayarlar.json'da "chrome_sandbox": false ile kapatılabilir. Windows'ta değişiklik yok."""
    if WINDOWS:
        return {}
    try:
        import ayar
        acik = ayar.ayarlari_oku().get("chrome_sandbox", True) is not False
    except Exception:
        acik = True
    return {"chromium_sandbox": acik}


def yazi_tipi():
    """Arayüz yazı tipi."""
    return "Segoe UI" if WINDOWS else "DejaVu Sans"


def guvenli_tasi(kaynak, hedef):
    """kaynak → hedef; hedef VARSA üzerine yazmaz (FileExistsError). Windows'taki os.rename davranışının Linux'ta da
    aynısı (Linux'ta os.rename mevcut hedefi sessizce ezer)."""
    kaynak, hedef = str(kaynak), str(hedef)
    if WINDOWS:
        os.rename(kaynak, hedef)
        return
    try:
        os.link(kaynak, hedef)          # hedef varsa FileExistsError; atomik
    except FileExistsError:
        raise
    except OSError:
        if os.path.lexists(hedef):
            raise FileExistsError(hedef)
        os.rename(kaynak, hedef)
        return
    os.unlink(kaynak)


def yalniz_windows(is_adi):
    """Linux'ta Windows masaüstü programı gerektiren işlerin ortak hata metni."""
    return (f"{is_adi} yalnız Windows bilgisayarda çalışır (Windows masaüstü programı gerekir); "
            "bu işi bilgisayardaki programla yapın.")

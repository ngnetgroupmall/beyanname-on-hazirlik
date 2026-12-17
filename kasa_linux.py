"""Linux'ta şifre kasası arka ucu (Windows'taki DPAPI'nin karşılığı).

Kullanıcı kararı (18.12.2026): sunucuda giriş bilgileri şifreli dosyada durur, program gözetimsiz açılır.
Yöntem: AES-256-GCM. 32 baytlık ana anahtar diske düz yazılmaz: root `systemd-creds encrypt` ile sunucuya bağlı
şifreler (/etc/credstore.encrypted/boh-kasa); açılışta sistem servisi boh-anahtar.service (kurulum/linux) onu çözüp
bellekteki /run/boh/kasa.key dosyasına (tmpfs, 0600, yalnız programın kullanıcısı) koyar. Sırayla bakılan yerler:
KDV_KASA_ANAHTARI (dosya yolu), $CREDENTIALS_DIRECTORY/boh-kasa, /run/boh/kasa.key. İçerik 32 bayt ham ya da 64 hane hex.

Blob biçimi: b"BOH1" + nonce(12) + şifreli metin(+etiket). AAD = çağıranın ek verisi (giris_kasasi._EK).
Anahtar yoksa KasaKilitli yükselir: kasa okunamaz, otomatik giriş denenmez (oku() işlevleri bunu "kayıt yok" sayar).
"""
import os
from pathlib import Path

BASLIK = b"BOH1"
KIMLIK_ADI = "boh-kasa"
CALISMA_ANAHTARI = Path("/run/boh/kasa.key")


class KasaKilitli(OSError):
    """Ana anahtar bulunamadı ya da geçersiz."""


def _anahtar_dosyasi():
    ozel = os.environ.get("KDV_KASA_ANAHTARI")
    if ozel:
        return Path(ozel)
    kd = os.environ.get("CREDENTIALS_DIRECTORY")
    if kd and (Path(kd) / KIMLIK_ADI).is_file():
        return Path(kd) / KIMLIK_ADI
    return CALISMA_ANAHTARI if CALISMA_ANAHTARI.is_file() else None


def anahtar():
    """32 baytlık ana anahtar; yoksa KasaKilitli."""
    yol = _anahtar_dosyasi()
    if yol is None:
        raise KasaKilitli("Kasa anahtarı yok (/run/boh/kasa.key): sunucuda boh-anahtar servisi çalışmamış")
    try:
        ham = yol.read_bytes()
    except OSError as e:
        raise KasaKilitli(f"Kasa anahtarı okunamadı: {e}") from None
    if len(ham) != 32:
        metin = ham.strip()
        try:
            ham = bytes.fromhex(metin.decode("ascii"))
        except (UnicodeDecodeError, ValueError):
            ham = b""
    if len(ham) != 32:
        raise KasaKilitli("Kasa anahtarı 32 bayt değil")
    return ham


def acik_mi():
    try:
        anahtar()
        return True
    except KasaKilitli:
        return False


def sifrele(bayt, ek):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    return BASLIK + nonce + AESGCM(anahtar()).encrypt(nonce, bytes(bayt), bytes(ek))


def coz(blob, ek):
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    blob = bytes(blob)
    if not blob.startswith(BASLIK) or len(blob) < len(BASLIK) + 12 + 16:
        raise ValueError("Kasa kaydı bu biçimde değil (başka bilgisayarda/Windows'ta şifrelenmiş olabilir)")
    nonce = blob[len(BASLIK):len(BASLIK) + 12]
    try:
        return AESGCM(anahtar()).decrypt(nonce, blob[len(BASLIK) + 12:], bytes(ek))
    except InvalidTag:
        raise ValueError("Kasa kaydı çözülemedi (anahtar farklı ya da kayıt bozuk)") from None

"""Mihsap giriş bilgisini (kullanıcı adı / e-posta, şifre) bu bilgisayarda saklar.

E-Mükellef ve Luca'dakiyle aynı yöntem (giris_kasasi.py): şifre düz metin olarak diske YAZILMAZ; Windows DPAPI ile, oturum açmış
Windows kullanıcısına bağlı şifrelenir. Dosya: %LOCALAPPDATA%\\KdvOnHazirlik\\mihsap_giris.json
"""
import base64
import json
import os
from pathlib import Path

import giris_kasasi
import sistem

DOSYA = sistem.veri_klasoru() / "mihsap_giris.json"


def oku():
    """(kullanici, sifre) ya da kayıt yoksa/açılamazsa (kullanici veya '', None)."""
    try:
        veri = json.loads(DOSYA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", None
    if not isinstance(veri, dict):
        return "", None
    kullanici = str(veri.get("kullanici") or "")
    try:
        sifre = giris_kasasi._dpapi(base64.b64decode(veri["sifre_dpapi"]), False).decode("utf-8")
    except Exception:
        return kullanici, None
    return kullanici, sifre or None


def kaydet(kullanici, sifre):
    DOSYA.parent.mkdir(parents=True, exist_ok=True)
    veri = {"kullanici": kullanici,
            "sifre_dpapi": base64.b64encode(giris_kasasi._dpapi(sifre.encode("utf-8"), True)).decode("ascii")}
    gecici = DOSYA.with_name(DOSYA.name + ".tmp")
    gecici.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    os.replace(gecici, DOSYA)


def sil():
    try:
        DOSYA.unlink()
    except OSError:
        pass

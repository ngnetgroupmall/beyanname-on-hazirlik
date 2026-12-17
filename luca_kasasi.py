"""Luca giriş bilgisini (üye/müşteri no, kullanıcı adı, parola) bu bilgisayarda saklar.

E-Mükellef'tekiyle aynı yöntem (giris_kasasi.py): parola düz metin olarak diske YAZILMAZ; Windows DPAPI ile, oturum açmış
Windows kullanıcısına bağlı şifrelenir. Dosya: %LOCALAPPDATA%\\KdvOnHazirlik\\luca_giris.json

İki Luca hesabı (15.12.2026, kullanıcı isteği): "ana" (programın baştan beri kullandığı hesap) ve "ikinci" (855'li üye no, ayrı
firma listesi). Dosya biçimi geriye uyumludur: üst düzey alanlar ana hesaptır; ikinci hesap "hesaplar": {"ikinci": {...}} altındadır.
"""
import base64
import json
import os
import threading
from pathlib import Path

import giris_kasasi
import sistem

DOSYA = sistem.veri_klasoru() / "luca_giris.json"
HESAPLAR = (("ana", "Ana hesap"), ("ikinci", "İkinci hesap"))
HESAP_ADI = dict(HESAPLAR)
_KILIT = threading.Lock()


def _hesap(hesap):
    if hesap not in HESAP_ADI:
        raise ValueError(f"bilinmeyen Luca hesabı: {hesap!r}")
    return hesap


def _dosya_oku():
    try:
        veri = json.loads(DOSYA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return veri if isinstance(veri, dict) else {}


def _dosya_yaz(veri):
    DOSYA.parent.mkdir(parents=True, exist_ok=True)
    gecici = DOSYA.with_name(DOSYA.name + ".tmp")
    gecici.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    os.replace(gecici, DOSYA)               # kendi ayar dosyamız


def _kayit(veri, hesap):
    if hesap == "ana":
        return veri
    h = veri.get("hesaplar")
    k = h.get(hesap) if isinstance(h, dict) else None
    return k if isinstance(k, dict) else {}


def oku(hesap="ana"):
    """(musteri_no, kullanici, parola) ya da kayıt yoksa/açılamazsa (musteri_no veya '', kullanici veya '', None)."""
    veri = _kayit(_dosya_oku(), _hesap(hesap))
    musteri_no, kullanici = str(veri.get("musteri_no") or ""), str(veri.get("kullanici") or "")
    try:
        parola = giris_kasasi._dpapi(base64.b64decode(veri["parola_dpapi"]), False).decode("utf-8")
    except Exception:
        return musteri_no, kullanici, None
    return musteri_no, kullanici, parola or None


def tanimli(hesap="ana"):
    """Bu hesap için kayıtlı (açılabilen) parola var mı."""
    return bool(oku(hesap)[2])


def kaydet(musteri_no, kullanici, parola, hesap="ana"):
    """Oku-birleştir-yaz: bir hesabı kaydetmek öbür hesabın kaydına dokunmaz."""
    _hesap(hesap)
    kayit = {"musteri_no": musteri_no, "kullanici": kullanici,
             "parola_dpapi": base64.b64encode(giris_kasasi._dpapi(parola.encode("utf-8"), True)).decode("ascii")}
    with _KILIT:
        veri = _dosya_oku()
        if hesap == "ana":
            for k in ("musteri_no", "kullanici", "parola_dpapi"):
                veri.pop(k, None)
            veri.update(kayit)
        else:
            h = veri.get("hesaplar") if isinstance(veri.get("hesaplar"), dict) else {}
            h[hesap] = kayit
            veri["hesaplar"] = h
        _dosya_yaz(veri)


def sil(hesap="ana"):
    """Yalnız bu hesabın kaydını siler; dosyada başka kayıt kalmazsa dosya da silinir."""
    _hesap(hesap)
    with _KILIT:
        veri = _dosya_oku()
        if hesap == "ana":
            for k in ("musteri_no", "kullanici", "parola_dpapi"):
                veri.pop(k, None)
        else:
            h = veri.get("hesaplar") if isinstance(veri.get("hesaplar"), dict) else {}
            h.pop(hesap, None)
            if h:
                veri["hesaplar"] = h
            else:
                veri.pop("hesaplar", None)
        try:
            if veri:
                _dosya_yaz(veri)
            else:
                DOSYA.unlink()
        except OSError:
            pass

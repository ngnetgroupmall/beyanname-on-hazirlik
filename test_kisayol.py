"""kisayol.karar ve ikon verisi testleri (12.12.2026)."""
import base64
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ikon_veri
import kisayol as k


def test_ikon_gecerli():
    b = base64.b64decode(ikon_veri.IKON_B64)
    assert b[:4] == b"\x00\x00\x01\x00" and int.from_bytes(b[4:6], "little") == 7


def test_karar():
    with tempfile.TemporaryDirectory() as t:
        var = Path(t) / "baslat.pyw"
        var.write_text("")
        yok = Path(t) / "yok" / "baslat.pyw"
        assert k.karar(None, var, False, "i.ico") == (True, "ilk kurulum")
        assert k.karar({"baslat": str(var), "ikon": "i.ico"}, var, True, "i.ico")[0] is False
        assert k.karar({"baslat": str(var), "ikon": "i.ico"}, var, False, "i.ico")[0] is False          # kullanıcı sildi
        assert k.karar({"baslat": str(var), "ikon": "i.ico"}, var, False, "i.ico", zorla=True)[0] is True
        assert k.karar({"baslat": str(var), "ikon": "eski.ico"}, var, True, "i.ico")[0] is True        # ikon değişti
        assert k.karar({"baslat": str(yok), "ikon": "i.ico"}, var, True, "i.ico")[0] is True           # taşındı
        assert k.karar({"baslat": str(yok), "ikon": "i.ico"}, var, False, "i.ico")[0] is False         # taşındı ama silinmiş
        assert k.karar({"baslat": str(var), "ikon": "i.ico"}, yok, True, "i.ico")[0] is False          # öbür kopya hâlâ duruyor
        assert k.karar({"baslat": str(var), "ikon": "i.ico", "hedef": str(yok)}, var, True, "i.ico")[0] is True  # python kayboldu
        assert k.karar({"baslat": str(var), "ikon": "i.ico", "hedef": str(var)}, var, True, "i.ico")[0] is False


if __name__ == "__main__":
    for ad, f in list(globals().items()):
        if ad.startswith("test_"):
            f(); print("ok", ad)

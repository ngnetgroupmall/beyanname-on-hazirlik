"""surum_yaz.program_dosyalari — sürüm/paket listesi yalnız git'te izlenen dosyalardan oluşur (13.12.2026).
Geçici git depolarında sınanır; gerçek surum.json YAZILMAZ (manifest_yaz çağrılmaz)."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import surum_yaz

GERCEK = Path(__file__).resolve().parent
git_gerekli = pytest.mark.skipif(shutil.which("git") is None, reason="git kurulu değil")


def _git(klasor, *a):
    subprocess.run(["git", "-C", str(klasor), *a], check=True, capture_output=True)


@pytest.fixture
def depo(tmp_path, monkeypatch):
    """Geçici program deposu: onhazirlik.py, guncelle.py, baslat.pyw, surum_yaz.py, test_x.py izleniyor."""
    kok = tmp_path / "program"
    kok.mkdir()
    for ad in ("onhazirlik.py", "guncelle.py", "baslat.pyw", "surum_yaz.py", "paketle.py", "test_x.py"):
        (kok / ad).write_text("X = 1\n", encoding="utf-8")
    (kok / "alt").mkdir()
    (kok / "alt" / "ic.py").write_text("X = 1\n", encoding="utf-8")
    _git(kok, "init", "-q")
    _git(kok, "add", "-A")
    monkeypatch.setattr(surum_yaz, "KLASOR", kok)
    monkeypatch.setattr(surum_yaz, "MANIFEST", kok / "surum.json")
    return kok


@git_gerekli
def test_izlenen_dosyalar_listelenir(depo):
    assert [p.name for p in surum_yaz.program_dosyalari()] == ["baslat.pyw", "guncelle.py", "onhazirlik.py"]
    assert not (depo / "surum.json").exists()               # listeleme sürüm dosyasını yazmaz


@git_gerekli
@pytest.mark.parametrize("adlar", [["beyan_durum_tarama.py"], ["yeni.pyw"], ["a_yeni.py", "z_yeni.py"]])
def test_izlenmeyen_dosya_hata_verir_ve_adlandirilir(depo, adlar):
    for ad in adlar:
        (depo / ad).write_text("", encoding="utf-8")
    with pytest.raises(SystemExit) as h:
        surum_yaz.program_dosyalari()
    assert all(ad in str(h.value) for ad in adlar) and "izlenmeyen" in str(h.value)
    assert "onhazirlik.py" not in str(h.value)
    with pytest.raises(SystemExit):                         # sürüm dosyası da yazılmaz
        surum_yaz.manifest_yaz()
    assert not (depo / "surum.json").exists()
    for ad in adlar:                                        # depoya alınınca sorun kalkar
        _git(depo, "add", ad)
    assert set(adlar) <= {p.name for p in surum_yaz.program_dosyalari()}


@git_gerekli
def test_gitignore_ile_yok_sayilan_py_de_engeller(depo):
    (depo / ".gitignore").write_text("gizli.py\n", encoding="utf-8")
    (depo / "gizli.py").write_text("", encoding="utf-8")
    with pytest.raises(SystemExit, match="gizli.py"):
        surum_yaz.program_dosyalari()


@git_gerekli
def test_dagitima_girmeyen_izlenmeyen_dosyalar_engellemez(depo):
    (depo / "test_yeni.py").write_text("", encoding="utf-8")     # test_ öneki ve HARIC zaten listeye girmez
    (depo / "alt" / "baska.py").write_text("", encoding="utf-8")  # alt klasör listeye girmez
    (depo / "not.txt").write_text("", encoding="utf-8")
    assert [p.name for p in surum_yaz.program_dosyalari()] == ["baslat.pyw", "guncelle.py", "onhazirlik.py"]


@git_gerekli
def test_depo_koku_degilse_acik_hata(tmp_path, monkeypatch):
    kok = tmp_path / "depo"
    (kok / "program").mkdir(parents=True)
    (kok / "program" / "onhazirlik.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(surum_yaz, "KLASOR", kok / "program")
    with pytest.raises(SystemExit, match="git deposunun kökü değil"):       # hiç depo yok
        surum_yaz.program_dosyalari()
    _git(kok, "init", "-q")                                                   # üst klasör depo (program kendi deposu değil)
    _git(kok, "add", "-A")
    with pytest.raises(SystemExit, match="git deposunun kökü değil"):
        surum_yaz.program_dosyalari()


def test_git_yoksa_acik_hata(tmp_path, monkeypatch):
    def yok(*a, **kw):
        raise FileNotFoundError("git")
    monkeypatch.setattr(surum_yaz, "KLASOR", tmp_path)
    monkeypatch.setattr(surum_yaz.subprocess, "run", yok)
    with pytest.raises(SystemExit, match="git bulunamadı"):
        surum_yaz.program_dosyalari()


@git_gerekli
@pytest.mark.skipif(sys.platform != "win32", reason="paketle.py Windows paketi üretir (python.exe ister)")
def test_paketle_ayni_listeyi_kullanir_ve_durur(depo, tmp_path, monkeypatch):
    import paketle
    assert paketle.surum_yaz is surum_yaz
    (depo / "izlenmeyen.py").write_text("", encoding="utf-8")
    cikti = tmp_path / "dagitim"
    with pytest.raises(SystemExit, match="izlenmeyen.py"):
        paketle.paketle(cikti)
    assert not cikti.exists() and not (depo / "surum.json").exists()


@git_gerekli
def test_yayimlanan_surum_listesi_depoda_izleniyor():
    """Gerçek depo (salt okunur): surum.json'daki her dosya git'te izleniyor olmalı; yoksa kullanıcılar 404 alır."""
    if not (GERCEK / ".git").exists():
        pytest.skip("program klasörü git deposu değil (dağıtım kopyası)")
    izlenen = surum_yaz.git_izlenen()
    liste = set(json.loads((GERCEK / "surum.json").read_text(encoding="utf-8"))["dosyalar"])
    assert liste <= izlenen, sorted(liste - izlenen)
    assert not (liste & surum_yaz.HARIC) and not any(a.startswith("test_") for a in liste)

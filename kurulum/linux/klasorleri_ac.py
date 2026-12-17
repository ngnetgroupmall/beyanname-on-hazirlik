"""Sunucuda kayıt kökü altında firmalar.json'daki firma klasörlerini açar (yalnız boş klasör; dosya kopyalamaz).
Program firma klasörü yoksa kendiliğinden açmaz (yanlış yere kayıt olmasın); sunucunun ilk kurulumunda bir kez çalıştırılır.
Kullanım: python klasorleri_ac.py [--dene]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import ayar  # noqa: E402


def main():
    dene = "--dene" in sys.argv
    kok = ayar.kayit_koku()[0] or ayar.VARSAYILAN_KOK
    import json
    firmalar = json.loads(Path(ayar.firmalar_json()).read_text(encoding="utf-8"))
    acilan = 0
    for f in (firmalar or {}).get("firmalar", []):
        k = str(f.get("klasor") or "").strip()
        if not k or "/" in k or "\\" in k or k.startswith("."):
            continue
        yol = Path(kok) / k
        if not yol.is_dir():
            print(("açılacak: " if dene else "açıldı: ") + str(yol))
            if not dene:
                yol.mkdir(parents=True)
            acilan += 1
    print(f"Kök: {kok} — {acilan} klasör " + ("açılacak" if dene else "açıldı"))


if __name__ == "__main__":
    main()

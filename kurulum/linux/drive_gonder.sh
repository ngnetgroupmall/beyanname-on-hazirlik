#!/bin/bash
# Sunucuda indirilenleri Google Drive'a kopyalar (kullanici karari 18.12.2026). Yon tek: sunucu -> Drive.
# 'copy' kullanilir ('sync' degil: Drive'da hicbir sey silinmez). --update: Drive'daki daha yeni dosya ezilmez.
# Uzerine yazilan dosyanin eskisi _Firmalar_Eski/<zaman> altina tasinir.
# Chrome profili, sifre kasasi ve komut klasoru KAPSAM DISI (yalniz programin kayit koku gider).
set -euo pipefail
PROG="$(cd "$(dirname "$0")/../.." && pwd)"
PY="${BOH_PY:-$HOME/boh-venv/bin/python}"
UZAK="${BOH_DRIVE:-gdrive:}"
read -r KAYNAK VERI < <(cd "$PROG" && "$PY" -c "import ayar, sistem; print(ayar.kayit_koku()[0] or ayar.VARSAYILAN_KOK, sistem.veri_klasoru())")
[ -d "$KAYNAK" ] || { echo "kayit koku yok: $KAYNAK"; exit 1; }
mkdir -p "$VERI"
exec 9>"$VERI/drive_gonder.lock"
flock -n 9 || { echo "baska kopya calisiyor"; exit 0; }
ZAMAN="$(date +%Y-%m-%d_%H%M%S)"
rclone copy "$KAYNAK" "${UZAK}Firmalar" --update \
    --backup-dir "${UZAK}_Firmalar_Eski/$ZAMAN" \
    --exclude '.~*.tmp' --exclude '*.tmp' --exclude '*.partial' --exclude '~$*' \
    --min-age 1m --transfers 4 --log-file "$VERI/drive_gonder.log" --log-level NOTICE --stats-one-line

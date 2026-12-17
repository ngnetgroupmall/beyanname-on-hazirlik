#!/bin/bash
# Beyanname On Hazirlik - sunucu kurulumu, KULLANICI kismi (sudo gerekmez). Once root_kurulum.sh calismis olmali.
# Program klasoru: ~/kdv-skills/program (bu depo). scripts/ klasoru ust dizinde (kdv-skills) olmali.
set -euo pipefail
PROG="$(cd "$(dirname "$0")/../.." && pwd)"
BIRIM="$HOME/.config/systemd/user"
PYV="${PYV:-3.14}"

# --- Python (uv ile, sudo'suz; tkinter dahil) + sanal ortam
if ! command -v uv >/dev/null && [ ! -x "$HOME/.local/bin/uv" ]; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
"$UV" python install "$PYV"
[ -x "$HOME/boh-venv/bin/python" ] || "$UV" venv --python "$PYV" "$HOME/boh-venv"
"$UV" pip install --python "$HOME/boh-venv/bin/python" -r "$PROG/kurulum/linux/gereksinimler.txt"
"$HOME/boh-venv/bin/python" -c "import tkinter, playwright, openpyxl, cryptography; print('Python paketleri tamam')"

# --- veri klasoru ve kayit koku
VERI="${XDG_DATA_HOME:-$HOME/.local/share}/KdvOnHazirlik"
install -d -m 0700 "$VERI" "$HOME/Firmalar" "$HOME/.config/boh"
if [ ! -f "$VERI/ayarlar.json" ]; then
    printf '{"firmalar_klasoru": "%s"}\n' "$HOME/Firmalar" > "$VERI/ayarlar.json"
fi

# --- uzaktan ekran parolasi (noVNC sorar; en cok 8 karakter kullanilir)
if [ ! -f "$HOME/.config/boh/vnc.pass" ]; then
    echo "Uzaktan ekran (noVNC) icin parola belirleyin:"
    x11vnc -storepasswd "$HOME/.config/boh/vnc.pass"
    chmod 600 "$HOME/.config/boh/vnc.pass"
fi

# --- kullanici servisleri
mkdir -p "$BIRIM"
for f in boh-xvfb.service boh-wm.service boh.service boh-x11vnc.service boh-vnc.service boh-drive.service boh-drive.timer; do
    cp "$PROG/kurulum/linux/systemd/$f" "$BIRIM/$f"
done
chmod +x "$PROG/kurulum/linux/drive_gonder.sh"
systemctl --user daemon-reload
systemctl --user enable --now boh-xvfb.service boh-wm.service boh-x11vnc.service boh-vnc.service
systemctl --user enable boh.service
echo
echo "Kurulum bitti. Sonraki adimlar (kurulum/linux/README.md):"
echo "  1) firmalar.json'u $VERI/ altina koyun; klasorler: $HOME/boh-venv/bin/python $PROG/kurulum/linux/klasorleri_ac.py"
echo "  2) Programi acin: $HOME/boh-venv/bin/python -X utf8 $PROG/komut.py ac"
echo "  3) Tailscale adresinden noVNC'ye girip girisleri yapin (E-Mukellef, Luca, Mihsap)."
echo "  4) Drive: rclone config (ad: gdrive), sonra: systemctl --user enable --now boh-drive.timer"

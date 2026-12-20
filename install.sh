#!/bin/sh
# Install Charcoal to start automatically at login (Cinnamon autostart).
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.config/autostart"
cat > "$HOME/.config/autostart/charcoal-pet.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Charcoal Pet
Comment=Pixel dog that lives on your desktop
Exec=/usr/bin/env python3 "$DIR/pet.py"
Terminal=false
X-GNOME-Autostart-enabled=true
Categories=Utility;
EOF
echo "Installed: $HOME/.config/autostart/charcoal-pet.desktop"
echo "Charcoal will start at your next login. Run $DIR/run.sh to start it now."

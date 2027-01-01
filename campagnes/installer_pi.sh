#!/usr/bin/env bash
# Installe l'appli Campagnes sur le Pi. A lancer depuis le Pi, sans sudo :
#   cd ~/auto_YT && bash campagnes/installer_pi.sh
# Peut etre relance sans risque, par exemple apres une mise a jour.
# « --montrer » affiche le service sans rien installer.
set -euo pipefail

racine="$(cd "$(dirname "$0")/.." && pwd)"
cd "$racine"
python="$racine/.venv/bin/python"
nom=clipper-campagnes
port=8770

arret() { echo "ARRET : $*" >&2; exit 1; }

# OOM* : si la memoire manque, c'est le montage d'une campagne qui saute,
# jamais la publication du soir ; l'appli, elle, reste ouverte.
service() {
    cat <<FIN
[Unit]
Description=Clipper — appli Campagnes
After=network-online.target
Wants=network-online.target

[Service]
User=$(id -un)
WorkingDirectory=$racine
ExecStart=$python campagnes/appli.py
Environment=PYTHONUNBUFFERED=1 CLIPPER_X264_PRESET=veryfast
Restart=always
RestartSec=30
Nice=10
OOMScoreAdjust=800
OOMPolicy=continue

[Install]
WantedBy=multi-user.target
FIN
}

if [ "${1:-}" = "--montrer" ]; then service; exit 0; fi

[ "$(id -u)" -ne 0 ] || arret "lance-le sans sudo, il le demandera lui-meme."
[ -x "$python" ] || arret "pas de .venv dans $racine (voir docs/ORANGE_PI.md)."
command -v ffmpeg >/dev/null || arret "ffmpeg manque : sudo apt install -y ffmpeg"
command -v curl >/dev/null || arret "curl manque : sudo apt install -y curl"
grep -qE '^[[:space:]]*GEMINI_API_KEY=.+' "$racine/.env" 2>/dev/null \
    || arret "GEMINI_API_KEY absente de $racine/.env"

libre=$(df -Pm "$racine" | awk 'NR==2 {print $4}')
[ "$libre" -ge 3000 ] || echo "Attention : ${libre} Mo libres, un match en prend jusqu'a 1000."

echo "== Bibliotheques"
# une par une et avec des reprises : le Wi-Fi du Pi decroche, et ce qui est fait reste fait
for b in numpy pillow flask requests google-genai yt-dlp \
         google-api-python-client google-auth-oauthlib google-auth-httplib2; do
    # YouTube change sans cesse : yt-dlp doit rester a jour, le reste non
    neuf=; [ "$b" = yt-dlp ] && neuf=-U
    for essai in 1 2 3 4 5 6 7 8; do
        "$python" -m pip install -q $neuf --disable-pip-version-check --timeout 120 --retries 10 "$b" 2>/tmp/pip-$$.log && break
        [ "$essai" -lt 8 ] || { tail -3 /tmp/pip-$$.log; arret "$b ne se telecharge pas : reseau trop instable, relance la commande."; }
        echo "   $b : coupure, nouvel essai ($essai)"
        sleep 5
    done
done
rm -f /tmp/pip-$$.log

echo "== Verification"
"$python" campagnes/test_campagnes.py
"$python" campagnes/test_appli.py
"$python" campagnes/test_quotidien.py
"$python" campagnes/test_decouverte.py
"$python" campagnes/test_controle.py
"$python" youtube/test_relais.py

if [ ! -f contentrewards.json ]; then
    echo "== Connexion a Content Rewards"
    "$python" campagnes/contentrewards.py --connexion \
        || echo "Pas connecte : rien ne sera publie. A refaire : $python campagnes/contentrewards.py --connexion"
fi

echo "== Service"
service | sudo tee "/etc/systemd/system/$nom.service" >/dev/null
# Un entretien a telecharger puis a faire decouper depasse vite 2 h quand le Wi-Fi decroche.
if systemctl cat clipper-appro.service >/dev/null 2>&1; then
    sudo mkdir -p /etc/systemd/system/clipper-appro.service.d
    printf '[Service]\nTimeoutStartSec=5h\n' | sudo tee /etc/systemd/system/clipper-appro.service.d/duree.conf >/dev/null
fi
sudo systemctl daemon-reload
sudo systemctl enable "$nom"
sudo systemctl restart "$nom"

for _ in $(seq 30); do
    if curl -fs "http://127.0.0.1:$port/api/bonjour" 2>/dev/null | grep -q clipper-campagnes; then
        echo
        echo "C'est bon : l'appli repond sur http://$(ip -4 route get 192.0.2.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p'):$port"
        echo "Sur le telephone : onglet Clips, « Chercher le Pi »."
        exit 0
    fi
    sleep 2
done
sudo journalctl -u "$nom" -n 20 --no-pager
arret "l'appli n'a pas repondu (journal ci-dessus)."

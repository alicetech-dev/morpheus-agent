#!/bin/bash
# Levanta el bot de Discord de Morpheus en su propia sesion de tmux
# (separada de la consola interactiva, ver remote_start.sh).
set -e
cd "$(dirname "$0")"

if tmux has-session -t morpheus-discord 2>/dev/null; then
    echo "El bot de Discord ya esta corriendo. Logs: tmux attach -t morpheus-discord"
else
    tmux new-session -d -s morpheus-discord "./venv/bin/python morpheus_discord_bot.py"
    echo "Bot de Discord iniciado en tmux. Logs: tmux attach -t morpheus-discord"
    echo "(Ctrl+B, luego D para salir sin cerrar el bot)"
fi

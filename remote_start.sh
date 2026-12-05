#!/bin/bash
# Levanta Morpheus dentro de una sesion de tmux para poder usarlo como
# consola interactiva (aioconsole) y volver a conectarse despues.
# Uso remoto: ~/morpheus/remote_start.sh
set -e
cd "$(dirname "$0")"

if tmux has-session -t morpheus 2>/dev/null; then
    echo "Morpheus ya esta corriendo. Conectate con: tmux attach -t morpheus"
else
    tmux new-session -d -s morpheus "./venv/bin/python morpheus_core.py"
    echo "Morpheus iniciado en tmux. Conectate con: tmux attach -t morpheus"
    echo "(Ctrl+B, luego D para salir sin cerrar Morpheus)"
fi

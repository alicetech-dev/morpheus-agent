#!/bin/bash
# Detiene la sesion de tmux del bot de Discord de Morpheus.
if tmux has-session -t morpheus-discord 2>/dev/null; then
    tmux kill-session -t morpheus-discord
    echo "Bot de Discord detenido."
else
    echo "El bot de Discord no esta corriendo."
fi

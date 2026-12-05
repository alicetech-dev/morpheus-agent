#!/bin/bash
# Detiene la sesion de tmux de Morpheus.
if tmux has-session -t morpheus 2>/dev/null; then
    tmux kill-session -t morpheus
    echo "Morpheus detenido."
else
    echo "Morpheus no esta corriendo."
fi

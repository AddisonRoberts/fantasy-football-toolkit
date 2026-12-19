#!/bin/bash
# Double-click to shut the draft board down.
cd "$(dirname "$0")" || exit 1
clear
echo "Stopping the draft board..."
docker compose down 2>&1 | sed 's/^/   /'
echo
echo "Stopped. Double-click 'Start Draft Board.command' to run it again."
read -n 1 -s -r -p "Press any key to close."

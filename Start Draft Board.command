#!/bin/bash
# Double-click this in Finder. It starts the draft board and opens it in your browser.
#
# Written for someone who does not use a terminal: every failure below prints what to do
# next in plain language rather than an error code. The one thing it cannot install for
# you is Docker Desktop.
cd "$(dirname "$0")" || exit 1
clear
echo "Draft Board"
echo "==========="
echo

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker Desktop isn't installed yet."
  echo
  echo "  1. Download it (free):  https://www.docker.com/products/docker-desktop/"
  echo "  2. Install and open it. Wait for the whale icon in your menu bar to stop"
  echo "     animating -- that means it's ready."
  echo "  3. Come back and double-click this file again."
  echo
  read -n 1 -s -r -p "Press any key to close."
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "Docker Desktop is installed but not running."
  echo
  echo "  Open Docker Desktop (Applications folder), wait for the whale icon in your"
  echo "  menu bar to stop animating, then double-click this file again."
  echo
  read -n 1 -s -r -p "Press any key to close."
  exit 1
fi

echo "Starting... the first run takes a few minutes because it downloads and builds."
echo "After that it's about 30 seconds."
echo
if ! docker compose up -d --build 2>&1 | sed 's/^/   /'; then
  echo
  echo "Something went wrong starting it. Send whatever is printed above to whoever"
  echo "shared this with you."
  read -n 1 -s -r -p "Press any key to close."
  exit 1
fi

echo
printf "Getting the player data ready"
for i in $(seq 1 120); do
  if curl -fsS http://localhost:8080/api/health >/dev/null 2>&1; then
    READY=1; break
  fi
  printf "."
  sleep 2
done
echo

if [[ "${READY:-}" != "1" ]]; then
  echo
  echo "It started but isn't responding yet. Try opening this in your browser:"
  echo "   http://localhost:8080"
  read -n 1 -s -r -p "Press any key to close."
  exit 1
fi

echo
echo "Ready. Opening http://localhost:8080 in your browser."
echo
echo "  * Click 'Setup' at the top right to add your league."
echo "  * Leave this window open while you use it."
echo "  * To stop it later, double-click 'Stop Draft Board.command'."
echo
open http://localhost:8080
read -n 1 -s -r -p "Press any key to close this window."

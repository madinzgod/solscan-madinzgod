#!/data/data/com.termux/files/usr/bin/bash
set -e
pkg install -y nodejs
npm install -g opencode-ai
mkdir -p ~/.config/opencode
cp "$(dirname "$0")/opencode.json" ~/.config/opencode/opencode.json
if ! grep -q SUBQ_API_KEY ~/.bashrc 2>/dev/null; then
  printf 'SUBQ_API_KEY: '
  read -r KEY
  echo "export SUBQ_API_KEY=\"$KEY\"" >> ~/.bashrc
fi
echo "Beres. Buka Termux baru, lalu: opencode"

#!/data/data/com.termux/files/usr/bin/sh
# iqbot Termux setup - run inside the cloned repo:  sh termux-setup.sh
set -e

pkg update -y
pkg install -y python git

python --version
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env - edit it locally:  nano .env"
  echo "NEVER commit .env or share your password."
fi

echo "Next:  python bot.py doctor"
echo "Then:  python bot.py probe --seconds 60"

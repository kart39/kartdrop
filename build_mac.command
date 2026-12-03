#!/bin/bash
# ============================================================
#  Đóng gói kart drop thành kart drop.app — chạy 1 lần trên Mac.
#  Lần đầu: mở Terminal, gõ  chmod +x build_mac.command  rồi nháy đúp.
# ============================================================
cd "$(dirname "$0")" || exit 1

PY=python3
command -v "$PY" >/dev/null 2>&1 || PY=python
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "Khong tim thay Python 3. Cai tai https://www.python.org/downloads/ roi chay lai."
  read -r -p "Nhan Enter de dong."
  exit 1
fi

[ -x ".build-venv/bin/python" ] || { echo "Dang tao moi truong build..."; "$PY" -m venv .build-venv; }
BPY=.build-venv/bin/python
echo "Dang cai cong cu build..."
"$BPY" -m pip install --disable-pip-version-check -q "telethon>=1.36,<2" cryptg pywebview pyinstaller pillow || exit 1
"$BPY" build.py || exit 1

echo
echo "Xong! Keo dist/kart drop.app vao thu muc Applications (Ung dung)."
open dist

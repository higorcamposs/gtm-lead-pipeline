#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
umask 077
python3 - <<'PY'
from getpass import getpass
from pathlib import Path
import os
import re

path = Path(".env")
if path.is_symlink():
    raise SystemExit("Arquivo .env inesperado.")
token = getpass("Cole o Inference Token da Hetzner e pressione Enter (entrada oculta): ").strip()
if not re.fullmatch(r"[A-Za-z0-9_:./+=-]{12,}", token):
    raise SystemExit("Formato inválido. Nenhuma alteração.")
lines = path.read_text().splitlines() if path.exists() else []
lines = [line for line in lines if not line.startswith("HETZNER_INFERENCE_TOKEN=")]
lines.append("HETZNER_INFERENCE_TOKEN=" + token)
with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as f:
    os.fchmod(f.fileno(), 0o600)
    f.write("\n".join(lines)+"\n")
print("Token salvo no .env local. Nenhuma chamada foi feita.")
PY

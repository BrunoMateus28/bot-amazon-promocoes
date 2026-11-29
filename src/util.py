import json
import os
import re
import time
from contextlib import contextmanager

EMOJI_RX = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")


def carregar_json(caminho, default):
    if os.path.exists(caminho):
        try:
            with open(caminho, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return default
    return default


def salvar_json(caminho, dados):
    """Escrita atômica: um crash no meio não corrompe o arquivo."""
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, indent=2, ensure_ascii=False)
    os.replace(tmp, caminho)


def formatar_real(valor):
    return f"{valor:,.2f}".replace(",", "v").replace(".", ",").replace("v", ".")


def remover_emojis(texto):
    """Remove só emojis. Mantém aspas curvas, travessão e reticências."""
    if not texto:
        return ""
    return EMOJI_RX.sub("", texto).strip()


@contextmanager
def trava(nome, ttl_seg=3 * 3600):
    """Evita duas execuções simultâneas do mesmo job. Trava velha (> ttl) é ignorada."""
    caminho = f"{nome}.lock"
    if os.path.exists(caminho) and time.time() - os.path.getmtime(caminho) < ttl_seg:
        yield False
        return
    with open(caminho, "w") as f:
        f.write(str(os.getpid()))
    try:
        yield True
    finally:
        try:
            os.remove(caminho)
        except OSError:
            pass

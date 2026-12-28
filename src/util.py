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
    """Lock atômico entre processos; recupera arquivo órfão sem roubar lock vivo."""
    caminho = os.path.abspath(f"{nome}.lock")
    pid_atual = os.getpid()

    def pid_vivo(pid):
        if not pid or pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except OSError:
            return False

    fd = None
    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        remover = False
        try:
            idade = max(0.0, time.time() - os.path.getmtime(caminho))
            with open(caminho, "r", encoding="utf-8") as arquivo:
                bruto = arquivo.read().strip()
            try:
                dados = json.loads(bruto)
                pid_dono = int(dados.get("pid", 0))
            except Exception:
                pid_dono = int(bruto) if bruto.isdigit() else 0
            # Nunca remove lock cujo PID ainda existe, mesmo se ultrapassou o TTL.
            remover = not pid_vivo(pid_dono) and (idade >= min(60, ttl_seg) or not pid_dono)
        except OSError:
            remover = False
        if remover:
            try:
                os.remove(caminho)
                try:
                    fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                except FileExistsError:
                    fd = None
            except OSError:
                fd = None
        if fd is None:
            yield False
            return

    try:
        payload = json.dumps({"pid": pid_atual, "inicio": time.time()}).encode("utf-8")
        os.write(fd, payload)
        os.close(fd)
        fd = None
        yield True
    finally:
        if fd is not None:
            os.close(fd)
        try:
            with open(caminho, "r", encoding="utf-8") as arquivo:
                dono = json.load(arquivo).get("pid")
            if int(dono) == pid_atual:
                os.remove(caminho)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass


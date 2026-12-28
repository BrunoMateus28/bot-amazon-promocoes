"""Fila de postagens (fila.json) e histórico de textos (historico_posts.json)."""
import os
import random
import re
import time
from contextlib import contextmanager
from datetime import datetime

from src.util import carregar_json, salvar_json

FILA = "fila.json"
HIST = "historico_posts.json"


@contextmanager
def _bloqueio(timeout=20):
    caminho = FILA + ".lock"
    inicio = time.time()
    while True:
        try:
            fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(caminho) > 60:
                    os.remove(caminho)
                    continue
            except OSError:
                pass
            if time.time() - inicio > timeout:
                raise TimeoutError("fila.json travada")
            time.sleep(0.2)
    try:
        yield
    finally:
        try:
            os.remove(caminho)
        except OSError:
            pass


def _hoje():
    return datetime.now().strftime("%Y-%m-%d")


def registrar_texto(plataforma, texto):
    hist = carregar_json(HIST, [])
    hist.append({"plataforma": plataforma, "texto": texto, "ts": time.time()})
    salvar_json(HIST, hist[-400:])


def recentes(plataforma, n=40):
    hist = carregar_json(HIST, [])
    return [h["texto"] for h in hist if h["plataforma"] == plataforma][-n:]


def enfileirar(plataforma, textos, video=None, tipo="oferta", prioridade=0.0,
               expira_h=None, agendar_em=None):
    if str(plataforma).strip().lower() == "tiktok":
        tipo_norm = str(tipo or "").strip().lower()
        texto_junto = " ".join(str(t or "") for t in (textos or []))
        if tipo_norm != "editorial" or re.search(r"r\$|radar_oferta|promo[cç][aã]o|desconto|afiliado|amzn\.to", texto_junto, re.I):
            print(f"[fila] Bloqueado no TikTok (apenas editorial): tipo={tipo!r}")
            return None
    if isinstance(textos, str):
        textos = [textos]
    agora = time.time()
    if agendar_em is None:
        agendar_em = agora + random.uniform(60, 900)
    item = {
        "id": f"{plataforma}-{int(agora * 1000)}-{random.randint(100, 999)}",
        "plataforma": plataforma,
        "tipo": tipo,
        "textos": textos,
        "video": os.path.abspath(video) if video else None,
        "prioridade": float(prioridade),
        "agendar_ts": agendar_em,
        "expira_ts": agora + expira_h * 3600 if expira_h else None,
        "status": "pendente",
        "tentativas": 0,
        "criado": datetime.now().isoformat(timespec="seconds"),
    }
    with _bloqueio():
        fila = carregar_json(FILA, [])
        fila.append(item)
        salvar_json(FILA, fila)
    registrar_texto(plataforma, textos[0])
    return item


def atualizar(item_id, **campos):
    with _bloqueio():
        fila = carregar_json(FILA, [])
        for i in fila:
            if i["id"] == item_id:
                i.update(campos)
        salvar_json(FILA, fila)


def contar_hoje(plataforma, tipo):
    fila = carregar_json(FILA, [])
    return sum(1 for i in fila
               if i["plataforma"] == plataforma and i["tipo"] == tipo
               and i["criado"][:10] == _hoje())


def proximo(plataforma, limite_dia, gap_seg, caps_tipo):
    """Próximo item vencido respeitando teto diário, intervalo mínimo e teto por tipo."""
    with _bloqueio():
        fila = carregar_json(FILA, [])
        agora = time.time()
        for i in fila:
            if i["status"] == "pendente" and i.get("expira_ts") and i["expira_ts"] < agora:
                i["status"] = "expirado"
        fila = [i for i in fila
                if i["status"] == "pendente" or agora - i.get("postado_ts", i["agendar_ts"]) < 7 * 86400]
        salvar_json(FILA, fila)

        postados = [i for i in fila if i["plataforma"] == plataforma
                    and i["status"] in ("ok", "incerto")
                    and i.get("postado_em", "")[:10] == _hoje()]
        if len(postados) >= limite_dia:
            return None
        if postados and agora - max(p.get("postado_ts", 0) for p in postados) < gap_seg:
            return None
        por_tipo = {}
        for p in postados:
            por_tipo[p["tipo"]] = por_tipo.get(p["tipo"], 0) + 1
        candidatos = [i for i in fila
                      if i["plataforma"] == plataforma and i["status"] == "pendente"
                      and i["agendar_ts"] <= agora
                      and por_tipo.get(i["tipo"], 0) < caps_tipo.get(i["tipo"], 0)]
        candidatos.sort(key=lambda i: (-i["prioridade"], i["agendar_ts"]))
        return candidatos[0] if candidatos else None
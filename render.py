"""Gera conteúdo editorial BookTok sem depender de ofertas ou quedas de preço."""
import asyncio
import os
import random
import re
import sys
import traceback
from pathlib import Path
from datetime import datetime

BASE_DIR = Path(__file__).resolve().parent
os.chdir(BASE_DIR)

from dotenv import load_dotenv
load_dotenv(BASE_DIR / ".env")

from src.util import carregar_json, salvar_json, trava
from src.coleta import buscar_ofertas_csv
from src.conteudo import gerar_roteiro_editorial, FORMATOS_EDITORIAIS
from src.midia import baixar_capa
from src.video import montar_video
from src.fila import enfileirar
from src.telegram import enviar_video_telegram

ESTADO_FILE = "editorial_tiktok.json"
VIDEOS_POR_DIA = int(os.getenv("VIDEOS_POR_DIA", "3"))
VIDEOS_POR_EXECUCAO = int(os.getenv("VIDEOS_POR_EXECUCAO", "1"))
ENVIAR_VIDEO_TELEGRAM = os.getenv("ENVIAR_VIDEO_TELEGRAM", "0") == "1"
RETENCAO_HISTORICO = 45


class _Tee:
    def __init__(self, *destinos):
        self.destinos = destinos
    def write(self, texto):
        for destino in self.destinos:
            destino.write(texto)
            destino.flush()
    def flush(self):
        for destino in self.destinos:
            destino.flush()


def _iniciar_log():
    pasta = BASE_DIR / "logs"
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = open(pasta / f"render_{datetime.now():%Y-%m-%d}.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = _Tee(sys.__stdout__, arquivo)
    sys.stderr = _Tee(sys.__stderr__, arquivo)
    print(f"\n===== Bardo Render iniciado em {datetime.now().isoformat(timespec='seconds')} | PID {os.getpid()} =====", flush=True)


def _historico_recente(estado):
    return estado.get("historico", [])[-RETENCAO_HISTORICO:]


def _selecionar_candidatos(ofertas, estado, limite):
    historico = _historico_recente(estado)
    ultima_vez = {item.get("id"): item.get("data", "") for item in historico}
    ids_ja_gerados_hoje = {
        item.get("id") for item in historico if item.get("data") == datetime.now().strftime("%Y-%m-%d")
    }
    candidatos = [
        o for o in ofertas
        if o.get("id") and o.get("titulo") and o.get("imagem_url")
        and o.get("id") not in ids_ja_gerados_hoje
    ]
    candidatos.sort(key=lambda o: (ultima_vez.get(o["id"], ""), random.random()))
    return candidatos[:limite]


async def _render():
    hoje = datetime.now().strftime("%Y-%m-%d")
    estado = carregar_json(ESTADO_FILE, {"data": hoje, "gerados_hoje": 0, "historico": []})
    if estado.get("data") != hoje:
        estado["data"], estado["gerados_hoje"] = hoje, 0

    restante = max(0, VIDEOS_POR_DIA - int(estado.get("gerados_hoje", 0)))
    if restante <= 0:
        print("Meta diária de conteúdo editorial já cumprida.")
        return

    ofertas = buscar_ofertas_csv()
    if not ofertas:
        print("Catálogo vazio; nenhum vídeo editorial foi gerado.")
        return

    limite_execucao = max(1, min(restante, VIDEOS_POR_EXECUCAO))
    candidatos = _selecionar_candidatos(ofertas, estado, max(limite_execucao * 5, limite_execucao))
    if not candidatos:
        print("Nenhum livro com título e capa disponível no catálogo.")
        return

    os.makedirs("saida", exist_ok=True)
    historico = _historico_recente(estado)
    formatos_recentes = [x.get("formato") for x in historico[-4:]]
    roteiros_recentes = [x.get("resumo", "") for x in historico[-8:] if x.get("resumo")]
    gerados = 0

    for of in candidatos:
        if gerados >= limite_execucao:
            break
        item_id, titulo = of["id"], of["titulo"]
        categoria, tags = of.get("categoria", ""), of.get("tags", "")
        sinopse, edicao = of.get("sinopse", ""), of.get("edicao", "")
        formatos = [f for f in FORMATOS_EDITORIAIS if f not in formatos_recentes] or list(FORMATOS_EDITORIAIS)
        formato = random.choice(formatos)

        print(f"Gerando BookTok editorial: {titulo[:55]} [{formato}]")
        roteiro = await asyncio.to_thread(
            gerar_roteiro_editorial, titulo, categoria, tags, sinopse, edicao,
            of.get("opiniao_dono", ""), formato, roteiros_recentes,
        )
        if not roteiro:
            print("  Roteiro não passou na validação. Pulando.")
            continue

        capa = f"assets/capa_editorial_{item_id}.jpg"
        if not await asyncio.to_thread(baixar_capa, of.get("imagem_url"), capa):
            print("  Não consegui baixar a capa. Pulando.")
            continue

        # Sem preço, desconto, média, gráfico ou URL comercial no vídeo.
        fatos_visuais = {
            "titulo": titulo, "categoria": categoria, "tags": tags, "edicao": edicao,
            "preco_atual": 0, "desconto_pct": 0,
        }
        data_slug = datetime.now().strftime("%Y%m%d")
        saida = f"saida/tiktok_editorial_{item_id}_{data_slug}.mp4"
        try:
            ok_video = await montar_video(
                roteiro, capa, None, saida, fatos=fatos_visuais,
                formato="atmosferico_narrado",
            )
        except Exception as exc:
            print(f"  Falha ao montar vídeo: {exc}")
            ok_video = False
        if not ok_video:
            print("  Vídeo não foi renderizado.")
            continue

        legenda = re.sub(r"\(?link de afiliado\)?|#ad\b|https?://\S+", "", roteiro.legenda_tiktok, flags=re.I)
        legenda = re.sub(r"\s{2,}", " ", legenda).strip()
        if not enfileirar("tiktok", [legenda], video=saida, tipo="editorial", prioridade=0.5, expira_h=30):
            print("  Não foi possível adicionar o vídeo à fila.")
            continue

        resumo = (roteiro.gancho + " " + " ".join(roteiro.falas))[:220]
        estado.setdefault("historico", []).append({
            "id": item_id, "titulo": titulo, "data": hoje,
            "formato": formato, "resumo": resumo,
        })
        estado["historico"] = estado["historico"][-RETENCAO_HISTORICO:]
        estado["gerados_hoje"] = int(estado.get("gerados_hoje", 0)) + 1
        formatos_recentes.append(formato)
        roteiros_recentes.append(resumo)
        gerados += 1

        salvar_json(ESTADO_FILE, estado)
        if ENVIAR_VIDEO_TELEGRAM:
            try:
                enviado = await enviar_video_telegram(
                    f"{legenda}\n\nComentário para fixar:\n{roteiro.comentario_fixado}", saida
                )
                if not enviado:
                    print("  Aviso: vídeo entrou na fila, mas o Telegram não confirmou o envio.")
            except Exception as exc:
                print(f"  Aviso Telegram (não invalida o vídeo enfileirado): {exc}")
        print(f"  Vídeo editorial na fila: {saida}")

    print(f"Conteúdo gerado nesta execução: {gerados}/{limite_execucao}")


async def main():
    with trava("bardo_render_editorial", 3 * 3600) as livre:
        if not livre:
            print("Outra geração editorial está em andamento.")
            return
        await _render()


if __name__ == "__main__":
    _iniciar_log()
    try:
        asyncio.run(main())
    except Exception:
        traceback.print_exc()
        raise

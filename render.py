"""Gera os vídeos editoriais do TikTok (sem preço/afiliado) e coloca na fila de postagem."""
import asyncio
import os
import re
from datetime import datetime

from dotenv import load_dotenv
load_dotenv()

from src.util import carregar_json, salvar_json, trava
from src.coleta import buscar_ofertas_csv
from src.conteudo import gerar_roteiro_editorial
from src.midia import baixar_capa
from src.video import montar_video
from src.fila import enfileirar
from src.telegram import enviar_video_telegram

APROVADOS_FILE = "aprovados_hoje.json"
VIDEOS_POR_DIA = int(os.getenv("VIDEOS_POR_DIA", "2"))
ENVIAR_VIDEO_TELEGRAM = os.getenv("ENVIAR_VIDEO_TELEGRAM", "0") == "1"


async def _render():
    hoje = datetime.now().strftime("%Y-%m-%d")
    aprov = carregar_json(APROVADOS_FILE, {})
    if aprov.get("data") != hoje or not aprov.get("itens"):
        print("Nenhum aprovado hoje ainda.")
        return
    itens = aprov["itens"]
    restante = VIDEOS_POR_DIA - sum(1 for i in itens if i.get("video_em"))
    if restante <= 0:
        print("Meta de vídeos do dia já cumprida.")
        return
    pendentes = sorted((i for i in itens if not i.get("video_em") and i.get("video_falhou", 0) < 2),
                       key=lambda i: i.get("desconto", 0), reverse=True)[:restante]
    if not pendentes:
        return

    ofertas = {o["id"]: o for o in buscar_ofertas_csv()}
    os.makedirs("saida", exist_ok=True)

    for it in pendentes:
        item_id = it["id"]
        of = ofertas.get(item_id, {})
        fatos_orig = it.get("fatos", {})
        print(f"?? Gerando vídeo editorial: {it['titulo'][:50]}")
        roteiro = await asyncio.to_thread(
            gerar_roteiro_editorial,
            fatos_orig.get("titulo", it["titulo"]),
            fatos_orig.get("categoria", of.get("categoria", "")),
            fatos_orig.get("tags", of.get("tags", "")),
            fatos_orig.get("sinopse", of.get("sinopse", "")),
            fatos_orig.get("edicao", of.get("edicao", "")),
            of.get("opiniao_dono", ""),
        )
        if not roteiro:
            it["video_falhou"] = it.get("video_falhou", 0) + 1
            print("   ?? Roteiro editorial não passou no lint. Tenta de novo na próxima rodada.")
            salvar_json(APROVADOS_FILE, aprov)
            continue

        capa = f"assets/capa_{item_id}.jpg"
        if not await asyncio.to_thread(baixar_capa, of.get("imagem_url"), capa):
            it["video_falhou"] = it.get("video_falhou", 0) + 1
            print("   ?? Sem capa. Pulando.")
            salvar_json(APROVADOS_FILE, aprov)
            continue

        # Passa apenas título e edição (sem preço/desconto) para o card editorial ficar bonito
        fatos_ed = {
            "titulo": fatos_orig.get("titulo", it["titulo"]),
            "edicao": fatos_orig.get("edicao", of.get("edicao", "")),
            "categoria": fatos_orig.get("categoria") or of.get("categoria", ""),
            "tags": fatos_orig.get("tags") or of.get("tags", ""),
            "preco_atual": 0,
            "desconto_pct": 0,
        }
        saida = f"saida/tiktok_{item_id}.mp4"
        try:
            ok = await montar_video(
                roteiro,
                capa,
                None,
                saida,
                fatos=fatos_ed,
                formato="atmosferico_narrado",
            )
        except Exception as e:
            print(f"   ? Falha no vídeo: {e}")
            ok = False
        if not ok:
            it["video_falhou"] = it.get("video_falhou", 0) + 1
            salvar_json(APROVADOS_FILE, aprov)
            continue

        legenda = re.sub(r"\(?link de afiliado\)?|#ad\b", "", roteiro.legenda_tiktok, flags=re.I)
        legenda = re.sub(r"\s{2,}", " ", legenda).strip()
        if not enfileirar("tiktok", [legenda], video=saida, tipo="editorial",
                          prioridade=0.5, expira_h=30):
            it["video_falhou"] = it.get("video_falhou", 0) + 1
            salvar_json(APROVADOS_FILE, aprov)
            continue
        it["video_em"] = datetime.now().isoformat(timespec="seconds")
        if ENVIAR_VIDEO_TELEGRAM:
            await enviar_video_telegram(
                f"{legenda}\n\nComentário para fixar:\n{roteiro.comentario_fixado}",
                saida)
        salvar_json(APROVADOS_FILE, aprov)
        print("   ? Vídeo editorial na fila do TikTok.")


async def main():
    with trava("bardo_dados", 3 * 3600) as livre:
        if not livre:
            print("Coleta em andamento. Tenta de novo no próximo agendamento.")
            return
        await _render()


if __name__ == "__main__":
    asyncio.run(main())

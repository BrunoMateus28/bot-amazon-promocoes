"""Gera os vídeos do TikTok só para os maiores descontos do dia e coloca na fila de postagem."""
import asyncio
import os
from datetime import datetime

from dotenv import load_dotenv
load_dotenv()

from src.util import carregar_json, salvar_json, trava
from src.coleta import buscar_ofertas_csv
from src.conteudo import gerar_roteiro
from src.midia import baixar_capa, gerar_grafico
from src.video import montar_video
from src.fila import enfileirar
from src.telegram import enviar_video_telegram

HISTORICO_FILE = "historico_precos.json"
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
                       key=lambda i: i["desconto"], reverse=True)[:restante]
    if not pendentes:
        return

    ofertas = {o["id"]: o for o in buscar_ofertas_csv()}
    historico = carregar_json(HISTORICO_FILE, {})
    os.makedirs("saida", exist_ok=True)

    for it in pendentes:
        item_id = it["id"]
        of = ofertas.get(item_id, {})
        print(f"🎬 Gerando vídeo: {it['titulo'][:50]}")
        roteiro = await asyncio.to_thread(gerar_roteiro, it["fatos"], of.get("opiniao_dono", ""))
        if not roteiro:
            it["video_falhou"] = it.get("video_falhou", 0) + 1
            print("   ⚠️ Roteiro não passou no lint. Tenta de novo na próxima rodada.")
            salvar_json(APROVADOS_FILE, aprov)
            continue

        capa = f"assets/capa_{item_id}.jpg"
        if not await asyncio.to_thread(baixar_capa, of.get("imagem_url"), capa):
            it["video_falhou"] = it.get("video_falhou", 0) + 1
            print("   ⚠️ Sem capa. Pulando.")
            salvar_json(APROVADOS_FILE, aprov)
            continue
        graf = f"saida/grafico_{item_id}.png"
        vals = historico.get(item_id, {}).get("valores_30_dias", [])
        tem_graf = gerar_grafico(vals, graf, media=it["fatos"]["media_30d"], grande=True)

        saida = f"saida/tiktok_{item_id}.mp4"
        try:
            ok = await montar_video(
                roteiro,
                capa,
                graf if tem_graf else None,
                saida,
                fatos=it["fatos"],
            )
        except Exception as e:
            print(f"   ❌ Falha no vídeo: {e}")
            ok = False
        if not ok:
            it["video_falhou"] = it.get("video_falhou", 0) + 1
            salvar_json(APROVADOS_FILE, aprov)
            continue

        enfileirar("tiktok", [roteiro.legenda_tiktok.strip()], video=saida, tipo="oferta",
                   prioridade=it["desconto"], expira_h=30)
        it["video_em"] = datetime.now().isoformat(timespec="seconds")
        if ENVIAR_VIDEO_TELEGRAM:
            await enviar_video_telegram(
                f"{roteiro.legenda_tiktok}\n\nComentário para fixar:\n{roteiro.comentario_fixado}\n\n{it['url']}",
                saida)
        salvar_json(APROVADOS_FILE, aprov)
        print("   ✅ Vídeo na fila do TikTok.")


async def main():
    with trava("bardo_dados", 3 * 3600) as livre:
        if not livre:
            print("Coleta em andamento. Tenta de novo no próximo agendamento.")
            return
        await _render()


if __name__ == "__main__":
    asyncio.run(main())

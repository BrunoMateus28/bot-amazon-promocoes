"""Coleta de preços + aprovação + Telegram + fila do X.
Roda em rodadas curtas (lotes) várias vezes ao dia. Vídeo é gerado à parte (render.py)."""
import asyncio
import html
import os
import random
from collections import Counter
from datetime import datetime, timedelta

from dotenv import load_dotenv
load_dotenv()

from src.util import carregar_json, salvar_json, formatar_real, remover_emojis, trava  # noqa: F401
from src.coleta import (buscar_ofertas_csv, coletar_lotes,  # noqa: F401
                        obter_asin_do_link, raspar_preco_amazon_direto)
from src.midia import baixar_capa, gerar_grafico, gerar_combo
from src.conteudo import gerar_texto_telegram, gerar_post_oferta
from src.fila import enfileirar, recentes, registrar_texto
from src.telegram import enviar_mensagem_telegram
from src.artigos import gerar_artigo_do_dia
from src.site import gerar_site

HISTORICO_FILE = "historico_precos.json"
APROVADOS_FILE = "aprovados_hoje.json"
ESTADO_FILE = "estado.json"
ASSETS_DIR = "assets"
MAX_X_POR_RODADA = int(os.getenv("MAX_X_POR_RODADA", "3"))

os.makedirs(ASSETS_DIR, exist_ok=True)


def limpar_historico_antigo(valores):
    limite = datetime.now() - timedelta(days=30)
    return [v for v in valores if datetime.strptime(v["data"], "%Y-%m-%d") >= limite]


def montar_mensagem_telegram(fatos, texto_ia, url, agora):
    e = html.escape
    linhas = [f"<b>{e(fatos['titulo'])}</b>"]
    if texto_ia:
        linhas += ["", e(texto_ia)]
    preco = formatar_real(fatos["preco_atual"])
    media = formatar_real(fatos["media_30d"])
    pct = abs(round(fatos["desconto_pct"]))
    variantes = [
        f"R$ {preco}. Média recente: R$ {media} ({pct}% abaixo).",
        f"Tá R$ {preco}; a média dos últimos dias era R$ {media}.",
        f"Agora R$ {preco} (média R$ {media}, queda de {pct}%).",
    ]
    linhas += ["", random.choice(variantes)]
    if fatos.get("novo_minimo"):
        linhas.append("É o menor preço que registrei por aqui.")
    linhas += [f"Preço visto em {agora.strftime('%d/%m às %H:%M')}.", "", e(url), "(link de afiliado)"]
    return "\n".join(linhas)


def gerar_site_estatico(ofertas, historico):
    """Gera index, guias, sobre, CSS/JS, artigos e sitemap (ver src/site.py)."""
    gerar_site(ofertas, historico)


async def _rodada():
    ofertas = buscar_ofertas_csv()
    if not ofertas:
        print("Nenhuma oferta para processar.")
        return

    historico = carregar_json(HISTORICO_FILE, {})
    estado = carregar_json(ESTADO_FILE, {})
    estado.setdefault("asins", {})
    estado.setdefault("checagens", {})
    estado.setdefault("adiar", {})
    hoje = datetime.now().strftime("%Y-%m-%d")
    aprov = carregar_json(APROVADOS_FILE, {})
    if aprov.get("data") != hoje:
        aprov = {"data": hoje, "itens": []}
    ids_aprovados = {i["id"] for i in aprov["itens"]}
    candidatos_x = []
    stats = Counter()

    # livros que tinham preço nos últimos 3 dias: se falharem, é suspeito (não é "importado sem estoque")
    corte = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d")
    recentes_ids = {iid for iid, d in historico.items()
                    if d.get("valores_30_dias") and d["valores_30_dias"][-1]["data"] >= corte}

    async for lote in coletar_lotes(ofertas, estado["asins"], estado["checagens"],
                                    estado["adiar"], recentes_ids):
        for item, asin, preco, status in lote:
            item_id = item["id"]
            agora = datetime.now()
            stats["checados"] += 1
            if status != "bloqueio":   # bloqueio não é culpa do livro: ele continua no topo da fila
                estado["checagens"][item_id] = agora.isoformat(timespec="seconds")
            if asin:
                estado["asins"][item_id] = asin
            if not preco:
                stats[status] += 1
                if status in ("sem_estoque", "erro"):
                    # espaça a próxima checagem: 3h se tinha preço recente, senão 12h -> 24h -> 72h
                    n = estado["adiar"].get(item_id, {}).get("n", 0) + 1
                    horas = 3 if item_id in recentes_ids else (12 if n == 1 else 24 if n == 2 else 72)
                    estado["adiar"][item_id] = {
                        "n": n, "ate": (agora + timedelta(hours=horas)).isoformat(timespec="seconds")}
                if status != "sem_estoque" or item_id in recentes_ids:
                    print(f"   ⏭️ Sem preço ({status}): {item['titulo'][:45]}")
                continue
            stats["ok"] += 1
            estado["adiar"].pop(item_id, None)
            item["preco_atual"] = preco

            livro_novo = item_id not in historico
            if livro_novo:
                historico[item_id] = {"menor_preco_historico": preco, "ultimo_preco_divulgado": preco,
                                      "valores_30_dias": []}
            d = historico[item_id]
            vals = d["valores_30_dias"]
            if vals and vals[-1]["data"] == hoje:      # uma entrada por dia (várias rodadas/dia)
                vals[-1]["preco"] = preco
            else:
                vals.append({"data": hoje, "preco": preco})
            d["valores_30_dias"] = vals = limpar_historico_antigo(vals)

            precos = [v["preco"] for v in vals]
            media = sum(precos) / len(precos)
            menor_prev = d["menor_preco_historico"]
            ultimo = d.get("ultimo_preco_divulgado")

            c1 = preco < menor_prev
            c2 = ultimo is not None and preco < media and preco < ultimo
            c3 = ultimo is None
            aprovado = (not livro_novo) and len(vals) >= 2 and (c1 or c2 or c3)

            if preco < menor_prev:
                d["menor_preco_historico"] = preco
            if livro_novo:
                print(f"   🆕 {item['titulo'][:40]}: preço base salvo, não posta hoje.")
            elif aprovado and item_id not in ids_aprovados:
                print(f"🔥 Aprovado: {item['titulo']}")
                desconto = (media - preco) / media if media else 0
                fatos = {
                    "titulo": item["titulo"], "categoria": item.get("categoria", ""),
                    "tags": item.get("tags", ""), "sinopse": item.get("sinopse", ""),
                    "edicao": item.get("edicao", ""),
                    "preco_atual": round(preco, 2), "media_30d": round(media, 2),
                    "desconto_pct": round(desconto * 100, 1),
                    "menor_registrado_antes": round(menor_prev, 2), "novo_minimo": c1,
                    "dias_monitorados": len(vals),
                }
                capa = f"{ASSETS_DIR}/capa_{item_id}.jpg"
                graf = f"{ASSETS_DIR}/grafico_{item_id}.png"
                combo = f"{ASSETS_DIR}/combo_{item_id}.png"
                await asyncio.to_thread(baixar_capa, item.get("imagem_url"), capa)
                gerar_grafico(vals, graf, media=media)
                banner = gerar_combo(capa, graf, combo)

                texto_ia = await asyncio.to_thread(
                    gerar_texto_telegram, fatos, item.get("opiniao_dono", ""), recentes("telegram"))
                if texto_ia:
                    registrar_texto("telegram", texto_ia)
                msg = montar_mensagem_telegram(fatos, texto_ia, item["url"], agora)

                if await enviar_mensagem_telegram(msg, caminho_foto=banner):
                    d["ultimo_preco_divulgado"] = preco
                    registro = {"id": item_id, "titulo": item["titulo"], "desconto": desconto,
                                "fatos": fatos, "url": item["url"]}
                    aprov["itens"].append(registro)
                    ids_aprovados.add(item_id)
                    candidatos_x.append(registro)
                await asyncio.sleep(random.uniform(2.5, 4.0))
            elif ultimo is not None and preco > ultimo * 1.05:
                d["ultimo_preco_divulgado"] = preco   # subiu: uma nova queda volta a poder ser divulgada

        salvar_json(HISTORICO_FILE, historico)
        salvar_json(ESTADO_FILE, estado)
        salvar_json(APROVADOS_FILE, aprov)

    print(f"📊 Rodada: {stats['checados']} checados | {stats['ok']} com preço | "
          f"{stats['sem_estoque']} sem estoque na Amazon | {stats['erro']} erros | "
          f"{stats['bloqueio']} bloqueios | {len(candidatos_x)} aprovados")

    # Fila do X: só os maiores descontos da rodada
    por_id = {o["id"]: o for o in ofertas}
    candidatos_x.sort(key=lambda c: c["desconto"], reverse=True)
    for c in candidatos_x[:MAX_X_POR_RODADA]:
        opiniao = por_id.get(c["id"], {}).get("opiniao_dono", "")
        post = await asyncio.to_thread(gerar_post_oferta, c["fatos"], opiniao, recentes("x"))
        if not post:
            print(f"   ⚠️ Sem texto aprovado para o X: {c['titulo'][:40]}")
            continue
        resposta = f"{post.frase_resposta.strip()} {c['url']} (link de afiliado)"
        enfileirar("x", [post.tweet.strip(), resposta], tipo="oferta",
                   prioridade=c["desconto"], expira_h=20)
        print(f"   📬 Na fila do X: {c['titulo'][:40]}")

    # Artigo SEO: no máximo 1 por dia. Antes do site, para entrar no index e no sitemap.
    if estado.get("artigo_data") != hoje:
        try:
            if gerar_artigo_do_dia(aprov["itens"], ofertas):
                estado["artigo_data"] = hoje
        except Exception as e:
            print(f"⚠️ Falha ao gerar artigo (bot segue normalmente): {e}")

    gerar_site_estatico(ofertas, historico)
    salvar_json(HISTORICO_FILE, historico)
    salvar_json(ESTADO_FILE, estado)
    salvar_json(APROVADOS_FILE, aprov)


async def processar_ofertas():
    with trava("bardo_dados", 3 * 3600) as livre:
        if not livre:
            print("Outra execução (coleta/render) já está em andamento. Saindo.")
            return
        await _rodada()


if __name__ == "__main__":
    asyncio.run(processar_ofertas())
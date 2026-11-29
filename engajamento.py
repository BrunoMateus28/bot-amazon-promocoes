"""Posts do X que NÃO são oferta (debate, meme, utilidade, 'espera', retrospectiva)."""
import os
import random
from collections import Counter
from datetime import datetime

from dotenv import load_dotenv
load_dotenv()

from src.util import carregar_json
from src.coleta import buscar_ofertas_csv
from src.conteudo import gerar_engajamento
from src.fila import enfileirar, recentes, contar_hoje

HISTORICO_FILE = "historico_precos.json"
POR_DIA = int(os.getenv("ENGAJAMENTO_POR_DIA", "2"))
FORMATO_DO_DIA = {0: "debate", 1: "utilidade", 2: "relatable", 3: "pergunta",
                  4: "espera", 5: "relatable", 6: "retrospectiva"}
POOL = ["debate", "relatable", "pergunta", "utilidade"]


def dados_para(formato, ofertas, historico):
    por_id = {o["id"]: o for o in ofertas}
    linhas = []
    for iid, d in historico.items():
        o = por_id.get(iid)
        vals = d.get("valores_30_dias", [])
        if not o or len(vals) < 3:
            continue
        precos = [v["preco"] for v in vals]
        atual, media = precos[-1], sum(precos) / len(precos)
        if formato == "espera" and atual >= media * 1.15:
            linhas.append({"titulo": o["titulo"], "preco_atual": round(atual, 2),
                           "media_30d": round(media, 2), "alta_pct": round((atual / media - 1) * 100)})
        elif formato == "retrospectiva":
            pico = max(precos[-8:])
            if pico > atual * 1.08:
                linhas.append({"titulo": o["titulo"], "preco_atual": round(atual, 2),
                               "pico_semana": round(pico, 2), "queda_pct": round((pico - atual) / pico * 100)})
    chave = "alta_pct" if formato == "espera" else "queda_pct"
    linhas.sort(key=lambda l: l.get(chave, 0), reverse=True)
    return linhas[:1] if formato == "espera" else linhas[:3]


def main():
    ja = contar_hoje("x", "engajamento")
    if ja >= POR_DIA:
        print("Meta de posts de comunidade do dia já cumprida.")
        return
    ofertas = buscar_ofertas_csv()
    historico = carregar_json(HISTORICO_FILE, {})
    formato = FORMATO_DO_DIA[datetime.now().weekday()] if ja == 0 else random.choice(POOL)

    dados = []
    if formato in ("espera", "retrospectiva"):
        dados = dados_para(formato, ofertas, historico)
        if not dados:
            formato = random.choice(POOL)

    termos = []
    for o in ofertas:
        termos += [t.strip() for t in (o.get("tags") or o.get("categoria") or "").replace(";", ",").split(",") if t.strip()]
    tags = ", ".join(t for t, _ in Counter(termos).most_common(6))

    texto = gerar_engajamento(formato, dados, tags, recentes("x"))
    if not texto:
        print("Nenhum texto passou no lint. Tenta de novo no próximo agendamento.")
        return
    agendar = datetime.now().timestamp() + random.uniform(600, 3 * 3600)
    enfileirar("x", [texto], tipo="engajamento", prioridade=0.2, expira_h=18, agendar_em=agendar)
    print(f"📬 Post de comunidade ({formato}) na fila.")


if __name__ == "__main__":
    main()

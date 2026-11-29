"""Leitura da planilha e raspagem de preços (assíncrona, em lotes, com cache de ASIN)."""
import asyncio
import csv
import os
import random
import re
import time
from datetime import datetime

from bs4 import BeautifulSoup
from curl_cffi import requests
from curl_cffi.requests import AsyncSession

CONCORRENCIA = int(os.getenv("COLETA_CONCORRENCIA", "3"))
POR_RODADA = int(os.getenv("COLETA_POR_RODADA", "80"))
ORCAMENTO_SEG = int(os.getenv("COLETA_ORCAMENTO_MIN", "25")) * 60

RX_ASIN = [
    re.compile(r"/(?:dp|product|ASIN)/([A-Z0-9]{10})", re.I),
    re.compile(r"/([A-Z0-9]{10})(?:[/?]|$)", re.I),
]


# ----------------------------------------------------------------------
# Planilha
# ----------------------------------------------------------------------
def _para_float(txt):
    t = (txt or "").replace("R$", "").replace(" ", "").replace("\xa0", "").strip()
    if not t:
        return 0.0
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    return float(t)


def buscar_ofertas_csv():
    url_csv = os.getenv("GOOGLE_SHEETS_CSV_URL")
    if not url_csv:
        return []
    try:
        res = requests.get(url_csv, impersonate="chrome", timeout=20)
        res.encoding = "utf-8"
        res.raise_for_status()
        linhas = [l.strip() for l in res.text.splitlines() if l.strip()]
        if not linhas:
            return []
        delim = ";" if ";" in linhas[0] else ","
        ofertas = []
        for linha in csv.DictReader(linhas, delimiter=delim):
            l = {k.strip(): (v or "").strip() for k, v in linha.items() if k}
            if not (l.get("id") and l.get("titulo") and l.get("url")):
                continue
            try:
                preco = _para_float(l.get("preco_atual", ""))
            except ValueError:
                continue
            ofertas.append({
                "id": l["id"], "titulo": l["titulo"], "preco_atual": preco,
                "url": l["url"], "imagem_url": l.get("imagem_url", ""),
                "categoria": l.get("categoria", ""),
                # colunas opcionais novas
                "tags": l.get("tags", ""),
                "opiniao_dono": l.get("opiniao_dono", ""),
                "lido": l.get("lido", ""),
                "sinopse": l.get("sinopse", ""),
                "edicao": l.get("edicao", ""),
            })
        return ofertas
    except Exception as e:
        print(f"-> Erro ao sincronizar CSV: {e}")
        return []


# ----------------------------------------------------------------------
# Amazon
# ----------------------------------------------------------------------
def extrair_asin(url):
    for rx in RX_ASIN:
        m = rx.search(url or "")
        if m:
            return m.group(1).upper()
    return None


def parse_preco(html, asin):
    soup = BeautifulSoup(html, "html.parser")
    el = (soup.select_one(f'div[data-asin="{asin}"] .a-price .a-offscreen')
          or soup.select_one(".s-result-item .a-price .a-offscreen"))
    if not el:
        return None
    txt = (el.get_text().replace("R$", "").replace("\xa0", "").replace(" ", "")
           .replace(".", "").replace(",", "."))
    m = re.search(r"(\d+\.\d{2})", txt)
    return float(m.group(1)) if m else None


URL_BUSCA = "https://www.amazon.com.br/s?k={asin}&rh=p_6%3AA1ZZFT5FULY4LN"  # só vendido e entregue pela Amazon


def _eh_bloqueio(r):
    if r.status_code in (429, 503):
        return True
    c = r.content or b""
    return b"validateCaptcha" in c or b"Digite os caracteres" in c


async def _coletar_um(s, sem, item, asins, recentes):
    """Devolve (id, asin, preco, status). status: ok | sem_estoque | bloqueio | erro.
    sem_estoque = página válida (200) sem preço no filtro da Amazon: NÃO é bloqueio."""
    async with sem:
        asin, preco, status = asins.get(item["id"]), None, "erro"
        try:
            if not asin:
                r = await s.get(item["url"], timeout=15, allow_redirects=True)
                asin = extrair_asin(str(r.url))
                if not asin:
                    return item["id"], None, None, "erro"
            # livro que tinha preço há poucos dias ganha uma tentativa extra (página degradada passageira)
            tentativas = 3 if item["id"] in recentes else 2
            for i in range(tentativas):
                r = await s.get(URL_BUSCA.format(asin=asin), timeout=15)
                if _eh_bloqueio(r):
                    status = "bloqueio"
                    await asyncio.sleep(random.uniform(8, 15))
                    continue
                if r.status_code != 200:
                    status = "erro"
                    await asyncio.sleep(random.uniform(3, 6))
                    continue
                preco = parse_preco(r.content, asin)
                if preco:
                    status = "ok"
                    break
                status = "sem_estoque"
                if item["id"] in recentes and i < tentativas - 1:
                    await asyncio.sleep(random.uniform(4, 8))
                    continue
                break
        except Exception:
            status = "erro"
        await asyncio.sleep(random.uniform(1.0, 2.5))
        return item["id"], asin, preco, status


def _lote_suspeito(resultados, recentes):
    """Um lote só é 'ruim' (sinal de bloqueio) se NENHUM item deu certo e todos os que falharam
    eram bloqueio/erro, ou eram livros que tinham preço há poucos dias. Livro importado ou
    esgotado, que nunca teve preço, é esperado e não conta."""
    return all(st in ("bloqueio", "erro") or (st == "sem_estoque" and it["id"] in recentes)
               for it, _asin, _p, st in resultados)


async def coletar_lotes(ofertas, asins, checagens, adiar=None, recentes=None):
    """Gera listas de (item, asin, preco, status). Pula livros adiados (sem estoque), mais antigos
    primeiro, com limite de livros e de tempo. Só encerra a rodada diante de bloqueio de verdade."""
    adiar, recentes = adiar or {}, recentes or set()
    inicio = time.time()
    agora = datetime.now().isoformat(timespec="seconds")
    elegiveis = [o for o in ofertas if adiar.get(o["id"], {}).get("ate", "") <= agora]
    print(f"Elegíveis: {len(elegiveis)} de {len(ofertas)} ({len(ofertas) - len(elegiveis)} adiados por falta de estoque)")
    fila = sorted(elegiveis, key=lambda o: checagens.get(o["id"], ""))[:POR_RODADA]
    por_id = {o["id"]: o for o in fila}
    sem = asyncio.Semaphore(CONCORRENCIA)
    tam = CONCORRENCIA * 2
    lotes_ruins = 0
    for i in range(0, len(fila), tam):
        if time.time() - inicio > ORCAMENTO_SEG:
            print("⏱️ Orçamento de tempo da rodada esgotado. Segue na próxima.")
            break
        lote = fila[i:i + tam]
        async with AsyncSession(impersonate="chrome") as s:   # sessão nova por lote: não acumula cookies
            res = await asyncio.gather(*(_coletar_um(s, sem, o, asins, recentes) for o in lote))
        res = [(por_id[iid], asin, preco, st) for iid, asin, preco, st in res]
        lotes_ruins = lotes_ruins + 1 if _lote_suspeito(res, recentes) else 0
        yield res
        if lotes_ruins >= 3:
            print("🚧 3 lotes seguidos sem sucesso em livros que tinham preço (ou 503/captcha). "
                  "Parece bloqueio da Amazon. Encerrando a rodada.")
            break


# ----------------------------------------------------------------------
# Compatibilidade com scripts antigos que importavam estas funções do bot.py
# ----------------------------------------------------------------------
def obter_asin_do_link(url_curta):
    try:
        res = requests.get(url_curta, impersonate="chrome", timeout=15, allow_redirects=True)
        return extrair_asin(res.url)
    except Exception as e:
        print(f"  ❌ Erro ao decodificar link: {e}")
        return None


def raspar_preco_amazon_direto(url_original):
    asin = obter_asin_do_link(url_original)
    if not asin:
        return None
    for _ in range(3):
        try:
            res = requests.get(
                f"https://www.amazon.com.br/s?k={asin}&rh=p_6%3AA1ZZFT5FULY4LN",
                impersonate="chrome", timeout=15)
            if res.status_code == 200:
                return parse_preco(res.content, asin)
        except Exception:
            pass
        time.sleep(random.uniform(2.0, 5.0))
    return None
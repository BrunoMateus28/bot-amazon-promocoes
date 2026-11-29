"""Leitura da planilha e raspagem de preços (assíncrona, em lotes, com cache de ASIN)."""
import asyncio
import csv
import os
import random
import re
import time

from bs4 import BeautifulSoup
from curl_cffi import requests
from curl_cffi.requests import AsyncSession

CONCORRENCIA = int(os.getenv("COLETA_CONCORRENCIA", "4"))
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


async def _coletar_um(s, sem, item, asins):
    async with sem:
        asin = asins.get(item["id"])
        preco = None
        try:
            if not asin:
                r = await s.get(item["url"], timeout=15, allow_redirects=True)
                asin = extrair_asin(str(r.url))
                if not asin:
                    return item["id"], None, None
            for _ in range(2):
                r = await s.get(
                    f"https://www.amazon.com.br/s?k={asin}&rh=p_6%3AA1ZZFT5FULY4LN", timeout=15)
                if r.status_code == 200:
                    preco = parse_preco(r.content, asin)
                    break
                if r.status_code in (429, 503):
                    await asyncio.sleep(random.uniform(8, 15))
                else:
                    await asyncio.sleep(random.uniform(3, 6))
        except Exception:
            pass
        await asyncio.sleep(random.uniform(1.0, 2.5))
        return item["id"], asin, preco


async def coletar_lotes(ofertas, asins, checagens):
    """Gera listas de (item, asin, preco). Mais antigos primeiro, limite de livros e de tempo.
    Se a Amazon começar a bloquear (3 lotes seguidos sem nenhum preço), encerra a rodada."""
    inicio = time.time()
    sem = asyncio.Semaphore(CONCORRENCIA)
    fila = sorted(ofertas, key=lambda o: checagens.get(o["id"], ""))[:POR_RODADA]
    por_id = {o["id"]: o for o in fila}
    tam = CONCORRENCIA * 2
    lotes_ruins = 0
    async with AsyncSession(impersonate="chrome") as s:
        for i in range(0, len(fila), tam):
            if time.time() - inicio > ORCAMENTO_SEG:
                print("⏱️ Orçamento de tempo da rodada esgotado. Segue na próxima.")
                break
            lote = fila[i:i + tam]
            res = await asyncio.gather(*(_coletar_um(s, sem, o, asins) for o in lote))
            lotes_ruins = lotes_ruins + 1 if all(p is None for _, _, p in res) else 0
            yield [(por_id[iid], asin, preco) for iid, asin, preco in res]
            if lotes_ruins >= 3:
                print("🚧 Amazon parece estar bloqueando. Encerrando a rodada.")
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

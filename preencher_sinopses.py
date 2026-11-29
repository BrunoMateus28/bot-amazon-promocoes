"""Preenche as colunas sinopse, tags e edicao da planilha, a partir da página do produto na Amazon
(descrição + categorias + detalhes) condensadas pelo Gemini. Não inventa: sem descrição, deixa vazio.

  python preencher_sinopses.py --teste 3     -> faz só 3 livros e mostra tudo na tela
  python preencher_sinopses.py               -> 60 livros por execução (retoma de onde parou)
  python preencher_sinopses.py --tudo        -> todos os pendentes (deixe rodando)
  python preencher_sinopses.py --refazer     -> ignora o cache e refaz os livros processados
  python preencher_sinopses.py --so-ia       -> só resume o que já foi baixado (use se a Amazon bloquear)

Saídas (pasta saida/):
  planilha_preencher.csv  -> 3 colunas (sinopse, tags, edicao) na MESMA ordem das linhas da planilha: é só colar
  planilha_revisao.csv    -> id, título, resultado e status de cada livro, para você conferir"""
import argparse
import asyncio
import csv
import io
import json
import os
import random
import re
import time

from dotenv import load_dotenv
load_dotenv()

from bs4 import BeautifulSoup
from curl_cffi import requests
from curl_cffi.requests import AsyncSession
from pydantic import BaseModel

from src.coleta import extrair_asin
from src.conteudo import gerar_json
from src.util import carregar_json, salvar_json

CACHE = "preencher_cache.json"
SAIDA_COLAR = os.path.join("saida", "planilha_preencher.csv")
SAIDA_REVISAO = os.path.join("saida", "planilha_revisao.csv")
CONCORRENCIA = 2
# Tarefa em lote e simples: o modelo mais leve e barato resolve (e costuma ter menos fila)
MODELO_PREENCHER = os.getenv("GEMINI_MODEL_PREENCHER", "gemini-3.5-flash-lite")

VOCAB = ["fantasia", "fantasia épica", "grimdark", "romantasia", "fantasia urbana", "cozy", "sword & sorcery",
         "mitologia", "young adult", "distopia", "ficção científica", "terror", "suspense", "romance",
         "clássico", "infantojuvenil", "HQ/mangá", "série"]

REGRAS_CATEGORIA = [
    (r"fantasia", "fantasia"), (r"fic[cç][aã]o cient[ií]fica", "ficção científica"),
    (r"terror|horror", "terror"), (r"suspense|thriller|policial|mist[eé]rio", "suspense"),
    (r"romance", "romance"), (r"infantil|infantojuvenil|jovens", "infantojuvenil"),
    (r"quadrinhos|mang[aá]|hq", "HQ/mangá"), (r"cl[aá]ssic", "clássico"),
    (r"mitologia", "mitologia"), (r"distopia", "distopia"),
]

SISTEMA = ("Você extrai fatos de descrições de livros para uma planilha interna. Use SOMENTE o texto fornecido. "
           "Não invente, não complete com seu conhecimento e não copie o texto de marketing: "
           "reescreva de forma neutra e curta.")


class Resumo(BaseModel):
    sinopse: str
    tags: list[str]


# ----------------------------------------------------------------------
# Planilha
# ----------------------------------------------------------------------
def ler_planilha():
    url = os.getenv("GOOGLE_SHEETS_CSV_URL")
    if not url:
        raise SystemExit("GOOGLE_SHEETS_CSV_URL não está no .env")
    r = requests.get(url, impersonate="chrome", timeout=30)
    r.encoding = "utf-8"
    texto = r.text
    delim = ";" if ";" in texto.splitlines()[0] else ","
    linhas = list(csv.reader(io.StringIO(texto, newline=""), delimiter=delim))
    cab = [c.strip() for c in linhas[0]]
    return cab, linhas[1:]


def cel(linha, cab, nome):
    if nome in cab:
        i = cab.index(nome)
        return linha[i].strip() if i < len(linha) else ""
    return ""


# ----------------------------------------------------------------------
# Amazon
# ----------------------------------------------------------------------
def _txt(soup, sel):
    el = soup.select_one(sel)
    return el.get_text(" ", strip=True) if el else ""


def parse_produto(html):
    soup = BeautifulSoup(html, "html.parser")
    desc = ""
    for sel in ("#bookDescription_feature_div .a-expander-content", "#bookDescription_feature_div",
                "#productDescription", "#book-description"):
        d = _txt(soup, sel)
        if len(d) > 80:
            desc = re.sub(r"\s*(Ler mais|Ver mais|Read more)\s*$", "", d, flags=re.I)[:3000]
            break
    categorias = [a.get_text(strip=True) for a in soup.select("#wayfinding-breadcrumbs_feature_div a")]

    escopo = " ".join(_txt(soup, s) for s in (
        "#productSubtitle", "#detailBullets_feature_div", "#detailBulletsWrapper_feature_div",
        "#rpi-attribute-book_details-fiona_pages", "#rpi-attribute-book_details-publisher",
        "#productDetails_detailBullets_sections1"))
    escopo = re.sub(r"[\u200e\u200f]", "", escopo)
    partes = []
    m = re.search(r"capa\s+(dura|comum)|brochura|\bbox\b", escopo, re.I)
    if m:
        partes.append(m.group(0).capitalize())
    m = re.search(r"(\d{2,4})\s*p[aá]ginas", escopo, re.I)
    if m:
        partes.append(f"{m.group(1)} pág.")
    m = re.search(r"Editora\s*:?\s*([^;:\n(]{2,40}?)(?:\s*\(|\s{2,}|;|\s+(?:Idioma|Capa|Data|Dimens|ISBN|Edi[cç][aã]o|N[uú]mero|Peso|Tamanho|Cole[cç][aã]o|Brochura)|$)", escopo)
    if m:
        partes.append(m.group(1).strip())
    return {"descricao": desc, "categorias": categorias, "edicao": ", ".join(partes)[:90]}


async def baixar_pagina(s, asin):
    """Devolve o HTML, ou None se a Amazon bloqueou."""
    r = await s.get(f"https://www.amazon.com.br/dp/{asin}", timeout=25,
                    headers={"Accept-Language": "pt-BR,pt;q=0.9"})
    corpo = r.text or ""
    if r.status_code in (429, 503) or "validateCaptcha" in corpo or "Digite os caracteres" in corpo:
        return None
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    return corpo


# ----------------------------------------------------------------------
# Tags e resumo
# ----------------------------------------------------------------------
def tags_por_categoria(categorias):
    texto = " ".join(categorias).lower()
    return [tag for rx, tag in REGRAS_CATEGORIA if re.search(rx, texto)]


def _dedupe(lista):
    vistos, out = set(), []
    for t in lista:
        if t.lower() not in vistos:
            vistos.add(t.lower())
            out.append(t)
    return out


def resumir(titulo, descricao, categorias):
    prompt = (f"TÍTULO: {titulo}\nCATEGORIAS DA AMAZON: {' > '.join(categorias) or '(nenhuma)'}\n"
              f"DESCRIÇÃO DA AMAZON:\n{descricao}\n\nTarefa:\n"
              '1) "sinopse": 1 a 2 frases, até 260 caracteres, português do Brasil, tom neutro, sem spoilers e '
              "sem adjetivos de propaganda, descrevendo a premissa (quem, onde, qual conflito). "
              'Se a descrição não disser a premissa, deixe "".\n'
              f'2) "tags": de 1 a 4 itens escolhidos APENAS desta lista: {", ".join(VOCAB)}. '
              "Só inclua o que a descrição ou as categorias sustentam.")
    out = gerar_json(prompt, Resumo, SISTEMA, 0.2, prazo_s=120, modelo=MODELO_PREENCHER)
    sin = out.sinopse.strip()
    if len(sin) > 300 or "http" in sin:
        sin = ""
    validas = {v.lower(): v for v in VOCAB}
    tags = _dedupe([validas[t.strip().lower()] for t in out.tags if t.strip().lower() in validas])
    return Resumo(sinopse=sin, tags=tags)


# ----------------------------------------------------------------------
# Processamento
# ----------------------------------------------------------------------
async def coletar(s, sem, livro, asins):
    """FASE 1 (Amazon): baixa a página e guarda descrição, categorias e edição. Não usa o Gemini."""
    iid, url, titulo = livro["id"], livro["url"], livro["titulo"]
    res = {"titulo": titulo, "ts": time.time()}
    async with sem:
        try:
            asin = asins.get(iid)
            if not asin:
                r = await s.get(url, timeout=20, allow_redirects=True)
                asin = extrair_asin(str(r.url))
                await asyncio.sleep(random.uniform(1, 2))
            if not asin:
                return iid, {**res, "status": "erro", "erro": "ASIN não encontrado"}
            res["asin"] = asin
            html = await baixar_pagina(s, asin)
            await asyncio.sleep(random.uniform(2.5, 5))
        except Exception as e:
            return iid, {**res, "status": "erro", "erro": f"{type(e).__name__}: {e}"[:200]}
    if html is None:
        return iid, {**res, "status": "bloqueio"}
    info = parse_produto(html)
    res.update(edicao=info["edicao"], tags=tags_por_categoria(info["categorias"])[:4], sinopse="")
    if not info["descricao"]:
        return iid, {**res, "status": "sem_descricao"}
    return iid, {**res, "status": "coletado", "descricao": info["descricao"], "categorias": info["categorias"]}


def gravar_saidas(cab, linhas, cache):
    os.makedirs("saida", exist_ok=True)
    with open(SAIDA_COLAR, "w", encoding="utf-8-sig", newline="") as fc, \
         open(SAIDA_REVISAO, "w", encoding="utf-8-sig", newline="") as fr:
        wc, wr = csv.writer(fc), csv.writer(fr)
        wc.writerow(["sinopse", "tags", "edicao"])
        wr.writerow(["id", "titulo", "sinopse", "tags", "edicao", "status"])
        for l in linhas:
            iid = cel(l, cab, "id")
            c = cache.get(iid, {})
            sinopse = cel(l, cab, "sinopse") or c.get("sinopse", "")      # o que você escreveu à mão prevalece
            tags = cel(l, cab, "tags") or ", ".join(c.get("tags", []))
            edicao = cel(l, cab, "edicao") or c.get("edicao", "")
            wc.writerow([sinopse, tags, edicao])
            if iid:
                wr.writerow([iid, cel(l, cab, "titulo"), sinopse, tags, edicao, c.get("status", "pendente")])


async def main(a):
    cab, linhas = ler_planilha()
    for col in ("id", "titulo", "url"):
        if col not in cab:
            raise SystemExit(f"A planilha precisa da coluna '{col}'.")
    cache = carregar_json(CACHE, {})
    asins = carregar_json("estado.json", {}).get("asins", {})
    st = lambda iid: cache.get(iid, {}).get("status")

    livros = [{"id": cel(l, cab, "id"), "titulo": cel(l, cab, "titulo"), "url": cel(l, cab, "url")}
              for l in linhas if cel(l, cab, "id") and cel(l, cab, "url")
              and not (cel(l, cab, "sinopse") and cel(l, cab, "tags") and cel(l, cab, "edicao"))]
    pendentes = [b for b in livros if a.refazer or st(b["id"]) not in ("ok", "sem_descricao")]
    print(f"{len(livros)} livros com sinopse, tags ou edição por preencher | {len(pendentes)} ainda por processar")
    limite = a.teste or (len(pendentes) if a.tudo else a.max)
    alvo = pendentes[:limite]

    try:
        # ---------------- FASE 1: Amazon ----------------
        if not a.so_ia:
            fase1 = [b for b in alvo if a.refazer or st(b["id"]) != "coletado"]
            print(f"\n[Fase 1/2] Amazon: {len(fase1)} páginas")
            sem, bloqueios = asyncio.Semaphore(CONCORRENCIA), 0
            async with AsyncSession(impersonate="chrome") as s:
                for i in range(0, len(fase1), CONCORRENCIA):
                    lote = fase1[i:i + CONCORRENCIA]
                    print(f"  ... baixando {i + 1}-{i + len(lote)} de {len(fase1)}", flush=True)
                    resultados = await asyncio.gather(*(coletar(s, sem, b, asins) for b in lote))
                    for iid, res in resultados:
                        print(f"  [{res['status']:<13}] {res['titulo'][:45]} | edição: {res.get('edicao') or '-'}")
                        if res["status"] in ("coletado", "sem_descricao"):
                            cache[iid] = res
                        elif res["status"] == "erro":
                            print(f"        erro: {res.get('erro')}")
                    salvar_json(CACHE, cache)
                    bloqueios = bloqueios + 1 if all(r["status"] == "bloqueio" for _, r in resultados) else 0
                    if bloqueios >= 3:
                        print("\n🚧 A Amazon está bloqueando. Esperando algumas horas e rodando de novo, ele retoma.")
                        break

        # ---------------- FASE 2: Gemini ----------------
        fase2 = [b["id"] for b in alvo if st(b["id"]) == "coletado"]
        print(f"\n[Fase 2/2] Gemini: {len(fase2)} sinopses")
        falhas = 0
        for iid in fase2:
            res = cache[iid]
            print(f"  🤖 {res['titulo'][:50]} ...", flush=True)
            t0 = time.time()
            try:
                r = await asyncio.to_thread(resumir, res["titulo"], res["descricao"], res["categorias"])
            except Exception as e:
                falhas += 1
                print(f"     ❌ falhou em {time.time() - t0:.0f}s: {str(e)[:110]}")
                if falhas >= 3:
                    print("\n🚧 Gemini indisponível agora. Rode de novo mais tarde: a parte da Amazon está salva e não repete.")
                    break
                continue
            falhas = 0
            res.update(status="ok", sinopse=r.sinopse, tags=_dedupe(r.tags + res.get("tags", []))[:4])
            res.pop("descricao", None)
            res.pop("categorias", None)
            salvar_json(CACHE, cache)
            print(f"     ✅ {time.time() - t0:.0f}s | {r.sinopse or '-'} | tags: {', '.join(res['tags']) or '-'}")
    finally:
        salvar_json(CACHE, cache)
        gravar_saidas(cab, linhas, cache)
        ok = sum(1 for v in cache.values() if v.get("status") == "ok")
        restam = len([b for b in pendentes if st(b["id"]) not in ("ok", "sem_descricao")])
        print(f"\nProntos: {ok} | faltam: {restam}")
        print(f"Para colar na planilha: {SAIDA_COLAR}\nPara conferir:          {SAIDA_REVISAO}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--teste", type=int, default=0)
    ap.add_argument("--max", type=int, default=60)
    ap.add_argument("--tudo", action="store_true")
    ap.add_argument("--refazer", action="store_true")
    ap.add_argument("--so-ia", action="store_true", help="só resume o que já foi baixado da Amazon")
    try:
        asyncio.run(main(ap.parse_args()))
    except KeyboardInterrupt:
        print("\nInterrompido. O progresso foi salvo; rode de novo para continuar.")
        os._exit(130)
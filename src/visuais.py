"""Busca e cacheia imagens editoriais relevantes para cada cena do BookTok."""
from __future__ import annotations

import hashlib
import os
import re
import urllib.request
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "assets" / "cache_visuais"
DOMINIOS_BLOQUEADOS = (
    "shutterstock", "gettyimages", "istockphoto", "alamy", "depositphotos",
    "123rf", "dreamstime", "vecteezy", "pngtree", "lovepik", "freepik",
    "envato", "storyblocks", "pinterest", "imgflip", "memegenerator",
)


def _chave(query: str) -> str:
    return hashlib.sha256(query.casefold().encode("utf-8")).hexdigest()[:24]


def _baixar_validar(url: str, destino: Path) -> bool:
    if not url.startswith("https://"):
        return False
    if any(d in url.lower() for d in DOMINIOS_BLOQUEADOS):
        return False
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
            "Accept": "image/avif,image/webp,image/png,image/jpeg,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resposta:
            tipo = resposta.headers.get("Content-Type", "").lower()
            if not tipo.startswith("image/"):
                return False
            dados = resposta.read(12 * 1024 * 1024 + 1)
        if len(dados) < 9000 or len(dados) > 12 * 1024 * 1024:
            return False
        temporario = destino.with_suffix(".download")
        temporario.write_bytes(dados)
        try:
            with Image.open(temporario) as img:
                img.verify()
            with Image.open(temporario) as img:
                img = ImageOps.exif_transpose(img).convert("RGB")
                if img.width < 500 or img.height < 300:
                    return False
                razao = img.width / max(1, img.height)
                if not 0.62 <= razao <= 2.5:
                    return False
                img.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
                img.save(destino, "JPEG", quality=90, optimize=True)
            return destino.exists() and destino.stat().st_size > 5000
        finally:
            temporario.unlink(missing_ok=True)
    except Exception:
        return False


def buscar_fundos_por_cena(consultas, fatos=None):
    """Retorna imagens locais em cache, uma por consulta; nunca falha o render inteiro."""
    if os.getenv("IMAGENS_CENA", "1").strip().lower() not in {"1", "true", "sim", "yes"}:
        return []
    consultas = [re.sub(r"\s+", " ", str(q)).strip()[:140] for q in (consultas or [])]
    consultas = [q for q in consultas if 3 <= len(q.split()) <= 12][:8]
    if not consultas:
        return []

    CACHE.mkdir(parents=True, exist_ok=True)
    try:
        from ddgs import DDGS
    except ImportError:
        print("[Visuais] pacote ddgs ausente; usando fundos locais.", flush=True)
        return []

    saida = []
    hashes = set()
    for consulta in consultas:
        destino = CACHE / f"{_chave(consulta)}.jpg"
        if destino.is_file() and destino.stat().st_size > 5000:
            saida.append(str(destino))
            continue
        try:
            resultados = DDGS(timeout=12).images(consulta, max_results=10) or []
        except Exception as exc:
            print(f"[Visuais] busca falhou para '{consulta[:45]}': {type(exc).__name__}", flush=True)
            continue
        escolhido = False
        for item in resultados:
            url = item.get("image") or ""
            if not url.startswith("https://"):
                continue
            if url in hashes:
                continue
            if _baixar_validar(url, destino):
                hashes.add(url)
                saida.append(str(destino))
                escolhido = True
                break
        if not escolhido:
            destino.unlink(missing_ok=True)
        if len(saida) >= 8:
            break
    print(f"[Visuais] {len(saida)}/{len(consultas)} imagens específicas encontradas.", flush=True)
    return saida

"""Transcrição local e timestamps por palavra com faster-whisper."""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

_modelo = None
_modelo_chave = None
_lock = threading.Lock()


def _obter_modelo():
    global _modelo, _modelo_chave
    nome = os.getenv("WHISPER_MODEL", "small")
    device = os.getenv("WHISPER_DEVICE", "cpu")
    compute = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
    chave = (nome, device, compute)
    with _lock:
        if _modelo is None or _modelo_chave != chave:
            from faster_whisper import WhisperModel
            print(f"[Whisper] Carregando modelo {nome} ({device}/{compute})...", flush=True)
            _modelo = WhisperModel(nome, device=device, compute_type=compute)
            _modelo_chave = chave
    return _modelo


def _normalizar(texto: str) -> list[str]:
    return re.findall(r"[\wÀ-ÿ]+", (texto or "").lower())


def transcrever_blocos(audio_path, texto_esperado="", max_palavras=3):
    """Retorna blocos (início, fim, palavras) com timestamps detectados no áudio real.

    O Whisper transcreve o que foi efetivamente falado; não força o texto do roteiro
    sobre a narração. Se a transcrição estiver muito distante do roteiro, retorna []
    para o render manter o fallback de sincronização do TTS.
    """
    caminho = Path(audio_path)
    if not caminho.is_file() or caminho.stat().st_size < 2048:
        raise RuntimeError(f"Áudio inexistente ou inválido: {caminho}")

    model = _obter_modelo()
    segments, info = model.transcribe(
        str(caminho),
        language="pt",
        task="transcribe",
        word_timestamps=True,
        vad_filter=False,
        beam_size=5,
        condition_on_previous_text=False,
    )

    palavras = []
    for segmento in segments:
        for palavra in (segmento.words or []):
            texto = (palavra.word or "").strip()
            inicio = max(0.0, float(palavra.start))
            fim = max(inicio + 0.06, float(palavra.end))
            if texto:
                palavras.append((inicio, fim, texto))

    if not palavras:
        return []

    esperado = _normalizar(texto_esperado)
    ouvido = _normalizar(" ".join(p[2] for p in palavras))
    if esperado:
        proporcao = len(ouvido) / max(1, len(esperado))
        if not 0.62 <= proporcao <= 1.42:
            print(
                f"[Whisper] Transcrição divergente do roteiro ({len(ouvido)} vs {len(esperado)} palavras); "
                "mantendo timestamps do TTS.",
                flush=True,
            )
            return []

    blocos = []
    atual = []
    for item in palavras:
        atual.append(item)
        texto_atual = item[2]
        encerra_frase = bool(re.search(r"[.!?…]$", texto_atual))
        if len(atual) >= max(1, max_palavras) or (encerra_frase and len(atual) >= 2):
            blocos.append((atual[0][0], max(atual[-1][1], atual[0][0] + 0.12), [x[2] for x in atual]))
            atual = []
    if atual:
        blocos.append((atual[0][0], max(atual[-1][1], atual[0][0] + 0.12), [x[2] for x in atual]))

    # Corrige sobreposição residual do alinhador e descarta intervalos impossíveis.
    limpos = []
    cursor = 0.0
    for inicio, fim, tokens in blocos:
        inicio = max(cursor, inicio)
        fim = max(inicio + 0.10, fim)
        if fim - inicio > 0.08:
            limpos.append((inicio, fim, tokens))
            cursor = fim
    print(f"[Whisper] {len(palavras)} palavras alinhadas em {len(limpos)} legendas.", flush=True)
    return limpos

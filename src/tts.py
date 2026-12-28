"""Síntese de narração com Gemini 3.8 Flash TTS pela Interactions API."""
import base64
import os
import time

from google import genai

MODEL = os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts")
VOICE = os.getenv("GEMINI_TTS_VOICE", "Charon")
TIMEOUT_MS = int(os.getenv("GEMINI_TTS_TIMEOUT_MS", "120000"))
_client = None


def _cliente():
    global _client
    if _client is None:
        key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not key:
            raise RuntimeError("Defina GEMINI_API_KEY no arquivo .env")
        # A API de TTS exige v1beta, inclusive com google-genai 3.x.
        _client = genai.Client(
            api_key=key,
            http_options={
                "api_version": "v1beta",
                "timeout": TIMEOUT_MS,
            },
        )
    return _client


def sintetizar_audio(texto, destino):
    """Gera um WAV mono, PCM 16-bit/24 kHz, e retorna o caminho."""
    texto = (texto or "").strip()
    if not texto:
        raise ValueError("Texto vazio para sintetizar.")
    if len(texto.encode("utf-8")) > 7000:
        raise ValueError("Texto excede o limite seguro de 7.000 bytes do Gemini TTS.")

    estilo = (
        "Português brasileiro. Narrador de fantasia experiente, voz adulta, "
        "timbre quente e levemente grave. Dicção clara, ritmo natural de vídeo curto, "
        "energia envolvente, sem soar como locutor de propaganda."
    )

    ultimo = None
    for tentativa in range(3):
        try:
            interaction = _cliente().interactions.create(
                model=MODEL,
                input=[{
                    "type": "user_input",
                    "content": [{
                        "type": "text",
                        "text": texto,
                        "annotations": [{
                            "type": "speech_metadata",
                            "style": estilo,
                        }],
                    }],
                }],
                response_format={"type": "audio"},
                generation_config={
                    "speech_config": [{"voice": VOICE}],
                },
            )

            audio = getattr(
                getattr(interaction, "output_audio", None),
                "data",
                None,
            )
            if not audio:
                raise RuntimeError(
                    "Gemini TTS não retornou áudio. Verifique modelo, cota e API key."
                )

            audio_bytes = base64.b64decode(audio) if isinstance(audio, str) else bytes(audio)
            # A resposta unary da Interactions API é WAV completo por padrão.
            if not (audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE"):
                raise RuntimeError(
                    "Gemini retornou áudio sem cabeçalho WAV; "
                    "não vou gravar PCM bruto com extensão .wav."
                )

            destino = str(destino)
            with open(destino, "wb") as arquivo:
                arquivo.write(audio_bytes)

            if os.path.getsize(destino) < 2048:
                raise RuntimeError("Gemini TTS retornou áudio vazio ou muito curto.")
            return destino

        except Exception as exc:
            ultimo = exc
            msg = str(exc).lower()
            transitorio = any(x in msg for x in (
                "429", "500", "503", "504", "resource_exhausted",
                "unavailable", "deadline", "timeout",
            ))
            if not transitorio or tentativa == 2:
                raise
            time.sleep(2 ** (tentativa + 1))

    raise RuntimeError(f"Falha no Gemini TTS: {ultimo}")

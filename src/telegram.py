import asyncio
import os

from telegram import Bot
from telegram.error import BadRequest, RetryAfter
from telegram.request import HTTPXRequest


def _bot(timeout=30.0):
    token = os.getenv("TELEGRAM_TOKEN")
    if not token:
        return None
    return Bot(token=token, request=HTTPXRequest(connect_timeout=timeout, read_timeout=timeout,
                                                 write_timeout=timeout))


async def _enviar(fn, **kw):
    """Reenvia em caso de flood control e cai para texto puro se o parse falhar."""
    for _ in range(3):
        try:
            return await fn(**kw)
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except BadRequest as e:
            if "parse" in str(e).lower() and kw.get("parse_mode"):
                kw.pop("parse_mode")
                continue
            raise
    return None


async def enviar_mensagem_telegram(texto, caminho_foto=None, parse_mode="HTML"):
    """Envia para o canal (TELEGRAM_CHAT_ID). Retorna True/False."""
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    bot = _bot()
    if not bot or not chat_id:
        print("Credenciais do Telegram não configuradas.")
        return False
    try:
        async with bot:
            if caminho_foto and os.path.exists(caminho_foto):
                with open(caminho_foto, "rb") as f:
                    foto = f.read()
                if len(texto) <= 1024:
                    await _enviar(bot.send_photo, chat_id=chat_id, photo=foto, caption=texto,
                                  parse_mode=parse_mode)
                else:
                    await _enviar(bot.send_photo, chat_id=chat_id, photo=foto)
                    await _enviar(bot.send_message, chat_id=chat_id, text=texto, parse_mode=parse_mode)
            else:
                await _enviar(bot.send_message, chat_id=chat_id, text=texto, parse_mode=parse_mode)
        return True
    except Exception as e:
        print(f"Erro ao enviar para o Telegram: {e}")
        return False


async def enviar_video_telegram(texto, caminho_video):
    """Envia vídeo para o seu chat privado (TELEGRAM_MY_CHAT_ID)."""
    chat_id = os.getenv("TELEGRAM_MY_CHAT_ID")
    bot = _bot(60.0)
    if not bot or not chat_id or not os.path.exists(caminho_video):
        return False
    try:
        async with bot:
            with open(caminho_video, "rb") as f:
                video = f.read()
            await _enviar(bot.send_video, chat_id=chat_id, video=video, caption=texto[:1024])
        return True
    except Exception as e:
        print(f"Erro ao enviar vídeo: {e}")
        return False


async def enviar_alerta(texto, caminho_foto=None):
    """Alerta técnico para o seu chat privado (falhas do poster, sessão expirada etc.)."""
    chat_id = os.getenv("TELEGRAM_MY_CHAT_ID")
    bot = _bot()
    if not bot or not chat_id:
        print(f"[ALERTA] {texto}")
        return False
    try:
        async with bot:
            if caminho_foto and os.path.exists(caminho_foto):
                with open(caminho_foto, "rb") as f:
                    await bot.send_photo(chat_id=chat_id, photo=f.read(), caption=texto[:1024])
            else:
                await bot.send_message(chat_id=chat_id, text=texto)
        return True
    except Exception as e:
        print(f"[ALERTA] {texto} (falha ao enviar: {e})")
        return False

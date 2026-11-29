"""Vídeo estilo TikTok: voz (edge-tts) + legendas palavra a palavra (ASS) + montagem via FFmpeg.
Sem barras de progresso, sem banner, sem piscar. Fundo: B-roll seu (assets/broll/*.mp4) ou capa borrada."""
import asyncio
import glob
import os
import random
import re
import subprocess

import edge_tts

from src.midia import garantir_fonte

FFMPEG = os.getenv("FFMPEG", "ffmpeg")
FFPROBE = os.getenv("FFPROBE", "ffprobe")
VOZ = os.getenv("VOZ_BARDO", "pt-BR-AntonioNeural")  # uma voz só: o Bardo é um personagem
BROLL_DIR = os.path.join("assets", "broll")
MUSICA_DIR = os.path.join("assets", "musica")


# ----------------------------------------------------------------------
def duracao_audio(caminho):
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", caminho], capture_output=True, text=True)
        return float(r.stdout.strip())
    except Exception:
        r = subprocess.run([FFMPEG, "-i", caminho], capture_output=True, text=True)
        m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", r.stderr)
        h, mi, s = m.groups()
        return int(h) * 3600 + int(mi) * 60 + float(s)


async def narrar(texto, mp3):
    rate = f"+{random.randint(3, 8)}%"
    try:
        com = edge_tts.Communicate(texto, VOZ, rate=rate, boundary="WordBoundary")
    except TypeError:  # edge-tts antigo: já emite WordBoundary por padrão
        com = edge_tts.Communicate(texto, VOZ, rate=rate)
    palavras = []
    with open(mp3, "wb") as f:
        async for ch in com.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                ini = ch["offset"] / 1e7
                palavras.append((ch["text"], ini, ini + ch["duration"] / 1e7))
    return palavras  # [(palavra, inicio_s, fim_s)]


def distribuir_palavras(texto, dur):
    ws = texto.split()
    passo = dur / max(1, len(ws))
    return [(w, i * passo, (i + 1) * passo) for i, w in enumerate(ws)]


def _t(s):
    return f"{int(s // 3600)}:{int(s % 3600 // 60):02d}:{s % 60:05.2f}"


def gerar_ass(palavras, caminho, grupo=3):
    cab = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n"
           "[V4+ Styles]\nFormat: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,"
           "Bold,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV\n"
           "Style: Cap,Montserrat,88,&H00FFFFFF,&H00000000,&H64000000,1,1,8,2,2,90,90,690\n\n"
           "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n")
    blocos, atual = [], []
    for p in palavras:
        atual.append(p)
        if len(atual) >= grupo or re.search(r"[.!?…]$", p[0]):
            blocos.append(atual)
            atual = []
    if atual:
        blocos.append(atual)
    linhas = []
    for i, b in enumerate(blocos):
        ini = b[0][1]
        fim = b[-1][2] + 0.08
        if i + 1 < len(blocos):
            fim = min(fim, blocos[i + 1][0][1])
        txt = " ".join(w[0] for w in b).upper().replace("{", "").replace("}", "").replace("\n", " ")
        linhas.append(f"Dialogue: 0,{_t(ini)},{_t(max(fim, ini + 0.1))},Cap,,0,0,0,,{txt}")
    with open(caminho, "w", encoding="utf-8") as f:
        f.write(cab + "\n".join(linhas))


def _renderizar(capa, grafico, narracao, ass, saida, dur):
    brolls = glob.glob(os.path.join(BROLL_DIR, "*.mp4"))
    musicas = glob.glob(os.path.join(MUSICA_DIR, "*.mp3"))
    broll = random.choice(brolls) if brolls else None
    musica = random.choice(musicas) if musicas else None
    t_graf = max(3.0, dur * 0.55)

    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error"]
    if broll:
        cmd += ["-stream_loop", "-1", "-i", broll]
    else:
        cmd += ["-loop", "1", "-framerate", "30", "-t", f"{dur:.2f}", "-i", capa]
    cmd += ["-loop", "1", "-framerate", "30", "-t", f"{dur:.2f}", "-i", capa]  # índice 1 = capa
    idx = 2
    idx_graf = None
    if grafico:
        cmd += ["-loop", "1", "-framerate", "30", "-t", f"{dur:.2f}", "-i", grafico]
        idx_graf = idx
        idx += 1
    cmd += ["-i", narracao]
    idx_nar = idx
    idx += 1
    idx_mus = None
    if musica:
        try:
            ini = random.uniform(0, max(0.0, duracao_audio(musica) - dur - 5))
        except Exception:
            ini = 0
        cmd += ["-stream_loop", "-1", "-ss", f"{ini:.1f}", "-i", musica]
        idx_mus = idx

    largura_capa, y_capa = (440, 170) if broll else (560, 180)
    desfoque = "" if broll else "gblur=sigma=45,"
    sub = ass.replace("\\", "/")
    partes = [
        f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,"
        f"{desfoque}eq=brightness=-0.18[bg]",
        f"[1:v]scale=w='{largura_capa}*(1+0.02*t)':h=-2:eval=frame[fg]",
    ]
    if idx_graf is not None:
        partes += [
            f"[bg][fg]overlay=x=(W-w)/2:y={y_capa}:enable='lt(t,{t_graf:.2f})'[v1]",
            f"[{idx_graf}:v]scale=940:-2,format=rgba,fade=t=in:st={t_graf:.2f}:d=0.4:alpha=1[gr]",
            "[v1][gr]overlay=x=(W-w)/2:y=300[v2]",
        ]
    else:
        partes.append(f"[bg][fg]overlay=x=(W-w)/2:y={y_capa}[v2]")
    partes.append(f"[v2]subtitles='{sub}':fontsdir='assets'[v]")
    partes.append(f"[{idx_nar}:a]loudnorm=I=-16:TP=-1.5:LRA=11,apad=pad_dur=1[na]")
    if idx_mus is not None:
        partes.append(f"[{idx_mus}:a]volume=0.10,afade=t=in:d=1.2,afade=t=out:st={max(0, dur - 1.5):.2f}:d=1.5[mu]")
        partes.append("[na][mu]amix=inputs=2:duration=first:normalize=0[a]")
    else:
        partes.append("[na]anull[a]")

    cmd += ["-filter_complex", ";".join(partes), "-map", "[v]", "-map", "[a]",
            "-t", f"{dur:.2f}", "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", saida]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("FFmpeg falhou: " + r.stderr[-600:])


async def montar_video(roteiro, capa, grafico, saida):
    """roteiro: objeto com .gancho e .falas. Retorna True se o MP4 foi gerado."""
    os.makedirs("saida", exist_ok=True)
    garantir_fonte()
    uid = os.path.splitext(os.path.basename(saida))[0]
    mp3, ass = os.path.join("saida", f"{uid}.mp3"), os.path.join("saida", f"{uid}.ass")
    gancho = roteiro.gancho.strip()
    if not gancho.endswith((".", "?", "!")):
        gancho += "."
    texto = " ".join([gancho] + [f.strip() for f in roteiro.falas])
    palavras = await narrar(texto, mp3)
    dur_audio = await asyncio.to_thread(duracao_audio, mp3)
    if not palavras:
        palavras = distribuir_palavras(texto, dur_audio)
    gerar_ass(palavras, ass)
    dur = dur_audio + 0.7
    try:
        await asyncio.to_thread(_renderizar, capa, grafico if grafico and os.path.exists(grafico) else None,
                                mp3, ass, saida, dur)
    finally:
        for tmp in (mp3, ass):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return os.path.exists(saida)

"""Motor de edição cinematográfica em camadas para BookTok (1080x1920):
- Múltiplos clipes humanizados de assets/fundos/ com transições xfade entre cenas e brilho adaptativo
- Desfoque cinematográfico + véu translúcido para separar o fundo dos assets da frente
- 3 Atos visuais com o título do livro destacado:
  1) Selo de desconto + Título + Edição -> 2) Capa 3D + Título -> 3) Card de Preço + Gráfico
- Legendas serifadas isoladas por frase dentro da Zona Segura do TikTok"""
import asyncio
import os
import random
import re
import subprocess
import tempfile
from pathlib import Path

import edge_tts
from PIL import Image, ImageDraw, ImageFont

FFMPEG = os.getenv("FFMPEG", "ffmpeg")
FFPROBE = os.getenv("FFPROBE", "ffprobe")
VOZ_TTS = os.getenv("TTS_VOZ", "pt-BR-AntonioNeural")
VELOCIDADE_TTS = os.getenv("TTS_RATE", "+6%")
W, H = 1080, 1920
FPS = 30


def _fonte_literaria(negrito=True):
    candidatas = [
        r"C:\Windows\Fonts\georgiab.ttf" if negrito else r"C:\Windows\Fonts\georgia.ttf",
        r"C:\Windows\Fonts\palab.ttf" if negrito else r"C:\Windows\Fonts\pala.ttf",
        r"C:\Windows\Fonts\timesbd.ttf" if negrito else r"C:\Windows\Fonts\times.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    ]
    for c in candidatas:
        if os.path.exists(c):
            return c
    return None


def _nome_fonte_ass():
    return "Georgia" if os.path.exists(r"C:\Windows\Fonts\georgia.ttf") else "Times New Roman"


def _sortear_fundos_humanizados(subgenero="epico", qtd=3):
    """Sorteia até `qtd` vídeos distintos em assets/fundos/ priorizando o clima do livro."""
    pasta = Path("assets/fundos")
    if not pasta.is_dir():
        return []
    todos = [str(p) for p in pasta.glob("*.mp4")]
    if not todos:
        return []

    chave = (subgenero or "").lower().strip()
    preferidos = [v for v in todos if chave and chave in os.path.basename(v).lower()]
    restantes = [v for v in todos if v not in preferidos]

    random.shuffle(preferidos)
    random.shuffle(restantes)
    pool = preferidos + restantes

    escolhidos = []
    while len(escolhidos) < qtd:
        for item in pool:
            if len(escolhidos) < qtd:
                escolhidos.append(item)
    return escolhidos


def _quebrar_linhas_titulo(titulo, max_chars=26, max_linhas=2):
    palavras = (titulo or "").strip().split()
    linhas, atual = [], ""
    for p in palavras:
        teste = f"{atual} {p}".strip()
        if len(teste) <= max_chars:
            atual = teste
        else:
            if atual:
                linhas.append(atual)
            atual = p
            if len(linhas) == max_linhas - 1:
                break
    if atual and len(linhas) < max_linhas:
        linhas.append(atual)
    return linhas


def _criar_assets_frente(capa_path, graf_path, ato1_png, ato2_png, ato3_png, fatos=None):
    """Gera 3 camadas transparentes (RGBA 1080x1920) com o TÍTULO DO LIVRO bem legível em todos os atos:
    - Ato 1 (0s..4.5s): Selo de oferta + Título em destaque + Edição/Tags
    - Ato 2 (4.5s..10s): Moldura translúcida escura + Capa + Título + Edição
    - Ato 3 (10s..fim): Card glassmorphism com Título no topo + Mini-capa + Preço + Gráfico (livre acima de y=1220)"""
    f_tag = ImageFont.truetype(_fonte_literaria(True), 26)
    f_serif = ImageFont.truetype(_fonte_literaria(False), 27)
    f_titulo_g = ImageFont.truetype(_fonte_literaria(True), 42)
    f_titulo_m = ImageFont.truetype(_fonte_literaria(True), 32)
    f_preco = ImageFont.truetype(_fonte_literaria(True), 50)

    titulo = (fatos or {}).get("titulo", "").strip()
    edicao = (fatos or {}).get("edicao", "").strip()
    linhas_titulo = _quebrar_linhas_titulo(titulo, max_chars=26, max_linhas=2)

    # --- ATO 1: Selo de oferta + TÍTULO DO LIVRO em destaque + Pílula de Edição ---
    im1 = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d1 = ImageDraw.Draw(im1)

    y_topo = 295
    if fatos and fatos.get("desconto_pct", 0) >= 5:
        pct = round(fatos["desconto_pct"])
        tag = f"MENOR PRECO: -{pct}%" if fatos.get("novo_minimo") else f"-{pct}% ABAIXO DA MEDIA"
        bw, bh = 460, 54
        bx = (W - bw) // 2
        d1.rounded_rectangle((bx, y_topo, bx + bw, y_topo + bh), radius=27, fill=(185, 42, 52, 238))
        d1.text((W // 2, y_topo + bh // 2), tag, font=f_tag, fill=(255, 248, 235, 255), anchor="mm")
        y_topo += 86

    if linhas_titulo:
        box_h = 44 + len(linhas_titulo) * 52 + (44 if edicao else 12)
        d1.rounded_rectangle(
            (95, y_topo - 18, W - 95, y_topo + box_h),
            radius=28, fill=(14, 16, 22, 205), outline=(235, 195, 105, 130), width=2
        )
        cy_txt = y_topo + 24
        for linha in linhas_titulo:
            d1.text((W // 2, cy_txt), linha, font=f_titulo_g, fill=(248, 244, 235, 255), anchor="mm")
            cy_txt += 50
        if edicao:
            d1.text((W // 2, cy_txt + 8), edicao[:36].upper(), font=f_tag, fill=(235, 195, 105, 255), anchor="mm")

    im1.save(ato1_png)

    # --- ATO 2: Moldura translúcida escura + Capa + TÍTULO + Edição ---
    im2 = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(im2)

    capa = Image.open(capa_path).convert("RGBA")
    alvo_w = 450
    alvo_h = int(capa.height * (alvo_w / capa.width))
    capa_m = capa.resize((alvo_w, alvo_h), Image.Resampling.LANCZOS)

    pad = 28
    extra_h = 46 + len(linhas_titulo) * 38 + (32 if edicao else 0)
    mx, my = (W - alvo_w) // 2 - pad, 290 - pad
    mw_box, mh_box = alvo_w + pad * 2, alvo_h + pad * 2 + extra_h
    d2.rounded_rectangle(
        (mx, my, mx + mw_box, my + mh_box),
        radius=30, fill=(14, 16, 22, 220), outline=(235, 195, 105, 130), width=2
    )
    im2.paste(capa_m, ((W - alvo_w) // 2, 290), capa_m)

    y_leg_capa = 290 + alvo_h + 30
    for linha in linhas_titulo:
        d2.text((W // 2, y_leg_capa), linha, font=f_titulo_m, fill=(248, 244, 235, 255), anchor="mm")
        y_leg_capa += 38
    if edicao:
        d2.text((W // 2, y_leg_capa + 4), edicao[:34].upper(), font=f_tag, fill=(235, 195, 105, 255), anchor="mm")

    im2.save(ato2_png)

    # --- ATO 3: Card glassmorphism com Título no topo + Mini-capa + Preço + Gráfico ---
    im3 = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d3 = ImageDraw.Draw(im3)

    card_x, card_y, card_w, card_h = 85, 265, 910, 955
    d3.rounded_rectangle(
        (card_x, card_y, card_x + card_w, card_y + card_h),
        radius=32, fill=(14, 16, 22, 230), outline=(235, 195, 105, 135), width=2
    )

    if titulo:
        d3.text((W // 2, card_y + 38), titulo[:40], font=f_titulo_m, fill=(248, 244, 235, 255), anchor="mm")

    top_conteudo = card_y + 74
    mh = 245
    mw = int(capa.width * (mh / capa.height))
    capa_p = capa.resize((mw, mh), Image.Resampling.LANCZOS)
    im3.paste(capa_p, (card_x + 40, top_conteudo), capa_p)

    if fatos:
        tx = card_x + mw + 68
        atual = fatos.get("preco_atual", 0)
        media = fatos.get("media_30d", 0)
        pct = round(fatos.get("desconto_pct", 0))
        if pct >= 5:
            d3.rounded_rectangle((tx, top_conteudo + 4, tx + 320, top_conteudo + 46), radius=21, fill=(185, 42, 52, 240))
            d3.text((tx + 160, top_conteudo + 25), f"-{pct}% HOJE", font=f_tag, fill=(255, 248, 235, 255), anchor="mm")

        d3.text((tx, top_conteudo + 68), f"R$ {atual:.2f}".replace(".", ","), font=f_preco, fill=(235, 195, 105, 255))
        d3.text((tx, top_conteudo + 134), f"Media recente: R$ {media:.2f}".replace(".", ","),
                font=f_serif, fill=(215, 218, 225, 255))
        d3.text((tx, top_conteudo + 178), "Preco sujeito a alteracao",
                font=ImageFont.truetype(_fonte_literaria(False), 23), fill=(160, 165, 175, 255))

    if graf_path and os.path.exists(graf_path):
        graf = Image.open(graf_path).convert("RGBA")
        gw = 830
        gh = min(520, int(graf.height * (gw / graf.width)))
        graf = graf.resize((gw, gh), Image.Resampling.LANCZOS)
        gx = (W - gw) // 2
        gy = top_conteudo + 275
        im3.paste(graf, (gx, gy), graf)

    im3.save(ato3_png)


def _formatar_texto_cinematico(bloco_palavras):
    gatilhos = re.compile(
        r"^(r\$|\d+%|\d+|hoje|agora|menor|desconto|metade|bio|link|segredo|reino|inimigo|"
        r"vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento|reais)$",
        re.I,
    )
    out = []
    for p in bloco_palavras:
        limpa = re.sub(r"[^\w$%]", "", p)
        if gatilhos.match(limpa) or any(ch.isdigit() for ch in limpa):
            out.append(r"{\c&H006BC6E5&\fscx106\fscy106}" + p + r"{\c&H00EEF5F8&\fscx100\fscy100}")
        else:
            out.append(p)
    return " ".join(out)


def _gerar_ass_cinematico(blocos_tempo_texto, ass_path, modo_mudo=False):
    fonte = _nome_fonte_ass()
    tam = 62 if modo_mudo else 60
    # MarginV=390 mantém as legendas na Zona Segura logo abaixo do card (sem sobrepor gráfico nem UI do TikTok)
    margin_v = 390

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: BookTok,{fonte},{tam},&H00EEF5F8,&H006BC6E5,&HB4000000,&H80000000,-1,0,0,0,100,100,1.5,0,1,2.6,4.0,2,105,165,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    def _ts(seg):
        h = int(seg // 3600)
        m = int((seg % 3600) // 60)
        s = seg % 60
        return f"{h}:{m:02d}:{s:05.2f}"

    eventos = []
    for ini, fim, palavras in blocos_tempo_texto:
        txt = _formatar_texto_cinematico(palavras)
        eventos.append(f"Dialogue: 0,{_ts(ini)},{_ts(fim)},BookTok,,0,0,0,,{{\\fad(160,140)}}{txt}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(eventos))


async def _sintetizar_blocos_frases(frases, audio_path):
    """Sintetiza frase por frase garantindo que duas frases NUNCA se misturem na mesma legenda."""
    partes_mp3 = []
    blocos = []
    cursor = 0.0

    with tempfile.TemporaryDirectory() as tmp_tts:
        for idx, frase in enumerate(frases):
            f_limpa = frase.strip()
            if not f_limpa:
                continue
            p_mp3 = os.path.join(tmp_tts, f"p_{idx}.mp3")
            try:
                comm = edge_tts.Communicate(f_limpa, VOZ_TTS, rate=VELOCIDADE_TTS, boundary="WordBoundary")
            except TypeError:
                comm = edge_tts.Communicate(f_limpa, VOZ_TTS, rate=VELOCIDADE_TTS)

            w_timings = []
            with open(p_mp3, "wb") as f:
                async for chunk in comm.stream():
                    if chunk["type"] == "audio":
                        f.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        ini = chunk["offset"] / 10_000_000
                        dur = chunk["duration"] / 10_000_000
                        w_timings.append((ini, ini + max(dur, 0.12), chunk["text"]))

            if not os.path.exists(p_mp3) or os.path.getsize(p_mp3) == 0:
                continue

            dur_f = _duracao_audio(p_mp3)
            partes_mp3.append(p_mp3)

            if w_timings:
                for i in range(0, len(w_timings), 3):
                    sub = w_timings[i:i + 3]
                    blocos.append((cursor + sub[0][0], cursor + sub[-1][1], [x[2] for x in sub]))
            else:
                palavras = f_limpa.split()
                passo = dur_f / max(1, len(palavras))
                for i in range(0, len(palavras), 3):
                    sub = palavras[i:i + 3]
                    blocos.append((cursor + i * passo, cursor + (i + len(sub)) * passo, sub))

            cursor += dur_f

        if not partes_mp3:
            return []

        lista_txt = os.path.join(tmp_tts, "concat.txt")
        with open(lista_txt, "w", encoding="utf-8") as f:
            for p in partes_mp3:
                f.write(f"file '{p.replace(chr(92), '/')}'\n")
        subprocess.run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", lista_txt, "-c", "copy", audio_path],
                       capture_output=True, check=True)

    return blocos


def _duracao_audio(audio_path):
    out = subprocess.check_output([
        FFPROBE, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ], text=True).strip()
    return float(out)


def _escolher_trilha(subgenero="epico"):
    pasta = Path("assets/trilhas")
    if not pasta.is_dir():
        return None
    arquivos = [str(p) for p in pasta.glob("*.mp3")]
    if not arquivos:
        return None
    mapa = {"sombrio": "suspense", "lofi": "lofi", "epico": "taverna"}
    chave = mapa.get((subgenero or "").lower(), "")
    filtradas = [a for a in arquivos if chave and chave in os.path.basename(a).lower()]
    return random.choice(filtradas or arquivos)


async def montar_video(roteiro, capa_path, graf_path, saida_mp4, fatos=None, formato=None):
    formato = formato or getattr(roteiro, "formato", None) or random.choice(
        ["trailer_mudo", "atmosferico_narrado", "tropes_rapido", "radar_oferta"]
    )
    modo_mudo = (formato == "trailer_mudo")
    frases = [roteiro.gancho.strip()] + [f.strip() for f in roteiro.falas if f.strip()]
    subgenero = getattr(roteiro, "subgenero_audio", "epico")

    with tempfile.TemporaryDirectory() as tmp:
        audio_tts = os.path.join(tmp, "voz.mp3")
        ass_file = os.path.join(tmp, "legendas.ass")

        if modo_mudo:
            blocos_texto, cursor = [], 0.3
            for f in frases:
                palavras = f.split()
                dur_f = max(3.2, min(4.6, len(palavras) * 0.38))
                blocos_texto.append((cursor, cursor + dur_f - 0.15, palavras))
                cursor += dur_f
            dur_total = cursor + 0.6
            _gerar_ass_cinematico(blocos_texto, ass_file, modo_mudo=True)
        else:
            blocos_texto = await _sintetizar_blocos_frases(frases, audio_tts)
            if not blocos_texto:
                return False
            dur_total = _duracao_audio(audio_tts) + 0.5
            _gerar_ass_cinematico(blocos_texto, ass_file, modo_mudo=False)

        fundos = _sortear_fundos_humanizados(subgenero, qtd=3)
        if not fundos:
            bg_capa = os.path.join(tmp, "bg_capa.jpg")
            im_c = Image.open(capa_path).convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
            im_c.save(bg_capa, quality=90)
            fundos = [bg_capa, bg_capa, bg_capa]

        ato1_png = os.path.join(tmp, "ato1.png")
        ato2_png = os.path.join(tmp, "ato2.png")
        ato3_png = os.path.join(tmp, "ato3.png")
        _criar_assets_frente(capa_path, graf_path, ato1_png, ato2_png, ato3_png, fatos=fatos)

        # 3 clipes distintos no fundo com transição xfade suave (0.5s) e brilho adaptativo por clipe
        n_cenas = len(fundos)
        xfade_dur = 0.5
        dur_cada = (dur_total + xfade_dur * (n_cenas - 1)) / n_cenas

        inputs = []
        filtros = []
        for idx, vid in enumerate(fundos):
            is_img = vid.lower().endswith((".jpg", ".jpeg", ".png"))
            if is_img:
                inputs.extend(["-loop", "1", "-t", f"{dur_cada:.3f}", "-i", vid])
            else:
                inputs.extend(["-stream_loop", "-1", "-t", f"{dur_cada:.3f}", "-i", vid])

            nome_v = os.path.basename(vid).lower()
            brilho = -0.02 if ("escuro" in nome_v or "lampada" in nome_v or "vela" in nome_v) else -0.18
            filtros.append(
                f"[{idx}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},"
                f"gblur=sigma=3.8,eq=brightness={brilho:.2f}:saturation=0.85:contrast=1.08,setsar=1,format=yuv420p[bg{idx}]"
            )

        atual_bg = "[bg0]"
        offset = dur_cada - xfade_dur
        for idx in range(1, n_cenas):
            prox_bg = f"[xf{idx}]"
            filtros.append(
                f"{atual_bg}[bg{idx}]xfade=transition=fade:duration={xfade_dur:.2f}:offset={max(0.1, offset):.2f}{prox_bg}"
            )
            atual_bg = prox_bg
            offset += (dur_cada - xfade_dur)

        # Adiciona os 3 atos visuais da frente (Ato 1: Título/Tags -> Ato 2: Capa 3D + Título -> Ato 3: Preço + Gráfico)
        idx_o1 = n_cenas
        idx_o2 = n_cenas + 1
        idx_o3 = n_cenas + 2
        inputs.extend([
            "-loop", "1", "-t", f"{dur_total:.3f}", "-i", ato1_png,
            "-loop", "1", "-t", f"{dur_total:.3f}", "-i", ato2_png,
            "-loop", "1", "-t", f"{dur_total:.3f}", "-i", ato3_png,
        ])

        t1 = min(4.5, dur_total * 0.28)
        t2 = max(t1 + 3.5, dur_total - 7.0)
        ass_escaped = ass_file.replace("\\", "/").replace(":", "\\:")

        filtros.append(
            f"{atual_bg}noise=alls=4:allf=t+u,vignette=PI/4.0[base];"
            f"[base][{idx_o1}:v]overlay=0:0:enable='lt(t,{t1:.2f})'[v1];"
            f"[v1][{idx_o2}:v]overlay=0:0:enable='between(t,{t1:.2f},{t2:.2f})'[v2];"
            f"[v2][{idx_o3}:v]overlay=0:0:enable='gte(t,{t2:.2f})'[v3];"
            f"[v3]subtitles=filename='{ass_escaped}'[vout]"
        )

        # Mixagem de áudio
        idx_a1 = n_cenas + 3
        trilha = _escolher_trilha(subgenero)
        if not trilha:
            trilha = os.path.join(tmp, "drone_fallback.mp3")
            subprocess.run([
                FFMPEG, "-y", "-f", "lavfi", "-i",
                "aevalsrc='0.12*sin(2*PI*110*t)+0.08*sin(2*PI*164.81*t)+0.05*sin(2*PI*220*t)':s=44100:d=40",
                "-af", "lowpass=f=450,tremolo=f=0.25:d=0.35", trilha
            ], capture_output=True)

        if modo_mudo:
            inputs.extend(["-stream_loop", "-1", "-i", trilha])
            audio_mix = (
                f"[{idx_a1}:a]aformat=channel_layouts=stereo,highpass=f=80,lowpass=f=8000,"
                f"loudnorm=I=-16:TP=-1.5:LRA=8,afade=t=in:ss=0:d=1.0,"
                f"afade=t=out:st={max(0, dur_total-1.8):.2f}:d=1.8[aout]"
            )
        else:
            inputs.extend(["-i", audio_tts, "-stream_loop", "-1", "-i", trilha])
            idx_bg = idx_a1 + 1
            audio_mix = (
                f"[{idx_bg}:a]aformat=channel_layouts=stereo,highpass=f=120,lowpass=f=3500,volume=0.26,"
                f"afade=t=out:st={max(0, dur_total-1.5):.2f}:d=1.5[bg];"
                f"[{idx_a1}:a]aformat=channel_layouts=stereo,loudnorm=I=-15:TP=-1.5:LRA=7,asplit=2[sc][voz];"
                f"[bg][sc]sidechaincompress=threshold=0.03:ratio=6:attack=50:release=400:makeup=1[ducked];"
                f"[voz][ducked]amix=inputs=2:duration=first:weights=1 1[aout]"
            )

        cadeia = ";".join(filtros) + ";" + audio_mix
        os.makedirs(os.path.dirname(os.path.abspath(saida_mp4)), exist_ok=True)
        cmd = [
            FFMPEG, "-y", *inputs,
            "-filter_complex", cadeia,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-t", f"{dur_total:.3f}",
            saida_mp4,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            print("Erro FFmpeg:", res.stderr[-600:])
            return False
        return True
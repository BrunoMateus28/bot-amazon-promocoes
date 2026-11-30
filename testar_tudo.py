"""Teste das partes NOVAS do Bardo. Não toca no seu historico_precos.json nem na sua fila real.

  python testar_tudo.py                  -> tudo, menos publicar
  python testar_tudo.py --sem-coleta     -> pula a raspagem da Amazon
  python testar_tudo.py --sem-video      -> pula voz + render
  python testar_tudo.py --x-dry          -> X: abre, digita, anexa, e PARA antes de publicar
  python testar_tudo.py --tiktok-dry     -> TikTok: sobe o vídeo, escreve a legenda, e PARA antes de publicar
  python testar_tudo.py --x-real         -> X: publica de verdade (post público de teste)
  python testar_tudo.py --tiktok-real    -> TikTok: publica de verdade, só se conseguir deixar 'Somente eu'
Dica: rode primeiro sem flags, depois --x-dry e --tiktok-dry, e só então os --real."""
import argparse
import asyncio
import inspect
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

from dotenv import load_dotenv
load_dotenv()

PASTA = os.path.join("saida", "teste")
os.makedirs(PASTA, exist_ok=True)
RESULTADOS = []
CTX = {}          # dados compartilhados entre etapas (ofertas, roteiro, vídeo...)


class Pular(Exception):
    pass


def etapa(nome, fn, *args):
    print(f"\n▶ {nome}")
    t0 = time.time()
    try:
        r = asyncio.run(fn(*args)) if inspect.iscoroutinefunction(fn) else fn(*args)
        print(f"   ✅ OK ({time.time() - t0:.1f}s)" + (f" - {r}" if r else ""))
        RESULTADOS.append((nome, "OK", r or ""))
    except Pular as e:
        print(f"   ⏭️  Pulado: {e}")
        RESULTADOS.append((nome, "PULADO", str(e)))
    except AssertionError as e:
        print(f"   ❌ FALHOU: {e}")
        RESULTADOS.append((nome, "FALHOU", str(e)))
    except Exception as e:
        print(f"   ❌ ERRO: {type(e).__name__}: {e}")
        if os.getenv("TESTE_DEBUG"):
            traceback.print_exc()
        RESULTADOS.append((nome, "ERRO", f"{type(e).__name__}: {e}"))


def exigir_env(*nomes):
    faltando = [n for n in nomes if not os.getenv(n)]
    if faltando:
        raise Pular("faltam no .env: " + ", ".join(faltando))


# ======================================================================
# 1) AMBIENTE
# ======================================================================
def t_ambiente():
    problemas = []
    for mod in ("edge_tts", "playwright", "pydantic", "google.genai", "curl_cffi", "matplotlib", "PIL", "bs4"):
        try:
            __import__(mod)
        except ImportError:
            problemas.append(f"módulo ausente: {mod} (rode INSTALAR.bat)")
    for exe, env in (("ffmpeg", "FFMPEG"), ("ffprobe", "FFPROBE")):
        if not (shutil.which(os.getenv(env, exe)) or os.path.exists(os.getenv(env, ""))):
            problemas.append(f"{exe} não encontrado (winget install Gyan.FFmpeg)")
    for v in ("GEMINI_API_KEY", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_MY_CHAT_ID", "GOOGLE_SHEETS_CSV_URL"):
        if not os.getenv(v):
            problemas.append(f"variável vazia no .env: {v}")
    perfis = os.getenv("BARDO_PERFIS", r"C:\bardo_perfis")
    for rede in ("x", "tiktok"):
        p = os.path.join(perfis, rede)
        if not (os.path.isdir(p) and os.listdir(p)):
            problemas.append(f"sem sessão salva do {rede}: rode login_{rede}.bat")
    assert not problemas, "; ".join(problemas)
    return "tudo instalado e configurado"


# ======================================================================
# 2) UTIL, LINT E FILA (offline, sem gastar nada)
# ======================================================================
def t_util():
    from src.util import remover_emojis, trava
    assert remover_emojis("“Olá” — tudo bem… 🔥📚") == "“Olá” — tudo bem…", "remover_emojis comeu pontuação"
    with trava("teste_trava", 60) as a:
        with trava("teste_trava", 60) as b:
            assert a and not b, "trava não impediu segunda execução"
    return "emojis e trava ok"


def t_lint():
    from src.conteudo import lint
    assert lint("🚨🔥 IMPERDÍVEL! Mergulhe nessa jornada épica!!", []), "texto de IA passou no lint"
    assert not lint("Duna (capa dura) a R$ 89. A média dos últimos dias era R$ 112.", []), "texto bom foi barrado"
    assert lint("Duna a R$ 89. A média era R$ 112.", ["Duna a R$ 89. A média era R$ 110."]), "repetição passou"
    return "3 casos ok"


def t_fila():
    from src import fila
    orig = (fila.FILA, fila.HIST)
    d = tempfile.mkdtemp()
    fila.FILA, fila.HIST = os.path.join(d, "fila.json"), os.path.join(d, "hist.json")
    try:
        agora = time.time()
        a = fila.enfileirar("x", ["a1", "a2"], prioridade=0.1, agendar_em=agora - 5)
        b = fila.enfileirar("x", ["b"], prioridade=0.9, agendar_em=agora - 5)
        e = fila.enfileirar("x", ["e"], tipo="engajamento", prioridade=0.2, agendar_em=agora - 5)
        x = fila.enfileirar("x", ["velho"], prioridade=5, expira_h=-1, agendar_em=agora - 5)
        caps = {"oferta": 1, "engajamento": 1}
        p1 = fila.proximo("x", 6, 0, caps)
        assert p1 and p1["id"] == b["id"], "não escolheu o maior desconto"
        fila.atualizar(b["id"], status="ok", postado_em=time.strftime("%Y-%m-%dT%H:%M:%S"), postado_ts=time.time())
        assert fila.proximo("x", 6, 3600, caps) is None, "ignorou o intervalo mínimo"
        p2 = fila.proximo("x", 6, 0, caps)
        assert p2 and p2["id"] == e["id"], "teto por tipo falhou (devia pular a 2ª oferta)"
        assert any(i["status"] == "expirado" for i in fila.carregar_json(fila.FILA, [])), "item vencido não expirou"
        assert fila.contar_hoje("x", "engajamento") == 1
        return "prioridade, intervalo, teto por tipo e expiração ok"
    finally:
        fila.FILA, fila.HIST = orig


# ======================================================================
# 3) PLANILHA E COLETA
# ======================================================================
def t_planilha():
    exigir_env("GOOGLE_SHEETS_CSV_URL")
    from src.coleta import buscar_ofertas_csv
    ofertas = buscar_ofertas_csv()
    assert ofertas, "planilha vazia ou inacessível"
    CTX["ofertas"] = ofertas
    com = lambda k: sum(1 for o in ofertas if o.get(k))
    return (f"{len(ofertas)} livros | com tags: {com('tags')} | com opiniao_dono: {com('opiniao_dono')} "
            f"| com sinopse: {com('sinopse')} | com edicao: {com('edicao')}")


async def t_coleta():
    from src import coleta
    ofertas = CTX.get("ofertas")
    if not ofertas:
        raise Pular("planilha não carregou")
    coleta.POR_RODADA = 4
    amostra = ofertas[:4]

    async def rodada(asins):
        t0, vistos = time.time(), []
        async for lote in coleta.coletar_lotes(amostra, asins, {}):
            for item_lote in lote:
                it, asin, preco = item_lote[0], item_lote[1], item_lote[2]
                vistos.append((it["titulo"][:30], asin, preco))
                if asin:
                    asins[it["id"]] = asin
        return time.time() - t0, vistos

    asins = {}
    t1, v1 = await rodada(asins)
    t2, v2 = await rodada(asins)       # agora com cache de ASIN
    com_preco = sum(1 for _, _, p in v2 if p)
    for titulo, asin, preco in v2:
        print(f"     {titulo:<30} {asin} R$ {preco}")
    assert com_preco >= 1, "nenhum preço raspado (Amazon bloqueando ou seletor mudou)"
    return f"{com_preco}/{len(v2)} com preço | 1ª rodada {t1:.0f}s, 2ª (com cache de ASIN) {t2:.0f}s"


# ======================================================================
# 4) GEMINI (prompts novos + lint)
# ======================================================================
def _fatos():
    o = (CTX.get("ofertas") or [{}])[0]
    return {"titulo": o.get("titulo", "A Sombra dos Deuses"), "categoria": o.get("categoria", "fantasia"),
            "tags": o.get("tags", ""), "sinopse": o.get("sinopse", ""), "edicao": o.get("edicao", ""), "preco_atual": 41.90,
            "media_30d": 52.10, "desconto_pct": 19.6, "menor_registrado_antes": 44.90,
            "novo_minimo": True, "dias_monitorados": 12}


def t_gemini():
    exigir_env("GEMINI_API_KEY")
    from src import conteudo
    fatos, opiniao, saida = _fatos(), (CTX.get("ofertas") or [{}])[0].get("opiniao_dono", ""), []

    post = conteudo.gerar_post_oferta(fatos, opiniao, [])
    assert post, "gerar_post_oferta não passou no lint em 3 tentativas"
    print(f"     X       : {post.tweet}\n     resposta: {post.frase_resposta}")
    saida.append("oferta X")

    txt = conteudo.gerar_texto_telegram(fatos, opiniao, [])
    assert txt, "gerar_texto_telegram falhou"
    print(f"     Telegram: {txt}")
    saida.append("telegram")

    rot = conteudo.gerar_roteiro(fatos, opiniao)
    assert rot, "gerar_roteiro falhou"
    CTX["roteiro"] = rot
    fmt = getattr(rot, "formato", "desconhecido")
    audio_sub = getattr(rot, "subgenero_audio", "epico")
    print(f"     Formato : {fmt} (trilha: {audio_sub})\n     Gancho  : {rot.gancho}\n     Falas   : {' '.join(rot.falas)}\n     Legenda : {rot.legenda_tiktok}")
    saida.append(f"roteiro ({fmt})")

    for fmt_eng, dados in (("debate", []), ("espera", [{"titulo": fatos["titulo"], "preco_atual": 61.9,
                                                        "media_30d": 49.0, "alta_pct": 26}])):
        t = conteudo.gerar_engajamento(fmt_eng, dados, "fantasia, grimdark", [])
        assert t, f"gerar_engajamento({fmt_eng}) falhou"
        print(f"     {fmt_eng:<8}: {t}")
        saida.append(fmt_eng)
    return "gerou: " + ", ".join(saida)


# ======================================================================
# 5) IMAGENS E VÍDEO
# ======================================================================
def t_imagens():
    from PIL import Image
    from src.midia import baixar_capa, gerar_grafico, gerar_combo
    capa = os.path.join(PASTA, "capa.jpg")
    o = (CTX.get("ofertas") or [{}])[0]
    if not baixar_capa(o.get("imagem_url"), capa):
        Image.new("RGB", (600, 900), (90, 40, 70)).save(capa)
        print("     (sem imagem_url na planilha: usando capa fictícia)")
    vals = [{"data": f"2026-11-{d:02d}", "preco": 58 - d * 0.9 + (d % 3)} for d in range(10, 25)]
    g = os.path.join(PASTA, "grafico.png")
    gg = os.path.join(PASTA, "grafico_grande.png")
    assert gerar_grafico(vals, g, media=52) and gerar_grafico(vals, gg, media=52, grande=True), "gráfico falhou"
    assert not gerar_grafico(vals[:1], os.path.join(PASTA, "x.png")), "gráfico com 1 ponto devia recusar"
    assert gerar_combo(capa, g, os.path.join(PASTA, "combo.png")), "combo falhou"
    CTX.update(capa=capa, grafico_grande=gg)
    return "capa, gráficos e combo gerados"


async def t_video(formato_forcado=None):
    from src import conteudo, video
    rot = CTX.get("roteiro")
    if not rot:
        fmt_demo = formato_forcado or "atmosferico_narrado"
        rot = conteudo.Roteiro(
            formato=fmt_demo,
            gancho="Esse livro caiu bem abaixo da média.",
            falas=[
                "A edição é capa dura e tem história fechada.",
                "Hoje ele está saindo por quarenta e dois reais.",
                "A média dos últimos dias por aqui era cinquenta e dois.",
                "O link com desconto tá na bio antes que suba."
            ],
            subgenero_audio="epico",
            legenda_tiktok="Você já leu esse? #fantasia #booktok (link de afiliado) #ad",
            comentario_fixado="Qual o seu favorito dessa série?"
        )
    elif formato_forcado:
        rot.formato = formato_forcado

    saida = os.path.join("saida", "teste_video.mp4")
    ok = await video.montar_video(
        rot,
        CTX["capa"],
        CTX["grafico_grande"],
        saida,
        fatos=_fatos(),
        formato=getattr(rot, "formato", None),
    )
    assert ok, "vídeo não foi gerado"
    info = subprocess.run([video.FFPROBE, "-v", "error", "-show_entries", "stream=codec_type,width,height",
                           "-show_entries", "format=duration", "-of", "default=nw=1", saida],
                          capture_output=True, text=True).stdout
    assert "codec_type=audio" in info, "vídeo sem áudio"
    assert "width=1080" in info and "height=1920" in info, "resolução errada"
    dur = float(info.split("duration=")[1].split()[0])
    assert 12 <= dur <= 40, f"duração fora do esperado: {dur:.0f}s"
    CTX["video"], CTX["rot"] = os.path.abspath(saida), rot
    fmt_usado = getattr(rot, "formato", "padrao")
    modo_audio = "mudo (só trilha)" if fmt_usado == "trailer_mudo" else "narrado + ducking"
    return f"{saida} | formato: {fmt_usado} | {dur:.1f}s | 1080x1920 | {modo_audio}. ABRA E ASSISTA."


# ======================================================================
# 6) TELEGRAM (só no seu chat privado)
# ======================================================================
async def t_telegram():
    exigir_env("TELEGRAM_TOKEN", "TELEGRAM_MY_CHAT_ID")
    from src.telegram import enviar_alerta, enviar_video_telegram
    assert await enviar_alerta("Teste do Bardo: alerta funcionando."), "enviar_alerta falhou"
    msg = "mensagem simples ok"
    if CTX.get("video"):
        assert await enviar_video_telegram("Teste do Bardo: vídeo gerado.", CTX["video"]), "enviar_video falhou"
        msg = "alerta e vídeo enviados (veja o Telegram)"
    return msg


def t_mensagem_canal():
    from datetime import datetime
    from bot import montar_mensagem_telegram
    f = _fatos()
    m = montar_mensagem_telegram(f, "Texto do Bardo de exemplo.", "https://amzn.to/exemplo", datetime.now())
    print("     " + m.replace("\n", "\n     "))
    assert "link de afiliado" in m and "<b>" in m, "mensagem sem selo de afiliado ou sem negrito"
    return "formato da mensagem do canal ok (não enviei ao canal)"


# ======================================================================
# 7) PUBLICAÇÃO (X e TikTok)
# ======================================================================
async def t_publicar(rede, real):
    import poster
    modo = "REAL" if real else "dry-run"
    texto_x = ["Teste do Bardo (pode ignorar). Se isso apareceu, o poster funcionou.",
               "Segundo post da thread, onde fica o link de afiliado. (link de afiliado)"]
    if rede == "tiktok" and not CTX.get("video"):
        raise Pular("sem vídeo de teste (a etapa de vídeo precisa passar antes)")
    async with poster.async_playwright() as p:
        ctx = await poster.abrir(p, rede)
        marca = {"clicou": False}
        try:
            if rede == "x":
                r = await poster.postar_x(ctx, texto_x, CTX.get("video") if os.getenv("TESTE_X_VIDEO") else None,
                                          marca, dry=not real)
            else:
                legenda_tt = CTX["rot"].legenda_tiktok if CTX.get("rot") else "Teste do Bardo. #teste (link de afiliado) #ad"
                r = await poster.postar_tiktok(ctx, legenda_tt, CTX["video"], marca,
                                               dry=not real, privado=real)
        except poster.SessaoExpirada:
            raise AssertionError(f"sessão do {rede} expirada: rode login_{rede}.bat")
        finally:
            await ctx.close()
    if real:
        return f"{rede} publicado ({'privado' if rede == 'tiktok' else 'público'}). Confira no perfil" + \
               (" e apague o post de teste." if rede == "x" else ".")
    return f"{rede} {modo}: chegou até o botão de publicar sem erro (print em logs/)"


# ======================================================================
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sem-coleta", action="store_true")
    ap.add_argument("--sem-video", action="store_true")
    ap.add_argument("--sem-gemini", action="store_true")
    ap.add_argument("--formato", choices=["trailer_mudo", "atmosferico_narrado", "tropes_rapido", "radar_oferta"],
                    help="Força um formato específico de vídeo no teste")
    ap.add_argument("--x-dry", action="store_true")
    ap.add_argument("--x-real", action="store_true")
    ap.add_argument("--tiktok-dry", action="store_true")
    ap.add_argument("--tiktok-real", action="store_true")
    a = ap.parse_args()
    so_publicar = (a.x_dry or a.x_real or a.tiktok_dry or a.tiktok_real)

    etapa("1. Ambiente (módulos, FFmpeg, .env, sessões)", t_ambiente)
    etapa("2. Util (emojis e trava)", t_util)
    etapa("3. Lint dos textos", t_lint)
    etapa("4. Fila (prioridade, intervalo, tetos, expiração)", t_fila)
    etapa("5. Planilha (colunas novas)", t_planilha)
    if not a.sem_coleta:
        etapa("6. Coleta assíncrona com cache de ASIN", t_coleta)
    if not a.sem_gemini:
        etapa("7. Gemini: prompts novos + lint", t_gemini)
    etapa("8. Capa, gráfico e combo", t_imagens)
    if not a.sem_video:
        etapa("9. Vídeo (voz + legendas + FFmpeg)", t_video, a.formato)
    etapa("10. Mensagem do canal", t_mensagem_canal)
    etapa("11. Telegram privado (alerta + vídeo)", t_telegram)

    if a.x_dry:
        etapa("12a. X em dry-run (não publica)", t_publicar, "x", False)
    if a.tiktok_dry:
        etapa("12b. TikTok em dry-run (não publica)", t_publicar, "tiktok", False)
    if a.x_real:
        etapa("13a. X PUBLICANDO DE VERDADE", t_publicar, "x", True)
    if a.tiktok_real:
        etapa("13b. TikTok PUBLICANDO (Somente eu)", t_publicar, "tiktok", True)
    if not so_publicar:
        print("\n(Publicação não testada. Use --x-dry e --tiktok-dry.)")

    print("\n" + "=" * 60 + "\nRESUMO\n" + "=" * 60)
    icones = {"OK": "✅", "PULADO": "⏭️ ", "FALHOU": "❌", "ERRO": "❌"}
    for nome, st, det in RESULTADOS:
        print(f"{icones[st]} {nome}" + (f"\n     {det}" if st != "OK" else ""))
    falhas = sum(1 for _, st, _ in RESULTADOS if st in ("FALHOU", "ERRO"))
    print(f"\n{len(RESULTADOS) - falhas} ok/pulados, {falhas} com problema.")
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
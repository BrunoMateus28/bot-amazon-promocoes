"""Worker de postagem sem API (X e TikTok) via Chrome real com sessão persistente.
Rode na SUA máquina (IP residencial), nunca no GitHub Actions.

  python poster.py                 -> processa a fila (agendador, a cada 10 min)
  python poster.py --login x       -> login manual uma vez (X)
  python poster.py --login tiktok  -> login manual uma vez (TikTok)

Pausa total: crie um arquivo chamado PAUSE na pasta do projeto.
Atenção: automação por navegador viola os termos de X e TikTok. Use com volume baixo."""
import asyncio
import os
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

from playwright.async_api import async_playwright

from src import fila
from src.telegram import enviar_alerta
from src.util import trava

_TIKTOK_PROIB_RE = re.compile(r"r\$|radar_oferta|promo[cç][aã]o|desconto|afiliado|amzn\.to", re.I)


def _tiktok_permitido(tipo_item: str, textos) -> bool:
    tipo_norm = str(tipo_item or "").strip().lower()
    texto_junto = " ".join(str(t or "") for t in (textos or []))
    if tipo_norm != "editorial" or _TIKTOK_PROIB_RE.search(texto_junto):
        print(f"[poster] Bloqueado no TikTok (apenas editorial): tipo={tipo_item!r}")
        return False
    return True


PERFIS = Path(os.getenv("BARDO_PERFIS", r"C:\bardo_perfis"))
JANELA_INI = int(os.getenv("JANELA_INI", "8"))
JANELA_FIM = int(os.getenv("JANELA_FIM", "22"))
MARCAR_IA_TIKTOK = os.getenv("TIKTOK_MARCAR_IA", "1") == "1"
MARCAR_PROMO_TIKTOK = os.getenv("TIKTOK_MARCAR_PROMO", "0") == "1"

LIMITES = {
    "x": {"dia": int(os.getenv("X_POR_DIA", "6")), "gap": int(os.getenv("X_GAP_MIN", "75")) * 60,
          "tipos": {"oferta": 0,
                    "engajamento": int(os.getenv("X_ENGAJ_DIA", "4")),
                    "editorial": int(os.getenv("X_EDITORIAL_DIA", "4"))}},
    "tiktok": {"dia": int(os.getenv("TIKTOK_POR_DIA", "2")), "gap": int(os.getenv("TIKTOK_GAP_MIN", "240")) * 60,
               "tipos": {"oferta": 0,
                         "engajamento": int(os.getenv("TIKTOK_POR_DIA", "2")),
                         "editorial": int(os.getenv("TIKTOK_POR_DIA", "2"))}},
}

URL_BLOQUEIO = re.compile(r"login|i/flow|logout|challenge|captcha|account/access|suspended|locked", re.I)


class SessaoExpirada(Exception):
    pass


# ----------------------------------------------------------------------
# Comportamento humano
# ----------------------------------------------------------------------
async def pausa(a=0.5, b=1.6):
    await asyncio.sleep(random.uniform(a, b))


async def digitar(page, loc, texto):
    await loc.click()
    for ch in texto:
        await page.keyboard.type(ch, delay=random.randint(35, 140))
        if ch in ".,!?" and random.random() < 0.4:
            await asyncio.sleep(random.uniform(0.2, 0.8))


async def mexer_mouse(page, n=3):
    for _ in range(n):
        await page.mouse.move(random.randint(200, 1100), random.randint(150, 700),
                              steps=random.randint(12, 30))
        await pausa(0.2, 0.7)


async def olhar_feed(page, seg=(15, 40)):
    fim = time.time() + random.uniform(*seg)
    while time.time() < fim:
        await page.mouse.wheel(0, random.randint(250, 700))
        await pausa(1.5, 4.5)


async def esperar_habilitado(loc, timeout_s):
    fim = time.time() + timeout_s
    while time.time() < fim:
        try:
            if await loc.is_enabled():
                return
        except Exception:
            pass
        await asyncio.sleep(2)
    raise TimeoutError("botão não habilitou a tempo")


# ----------------------------------------------------------------------
# Navegador
# ----------------------------------------------------------------------
async def abrir(p, nome, minimizado=True):
    pasta = PERFIS / nome
    pasta.mkdir(parents=True, exist_ok=True)

    caminhos_chrome = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    chrome_exe = next((c for c in caminhos_chrome if os.path.exists(c)), None)

    args = ["--disable-blink-features=AutomationControlled"]
    if minimizado:
        args.append("--start-minimized")

    kw = dict(
        user_data_dir=str(pasta),
        headless=False,
        viewport={"width": 1366, "height": 850},
        locale="pt-BR",
        timezone_id="America/Sao_Paulo",
        ignore_default_args=["--enable-automation"],
        args=args,
        executable_path=chrome_exe,
    )

    return await p.chromium.launch_persistent_context(**kw)


async def pagina(ctx):
    return ctx.pages[0] if ctx.pages else await ctx.new_page()


# ----------------------------------------------------------------------
# X
# ----------------------------------------------------------------------
async def _esperar_pos_post_x(page, modal, caixa):
    """Confirma que o envio avançou sem depender apenas de `detached` da textarea."""
    prazo = time.time() + 45
    while time.time() < prazo:
        try:
            if await modal.count() == 0 or not await modal.first.is_visible():
                return
        except Exception:
            return

        try:
            if await caixa.count() == 0:
                return
            is_ro = await caixa.first.get_attribute("readonly")
            aria_dis = await caixa.first.get_attribute("aria-disabled")
            if is_ro is not None or aria_dis == "true":
                await asyncio.sleep(2)
                return
        except Exception:
            pass

        await asyncio.sleep(1)

    raise TimeoutError("compositor do X não fechou nem confirmou envio a tempo")


async def postar_x(ctx, textos, video, marca, dry=False):
    page = await pagina(ctx)
    await page.goto("https://x.com/home", wait_until="domcontentloaded")
    await pausa(3, 6)
    if URL_BLOQUEIO.search(page.url):
        raise SessaoExpirada("x")
    await olhar_feed(page, (8, 25))

    btn_abrir = page.locator('[data-testid="SideNav_NewTweet_Button"]')
    if await btn_abrir.count() > 0:
        await btn_abrir.first.click()
    else:
        await page.goto("https://x.com/compose/post", wait_until="domcontentloaded")
    await pausa(1.5, 3)

    modal = page.locator('[data-slot="xds-modal-scroller"], div[role="dialog"]').last
    await modal.wait_for(state="visible", timeout=25000)

    formularios = modal.locator("form")
    form1 = formularios.first
    await form1.wait_for(state="visible", timeout=25000)

    caixa1 = form1.locator(
        'textarea[placeholder="O que está acontecendo?"], '
        'textarea[aria-label="O que está acontecendo?"], '
        '[data-testid="tweetTextarea_0"], '
        'div[contenteditable="true"], '
        'div[role="textbox"]'
    ).first
    await caixa1.wait_for(state="visible", timeout=25000)

    await mexer_mouse(page, 2)
    await digitar(page, caixa1, textos[0])

    if video and os.path.exists(video):
        await form1.locator('[data-media-upload-dropzone] input[type="file"], input[type="file"]').last.set_input_files(video)
        await pausa(3, 6)

    if len(textos) > 1:  # thread: o 2º post leva o link de afiliado
        await pausa(1, 2.5)
        btn_thread = form1.locator(
            'button[aria-label="Adicionar outro post"], '
            '[data-testid="addButton"], '
            'button[aria-label*="Adicionar"]'
        ).last
        await btn_thread.click()

        form2 = formularios.nth(1)
        await form2.wait_for(state="visible", timeout=15000)

        caixa2 = form2.locator(
            'textarea[placeholder="O que está acontecendo?"], '
            'textarea[aria-label="O que está acontecendo?"], '
            '[data-testid^="tweetTextarea_"], '
            'div[contenteditable="true"], '
            'div[role="textbox"]'
        ).first
        await caixa2.wait_for(state="visible", timeout=15000)
        await caixa2.click()
        await pausa(0.3, 0.7)
        await digitar(page, caixa2, textos[1])

    await pausa(1.5, 4)
    botao = modal.locator('[data-testid="tweetButton"], button[data-slot="xds-button"]').filter(
        has_text=re.compile(r"^Postar( tudo)?$", re.I)
    ).last
    await botao.wait_for(timeout=15000)

    timeout_habilitar = 20 if dry else 120
    await esperar_habilitado(botao, timeout_habilitar)

    if dry:  # teste: tudo pronto, mas NÃO publica
        await _print_dry(page, "x")
        return "dry"

    await botao.click()
    marca["clicou"] = True
    await _esperar_pos_post_x(page, modal, caixa1)


# ----------------------------------------------------------------------
# TikTok
# ----------------------------------------------------------------------
async def _ligar_switch_por_texto(page, padrao):
    """Melhor esforço: liga o switch ao lado de um rótulo (varia com o idioma da conta)."""
    try:
        rotulo = page.get_by_text(re.compile(padrao, re.I)).first
        if await rotulo.count() == 0:
            print(f"   ⚠️ Opção não encontrada: {padrao}")
            return
        sw = rotulo.locator("xpath=ancestor::div[.//input[@type='checkbox'] or .//*[@role='switch']][1]") \
                   .locator("input[type='checkbox'], [role='switch']").first
        if not await sw.is_checked():
            try:
                await sw.click(force=True)
            except Exception:
                await sw.evaluate("el => el.click()")
        await pausa(0.8, 1.6)
    except Exception as e:
        print(f"   ⚠️ Não consegui marcar '{padrao}': {e}")


async def _print_dry(page, nome):
    os.makedirs("logs", exist_ok=True)
    caminho = f"logs/dry_{nome}_{int(time.time())}.png"
    await page.screenshot(path=caminho)
    print(f"   📸 Print do teste (sem publicar): {caminho}")


async def _definir_privado(page):
    """Melhor esforço: troca a visibilidade para 'Somente eu'. Levanta erro se não conseguir."""
    somente_eu = re.compile(r"^(Somente eu|Only me|Privado|Private)$", re.I)
    try:
        atual = page.get_by_text(re.compile(r"^(Todos|Everyone|Público|Public)$", re.I)).first
        await atual.click()
        await pausa(0.6, 1.2)
        await page.get_by_text(somente_eu).first.click()
        await pausa(0.6, 1.2)
    except Exception as e:
        raise RuntimeError(f"não consegui deixar o vídeo como 'Somente eu': {e}")


async def postar_tiktok(ctx, legenda, video, marca, dry=False, privado=False):
    if not video or not os.path.exists(video):
        raise FileNotFoundError(f"vídeo não encontrado: {video}")
    page = await pagina(ctx)
    await page.goto("https://www.tiktok.com/", wait_until="domcontentloaded")
    await pausa(3, 6)
    await olhar_feed(page, (15, 35))

    await page.goto("https://www.tiktok.com/tiktokstudio/upload", wait_until="domcontentloaded")
    await pausa(3, 6)
    if URL_BLOQUEIO.search(page.url) or await page.locator("[id*='captcha']").count() > 0:
        raise SessaoExpirada("tiktok")

    await page.locator('input[type="file"]').first.set_input_files(video)
    editor = page.locator('div[contenteditable="true"]').first
    await editor.wait_for(timeout=90000)
    await page.evaluate("document.getElementById('react-joyride-portal')?.remove()")
    await editor.click()
    await page.keyboard.press("Control+A")
    await page.keyboard.press("Delete")
    await digitar(page, editor, legenda.rstrip() + " ")

    if MARCAR_IA_TIKTOK or MARCAR_PROMO_TIKTOK:
        mais = page.get_by_text(re.compile(r"Mostrar mais|Show more", re.I)).first
        if await mais.count() > 0:
            try:
                await mais.click()
                await pausa(0.8, 1.5)
            except Exception:
                pass
        if MARCAR_IA_TIKTOK:
            await _ligar_switch_por_texto(page, r"Conteúdo gerado por IA|AI-generated content")
        if MARCAR_PROMO_TIKTOK:
            await _ligar_switch_por_texto(page, r"Divulgar conteúdo do post|Disclose post content")

    if privado:  # teste: só publica se conseguir deixar 'Somente eu'
        await _definir_privado(page)

    botao = page.locator('button[data-e2e="post_video_button"]')
    if await botao.count() == 0:
        botao = page.get_by_role("button", name=re.compile(r"^(Postar|Publicar|Post)$", re.I)).last
    await botao.wait_for(timeout=60000)
    await esperar_habilitado(botao, 300)  # espera o upload/processamento terminar
    if dry:  # teste: upload e legenda prontos, mas NÃO publica
        await _print_dry(page, "tiktok")
        return "dry"
    await pausa(2, 5)
    await botao.click()
    marca["clicou"] = True

    for _ in range(8):  # modal "Postar agora" (verificação de direitos autorais etc.)
        await asyncio.sleep(1)
        confirmar = page.get_by_role("button", name=re.compile(r"Postar agora|Post now|Publicar agora", re.I))
        if await confirmar.count() > 0 and await confirmar.first.is_visible():
            await confirmar.first.click()
            break
    await page.wait_for_url(re.compile(r"tiktokstudio/content|creator-center/content|/manage"), timeout=150000)


# ----------------------------------------------------------------------
# Execução
# ----------------------------------------------------------------------
async def _screenshot(ctx):
    try:
        os.makedirs("logs", exist_ok=True)
        caminho = f"logs/erro_{int(time.time())}.png"
        await (await pagina(ctx)).screenshot(path=caminho)
        return caminho
    except Exception:
        return None


async def executar(plat, item):
    marca = {"clicou": False}
    async with async_playwright() as p:
        ctx = await abrir(p, plat)
        try:
            if plat == "x":
                await postar_x(ctx, item["textos"], item.get("video"), marca)
            else:
                if not _tiktok_permitido(item.get("tipo"), item.get("textos")):
                    fila.atualizar(item["id"], status="bloqueado")
                    return
                await postar_tiktok(ctx, item["textos"][0], item["video"], marca)
            fila.atualizar(item["id"], status="ok", postado_em=datetime.now().isoformat(timespec="seconds"),
                           postado_ts=time.time())
            print(f"✅ Postado no {plat}: {item['textos'][0][:60]}")
        except SessaoExpirada as e:
            shot = await _screenshot(ctx)
            Path("PAUSE").write_text(f"sessão/verificação em {e}. Faça login de novo e apague este arquivo.")
            await enviar_alerta(f"Poster pausado: sessão ou verificação pendente no {plat}. "
                                f"Rode o login e apague o arquivo PAUSE.", shot)
        except Exception as e:
            shot = await _screenshot(ctx)
            if marca["clicou"]:
                # clicou em publicar mas não confirmou: NÃO tenta de novo (evita post duplicado)
                fila.atualizar(item["id"], status="incerto", erro=str(e)[:300],
                               postado_em=datetime.now().isoformat(timespec="seconds"), postado_ts=time.time())
                await enviar_alerta(f"Post no {plat} em estado incerto (verifique manualmente): {e}", shot)
            else:
                tent = item.get("tentativas", 0) + 1
                if tent >= 3:
                    fila.atualizar(item["id"], status="falhou", tentativas=tent, erro=str(e)[:300])
                    await enviar_alerta(f"Post no {plat} falhou 3 vezes: {e}", shot)
                else:
                    fila.atualizar(item["id"], tentativas=tent, erro=str(e)[:300],
                                   agendar_ts=time.time() + 3600 * tent)
                print(f"❌ Falha no {plat} (tentativa {tent}): {e}")
        finally:
            await ctx.close()


async def worker():
    if Path("PAUSE").exists():
        print("PAUSE ativo. Nada a fazer.")
        return
    if not (JANELA_INI <= datetime.now().hour < JANELA_FIM):
        return
    with trava("bardo_poster", 40 * 60) as livre:
        if not livre:
            return
        for plat in ("tiktok", "x"):
            L = LIMITES[plat]
            item = fila.proximo(plat, L["dia"], L["gap"], L["tipos"])
            if not item:
                continue
            await asyncio.sleep(random.uniform(5, 120))  # jitter: nunca no minuto cheio
            await executar(plat, item)
            if Path("PAUSE").exists():
                break
            await asyncio.sleep(random.uniform(20, 60))


async def login(nome):
    urls = {"x": "https://x.com/", "tiktok": "https://www.tiktok.com/"}
    async with async_playwright() as p:
        ctx = await abrir(p, nome, minimizado=False)
        pg = await pagina(ctx)
        await pg.goto(urls[nome])
        input("Faça login, resolva o 2FA/captcha e aperte ENTER aqui para salvar a sessão... ")
        await ctx.close()


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--login" and sys.argv[2] in ("x", "tiktok"):
        asyncio.run(login(sys.argv[2]))
    else:
        asyncio.run(worker())
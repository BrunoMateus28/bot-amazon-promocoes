"""Capa, gráfico de preço e banner combinado."""
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
from curl_cffi import requests
from PIL import Image

FONTE = os.path.join("assets", "Montserrat-Bold.ttf")


def garantir_fonte():
    if os.path.exists(FONTE):
        return True
    try:
        os.makedirs("assets", exist_ok=True)
        r = requests.get("https://github.com/JulietaUla/Montserrat/raw/master/fonts/ttf/Montserrat-Bold.ttf",
                         impersonate="chrome", timeout=20)
        if r.status_code == 200 and r.content:
            with open(FONTE, "wb") as f:
                f.write(r.content)
            return True
    except Exception:
        pass
    return False


def baixar_capa(url, caminho):
    if os.path.exists(caminho) and os.path.getsize(caminho) > 1000:
        return True
    if not url:
        return False
    try:
        r = requests.get(url, impersonate="chrome", timeout=15)
        if r.status_code == 200 and r.content:
            with open(caminho, "wb") as f:
                f.write(r.content)
            return True
    except Exception:
        pass
    return False


def gerar_grafico(valores, caminho, media=None, grande=False):
    """Retorna False se não houver pelo menos 2 pontos."""
    vals = sorted(valores, key=lambda v: v["data"])
    if len(vals) < 2:
        return False
    try:
        plt.style.use("dark_background")
        fig, ax = plt.subplots(figsize=(9, 6) if grande else (9, 4.5))
        fig.patch.set_facecolor("#1d1d1d")
        ax.set_facecolor("#1d1d1d")
        fs = 18 if grande else 11
        xs = list(range(len(vals)))
        ys = [v["preco"] for v in vals]
        ax.plot(xs, ys, color="#FFB300", marker="o", linewidth=3.2 if grande else 2)
        if media:
            ax.axhline(media, color="#8a8a8a", linestyle="--", linewidth=1.3)
            ax.text(0, media, "  média", color="#b0b0b0", fontsize=fs - 3, va="bottom")
        passo = max(1, len(xs) // 5)
        ax.set_xticks(xs[::passo])
        ax.set_xticklabels([f"{vals[i]['data'][8:10]}/{vals[i]['data'][5:7]}" for i in xs[::passo]],
                           fontsize=fs - 2)
        ax.tick_params(axis="y", labelsize=fs - 2)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda y, _: f"R$ {y:.0f}"))
        ax.set_title("Preço nos últimos dias", fontsize=fs + 2, color="#eeeeee", pad=12)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        fig.tight_layout()
        fig.savefig(caminho, facecolor=fig.get_facecolor(), dpi=120)
        plt.close(fig)
        return True
    except Exception as e:
        print(f"Erro ao gerar gráfico: {e}")
        plt.close("all")
        return False


def gerar_combo(caminho_capa, caminho_grafico, caminho_saida):
    """Capa + gráfico lado a lado. Se faltar um, devolve o que existir."""
    tem_capa = caminho_capa and os.path.exists(caminho_capa)
    tem_graf = caminho_grafico and os.path.exists(caminho_grafico)
    if tem_capa and tem_graf:
        try:
            g = Image.open(caminho_grafico).convert("RGB")
            c = Image.open(caminho_capa).convert("RGB")
            alvo = g.height
            c = c.resize((int(alvo * c.width / c.height), alvo), Image.Resampling.LANCZOS)
            out = Image.new("RGB", (g.width + c.width, alvo), (29, 29, 29))
            out.paste(c, (0, 0))
            out.paste(g, (c.width, 0))
            out.save(caminho_saida)
            return caminho_saida
        except Exception as e:
            print(f"Erro ao combinar imagens: {e}")
    if tem_graf:
        return caminho_grafico
    if tem_capa:
        return caminho_capa
    return None

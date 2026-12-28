"""Prompts, persona do Bardo, chamadas ao Gemini e validação (lint) dos textos."""
import difflib
import json
import os
import random
import re
import time

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")

# ======================================================================
# PERSONA
# ======================================================================
SYSTEM_BARDO = """
Você escreve como o Bardo, personagem narrador de um perfil de livros de fantasia em promoção.
Tom: narrador de taverna. Seco, bem-humorado, meio cínico com preço, apaixonado por fantasia de verdade.

O Bardo é um personagem e não finge ser humano. Ele só sabe o que está nos FATOS: categoria, tags,
sinopse (se houver), edição, histórico de preço. Nunca diz "li", "chorei", "devorei" ou
"recomendo de coração", a menos que o campo OPINIAO_DONO traga isso escrito. Nesse caso, use a
opinião como está, sem inflar.

Regra de ouro: se você não tem CERTEZA do enredo, dos personagens ou do autor, não descreva a história.
Fale do preço, da edição, do formato e do tipo de leitor. Inventar enredo é pior que ficar genérico.

Voz:
- Português brasileiro falado. Frases curtas misturadas com médias. "Tá", "pra" com moderação.
- Comece pelo fato mais interessante. Nunca por saudação, "atenção" ou "olha só".
- Específico vence elogio: "capa dura, 900 páginas, R$ 58" vence "edição incrível". Mas só use números que estejam nos FATOS.
- No máximo 1 emoji por texto, só se substituir uma palavra. Nenhum emoji de alerta.
- Humor vem de observação (pilha de livros, preço que sobe quando você decide), nunca de piada pronta.
- Pare quando a ideia acabar. Sem fecho motivacional.
- Nunca invente preço, estoque, nota, número de páginas ou enredo que não esteja nos FATOS.
Palavras que o Bardo não usa: imperdível, incrível, sensacional, mergulhe, jornada, prepare-se,
não perca, corra, aproveite, confira, vale cada centavo, você vai amar, obra-prima, cativante, envolvente.
""".strip()

ANGULOS = ["preco_vs_media", "formato_edicao", "para_quem_curte", "serie_contexto", "pergunta_aberta"]
FORMATOS_ROTEIRO = ["trailer_mudo", "atmosferico_narrado", "tropes_rapido", "radar_oferta", "vibe_microtrailer", "gancho_dialogo", "curiosidade_bastidores", "duelo_escolha", "lista_sensacao"]

P_OFERTA_X = """
FATOS: {fatos}
OPINIAO_DONO: {opiniao}
ANGULO DESTE POST: {angulo}
POSTS RECENTES (não repita abertura nem estrutura):
{recentes}

Ângulos:
- preco_vs_media: o post gira em torno de quanto o preço está da média dos últimos dias.
- formato_edicao: gira em torno da edição/formato (capa dura, box, bolso) e se o preço faz sentido para ela.
- para_quem_curte: diga para qual tipo de leitor serve, usando categoria e tags.
- serie_contexto: se for parte de uma série e você tiver certeza, situe o volume. Se não tiver, use preco_vs_media.
- pergunta_aberta: faça uma pergunta real aos leitores sobre o livro ou a série e use o preço como contexto.

Escreva:
1) "tweet": até 230 caracteres, SEM link e SEM hashtag. Conduza pelo ANGULO.
2) "frase_resposta": frase curta (até 90 caracteres) que vem antes do link, no tom do Bardo. NÃO coloque o link.

Exemplo ruim: "🚨🔥 IMPERDÍVEL! Mergulhe nessa jornada épica! Corra e aproveite! 📚"
Exemplo bom (só ilustra o tom; use os números reais dos FATOS):
"Duna (capa dura) a R$ 89. A média dos últimos 30 dias que registrei foi R$ 112. Não é o menor, mas é o melhor em semanas."
""".strip()

P_ROTEIRO = """
FATOS: {fatos}
OPINIAO_DONO: {opiniao}
FORMATO DO VÍDEO: {formato}

Crie o roteiro de um micro-trailer de TikTok (18 a 24 segundos) para este livro.
REGRA DE OURO: Só cite tropes, elementos ou clima que estejam comprovados nos FATOS (sinopse, tags, categoria, edição). Nunca invente enredo.

Formatos:
- trailer_mudo: vídeo SEM narração (só texto cinematográfico na tela + música). Gancho sensorial ou de identificação (0-3s), 3 frases curtas de atmosfera/tropes na tela, revelação do preço atual vs média e CTA para o link na bio.
- atmosferico_narrado: micro-trailer narrado pelo Bardo. Gancho intrigante, 3 frases curtas situando edição/clima e a queda de preço frente à média, fechando com CTA.
- tropes_rapido: ritmo rápido destacando 3 características/tags reais do livro antes de revelar o preço de momento e o link na bio.
- radar_oferta: direto ao ponto na queda de preço frente à média dos últimos dias, edição e CTA para o link na bio.

Campos obrigatórios:
- "formato": devolva exatamente "{formato}".
- "gancho": até 8 palavras. Impacto imediato para os primeiros 3 segundos. Sem preço no formato trailer_mudo.
- "falas": lista de 4 a 5 frases curtas (8 a 13 palavras cada). No formato "trailer_mudo", são os textos que aparecem na tela; nos outros, são as falas do Bardo. A última frase DEVE indicar onde achar o link (ex: "O link tá na bio antes que suba"). Nunca crave o preço como eterno.
- "subgenero_audio": escolha UMA palavra entre: "epico", "sombrio", "lofi".
- "legenda_tiktok": até 170 caracteres, com 1 pergunta real, no máximo 3 hashtags e obrigatoriamente "(link de afiliado) #ad".
- "comentario_fixado": uma pergunta de leitor sem link.

Proibido: termos de vendedor ("corra", "imperdível", "aproveite", "compre agora", "garanta já"), parênteses, siglas e emojis nas falas.
""".strip()

P_TELEGRAM = """
FATOS: {fatos}
OPINIAO_DONO: {opiniao}
POSTS RECENTES (não repita abertura nem estrutura):
{recentes}

Escreva "texto": 2 a 3 frases (até 280 caracteres) para um canal de ofertas de livros.
Uma frase de contexto sobre o livro (edição, tipo de leitor ou premissa, só se tiver certeza) e uma
sobre o preço em relação à média. NÃO repita os números exatos de preço (eles aparecem em outra linha).
Sem link, sem hashtag, sem emoji, sem spoiler.
""".strip()

P_ENGAJAMENTO = """
FORMATO: {formato}
DADOS: {dados}
TEMAS DO CATÁLOGO: {tags}
POSTS RECENTES (não repita tema, abertura nem estrutura):
{recentes}

Escreva "texto": 1 post para o X (até {limite} caracteres), sem link, sem oferta e sem hashtag.
Formatos:
- debate: opinião forte e defensável sobre leitura de fantasia, que dê vontade de discordar.
- relatable: observação sobre o hábito de comprar e acumular livros.
- utilidade: 1 dica prática e verdadeira para comprar livro mais barato (edição, histórico de preço, formato).
- pergunta: duas opções concretas e comparáveis; o leitor responde com uma palavra.
- espera: use DADOS (livros cujo preço subiu acima da média) para dizer que NÃO vale comprar agora. Cite 1 título e o percentual.
- retrospectiva: use DADOS (maiores quedas da semana) e liste até 3 títulos com o percentual, em linhas curtas.
""".strip()


# ======================================================================
# SCHEMAS
# ======================================================================
class PostOferta(BaseModel):
    tweet: str
    frase_resposta: str


class Roteiro(BaseModel):
    formato: str
    gancho: str
    falas: list[str]
    subgenero_audio: str
    legenda_tiktok: str
    comentario_fixado: str
    consultas_visuais: list[str] = Field(default_factory=list)


class TextoCurto(BaseModel):
    texto: str


# ======================================================================
# CHAMADA AO GEMINI + LINT
# ======================================================================
_client = None


def _cliente():
    global _client
    if _client is None:
        chave = os.getenv("GEMINI_API_KEY")
        if not chave:
            return None
        _client = genai.Client(api_key=chave, http_options=types.HttpOptions(
            timeout=int(os.getenv("GEMINI_TIMEOUT_S", "45")) * 1000))
    return _client


MODELOS_RESERVA = [m.strip() for m in os.getenv("GEMINI_MODELOS_RESERVA", "gemini-3.5-flash-lite,gemini-4-hydrogen").split(",")
                   if m.strip()]
TRANSITORIO = ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "overloaded", "high demand",
               "500", "INTERNAL", "DEADLINE", "timed out", "timeout")


def gerar_json(prompt, schema, system, temperatura=1.0, prazo_s=90, modelo=None):
    """Gemini com timeout e failover rápido: se um modelo está sobrecarregado (503/429), passa
    na hora para o próximo da lista em vez de insistir nele. Respeita um prazo total em segundos."""
    c = _cliente()
    if c is None:
        raise RuntimeError("GEMINI_API_KEY ausente")
    ordem = []
    for m in [modelo or MODEL, MODEL] + MODELOS_RESERVA:
        if m and m not in ordem:
            ordem.append(m)
    inexistentes, ultimo, inicio = set(), None, time.time()
    for rodada in range(3):
        for m in ordem:
            if m in inexistentes:
                continue
            if time.time() - inicio > prazo_s:
                raise TimeoutError(f"Gemini indisponível (prazo de {prazo_s}s esgotado): {ultimo}")
            try:
                r = c.models.generate_content(
                    model=m, contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system, temperature=temperatura,
                        response_mime_type="application/json", response_schema=schema))
                if getattr(r, "parsed", None) is not None:
                    return r.parsed
                bruto = re.sub(r"^```(?:json)?|```$", "", (r.text or "").strip(), flags=re.M).strip()
                return schema.model_validate_json(bruto)
            except Exception as e:
                ultimo = e
                msg = str(e)
                if "404" in msg or "NOT_FOUND" in msg:
                    inexistentes.add(m)
                    print(f"  ⚠️ Modelo '{m}' não existe mais. Ajuste no .env.", flush=True)
                    continue
                if any(t in msg for t in TRANSITORIO):
                    print(f"  ⏳ {m} ocupado. Tentando o próximo modelo...", flush=True)
                    continue
                raise
        if len(inexistentes) == len(ordem):
            break
        espera = 3 * (rodada + 1) + random.uniform(0, 2)
        print(f"  ⏳ Todos os modelos ocupados. Nova rodada em {espera:.0f}s...", flush=True)
        time.sleep(espera)
    raise ultimo


def chamar(prompt, schema, temperatura=1.0):
    return gerar_json(prompt, schema, SYSTEM_BARDO, temperatura)


PROIBIDAS = re.compile(
    r"imperd[ií]vel|incr[ií]vel|sensacional|mergulh|jornada|prepare-se|n[aã]o perca|\bcorra\b|"
    r"aproveite|confira|vale cada centavo|voc[eê] vai amar|obra-prima|cativante|envolvente|"
    r"de tirar o f[oô]lego", re.I)
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]")
VENDA_GANCHO = re.compile(r"\b(compre|comprar|link|bio|corra|garanta|estoque|oferta|promo[cç][aã]o|"
                          r"[uú]ltima chance|imperd[ií]vel)\b", re.I)
VENDA_FALAS = re.compile(r"\b(compre|comprar|corra|garanta|estoque|[uú]ltima chance|imperd[ií]vel|aproveite)\b", re.I)
CTA_FALAS = re.compile(r"\b(bio|perfil|coment[ae]|canal|link)\b", re.I)


def lint(texto, recentes, max_chars=240, permitir_hashtag=False):
    erros = []
    if not texto or not texto.strip():
        return ["texto vazio"]
    if len(texto) > max_chars:
        erros.append(f"passou de {max_chars} caracteres")
    if len(EMOJI.findall(texto)) > 1:
        erros.append("emoji demais (máx. 1)")
    if texto.count("!") > 1:
        erros.append("exclamações demais")
    m = PROIBIDAS.search(texto)
    if m:
        erros.append(f"termo proibido: {m.group(0)}")
    if not permitir_hashtag and re.search(r"#\w", texto):
        erros.append("sem hashtags neste texto")
    for r in recentes[-30:]:
        if (difflib.SequenceMatcher(None, texto.lower(), r.lower()).ratio() > 0.6
                or texto[:25].lower() == r[:25].lower()):
            erros.append("parecido demais com post recente")
            break
    return erros


def _tentar(gerar, textos_de, recentes, tentativas=3, max_chars=240, extra=None, permitir_hashtag=False):
    feedback = ""
    for n in range(tentativas):
        try:
            out = gerar(feedback)
        except Exception as e:
            print(f"  ⚠️ Gemini falhou (tentativa {n + 1}/{tentativas}): {e}")
            continue
        if out is None:
            continue
        erros = []
        for t in textos_de(out):
            erros += lint(t, recentes, max_chars, permitir_hashtag)
        if extra:
            erros += extra(out)
        if not erros:
            return out
        feedback = "\n\nSUA VERSÃO ANTERIOR FOI REJEITADA. Reescreva corrigindo: " + "; ".join(sorted(set(erros)))
    return None  # melhor não postar do que postar texto de IA


def _fj(d):
    return json.dumps(d, ensure_ascii=False)


def _rec(lista):
    return "\n".join(f"- {x}" for x in lista[-15:]) or "(nenhum)"


# ======================================================================
# GERADORES (todos devolvem None se não passarem no lint)
# ======================================================================
def gerar_post_oferta(fatos, opiniao, recentes_x):
    angulo = random.choice(ANGULOS)

    def gerar(fb):
        return chamar(P_OFERTA_X.format(fatos=_fj(fatos), opiniao=opiniao or "(vazio)", angulo=angulo,
                                        recentes=_rec(recentes_x)) + fb, PostOferta)

    def extra(o):
        erros = []
        if "http" in o.tweet:
            erros.append("tweet sem link")
        if len(o.frase_resposta) > 100 or "http" in o.frase_resposta:
            erros.append("frase_resposta curta e sem link")
        if PROIBIDAS.search(o.frase_resposta):
            erros.append("termo proibido na frase_resposta")
        return erros

    return _tentar(gerar, lambda o: [o.tweet], recentes_x, 3, 240, extra)


def gerar_roteiro(fatos, opiniao="", formato=None):
    formato_escolhido = formato if formato in FORMATOS_ROTEIRO else random.choice(FORMATOS_ROTEIRO)

    def gerar(fb):
        res = chamar(P_ROTEIRO.format(fatos=_fj(fatos), opiniao=opiniao or "(vazio)",
                                      formato=formato_escolhido) + fb, Roteiro)
        if res:
            res.formato = formato_escolhido
        return res

    def textos(o):
        return [o.gancho, o.legenda_tiktok, o.comentario_fixado] + list(o.falas)

    def extra(o):
        erros = []
        if len(o.gancho.split()) > 8:
            erros.append("gancho com mais de 8 palavras")
        if VENDA_GANCHO.search(o.gancho):
            erros.append("linguagem de venda no gancho")
        if formato_escolhido == "vitrine" and re.search(r"r\$|\d+%|pre[cç]o|desconto", o.gancho, re.I):
            erros.append("no formato vitrine o gancho não deve citar preço ou desconto")
        if any(VENDA_FALAS.search(f) for f in o.falas):
            erros.append("termo agressivo de venda nas falas")
        if not o.falas or not CTA_FALAS.search(o.falas[-1]):
            erros.append("a última fala precisa indicar onde achar o link (bio, perfil ou comentários)")
        if any(EMOJI.search(f) for f in o.falas):
            erros.append("emoji nas falas")
        total = sum(len(f.split()) for f in o.falas)
        if not 32 <= total <= 85:
            erros.append(f"falas com {total} palavras (precisa de 32 a 85)")
        if not 4 <= len(o.falas) <= 6:
            erros.append("use de 4 a 6 falas")
        if len(o.legenda_tiktok) > 185:
            erros.append("legenda com mais de 185 caracteres")
        if "afiliado" not in o.legenda_tiktok.lower() or "#ad" not in o.legenda_tiktok.lower():
            erros.append("legenda_tiktok precisa conter '(link de afiliado) #ad'")
        return erros

    return _tentar(gerar, textos, [], 3, 400, extra, permitir_hashtag=True)


def gerar_texto_telegram(fatos, opiniao, recentes_tg):
    def gerar(fb):
        return chamar(P_TELEGRAM.format(fatos=_fj(fatos), opiniao=opiniao or "(vazio)",
                                        recentes=_rec(recentes_tg)) + fb, TextoCurto)
    out = _tentar(gerar, lambda o: [o.texto], recentes_tg, 3, 300)
    return out.texto.strip() if out else None


def gerar_engajamento(formato, dados, tags, recentes_x):
    limite = 270 if formato in ("retrospectiva", "espera") else 240

    def gerar(fb):
        return chamar(P_ENGAJAMENTO.format(formato=formato, dados=_fj(dados) if dados else "(sem dados)",
                                           tags=tags or "fantasia", recentes=_rec(recentes_x),
                                           limite=limite) + fb, TextoCurto)
    out = _tentar(gerar, lambda o: [o.texto], recentes_x, 3, limite)
    return out.texto.strip() if out else None


P_ROTEIRO_EDITORIAL = """
CONTEXTO DISPONÍVEL (use apenas quando ajudar): {fatos}
OPINIÃO/REFERÊNCIA DO CRIADOR: {opiniao}
FORMATO: {formato}
VÍDEOS RECENTES (não repetir ideia, gancho ou estrutura): {recentes}

Você é roteirista de um perfil brasileiro de BookTok sobre fantasia, ficção científica,
terror, RPG e cultura de leitura. Crie um vídeo que as pessoas assistiriam mesmo sem
pretender comprar livro algum.

OBJETIVO:
Entreter, provocar identificação, ensinar algo curto ou iniciar uma conversa real.
O vídeo NÃO é publicidade, vitrine, resenha promocional ou chamada de compra.
Não precisa elogiar o livro nem convencer ninguém a ler.

RETENÇÃO:
- Abra com uma opinião, dilema, situação reconhecível ou pergunta que gere curiosidade.
- Desenvolva UMA ideia central; não faça uma lista desconexa.
- Inclua contraste, surpresa, exemplo ou pequena virada no meio.
- Termine com uma pergunta específica que seja fácil e interessante responder.
- Escreva como alguém falando com a comunidade, não como texto de blog.
- Evite "quem aí gosta de livros?" e "vocês concordam?" sem contexto.
- Não comece com "Você já imaginou", "Prepare-se", "Neste vídeo" ou apresentação do perfil.
- Pode ter humor, ironia e opinião forte, mas sem agressividade gratuita.

FORMATOS:
- debate_leitor: opinião discutível e defensável sobre hábitos, gêneros ou convenções da leitura.
- duelo_de_leitura: duas experiências de leitura em conflito; faça o público escolher um lado.
- habito_de_leitor: situação específica e identificável de quem lê fantasia/ficção.
- trope_em_julgamento: julgue um trope/convenção do gênero; não diga que o livro contém esse trope sem evidência.
- guia_de_genero: explique uma diferença ou conceito de gênero em linguagem simples e com exemplo.
- lista_sensacao: 3 situações em que certo tipo de leitura combina; cada item precisa ter personalidade.
- vibe_microtrailer: atmosfera sensorial, sem narrar enredo e sem vender o livro.
- pergunta_comunidade: dilema concreto da comunidade leitora, com argumentos dos dois lados.

USO DOS FATOS:
- Título, categoria e tags são referências opcionais, não obrigação de aparecer.
- Sinopse é contexto para evitar erros, NÃO é para ser resumida.
- Não invente personagens, cenas, frases do autor, prêmios, números, bastidores ou curiosidades.
- Se os dados forem escassos, faça conteúdo sobre o gênero ou hábitos de leitura.
- Não transforme o título do livro em chamada para compra.
- Não diga que o criador leu ou gostou, a menos que isso esteja na opinião fornecida.

PROIBIÇÕES ABSOLUTAS:
preço, desconto, promoção, oferta, afiliado, link, bio, Amazon, compre, comprar,
estoque, cupom, "na loja", "garanta", "aproveite", #ad ou qualquer CTA comercial.
Nada de "confira no perfil". A única chamada permitida é conversa nos comentários.

ENTREGUE:
- "formato": exatamente "{formato}".
- "gancho": 3 a 8 palavras, impacto imediato, sem clickbait enganoso.
- "falas": 4 a 6 frases; 5 a 12 palavras por frase; 28 a 65 palavras no total.
  A primeira frase continua o gancho. A última termina em uma pergunta específica.
- "subgenero_audio": uma palavra entre "epico", "sombrio", "lofi".
- "legenda_tiktok": até 180 caracteres, uma pergunta real e até 3 hashtags relevantes.
  Sem link, afiliado, #ad ou linguagem comercial.
- "comentario_fixado": pergunta complementar à pergunta final, sem repetir a mesma frase.

- "consultas_visuais": lista de 4 a 6 buscas de imagem em inglês, 3 a 7 palavras cada. Cada busca deve representar visualmente uma fala/cena usando apenas atmosfera, objetos, lugares ou elementos confirmados pelos FATOS. Não invente personagens, cenas ou locais. Evite texto em imagem, capas falsas, logos e imagens genéricas.
""".strip()




FORMATOS_EDITORIAIS = [
    "debate_leitor", "duelo_de_leitura", "habito_de_leitor", "trope_em_julgamento",
    "guia_de_genero", "lista_sensacao", "vibe_microtrailer", "pergunta_comunidade",
]

SYSTEM_EDITORIAL = """
Você é um roteirista de BookTok brasileiro, espirituoso, inteligente e direto.
Escreva como pessoa da comunidade leitora, não como vendedor nem como assessoria.
Priorize naturalidade oral, especificidade, ritmo e uma ideia que gere conversa.
Nunca invente fatos sobre livros, autores, personagens ou bastidores.
Não use linguagem de propaganda, clichês motivacionais ou frases de engajamento vazias.
""".strip()


def _escolher_formato_editorial(categoria="", tags=""):
    texto = f"{categoria} {tags}".lower()
    pool = list(FORMATOS_EDITORIAIS)
    if any(k in texto for k in ("cyberpunk", "ficção científica", "ficcao cientifica", "sci-fi", "distopia")):
        pool += ["guia_de_genero", "debate_leitor", "duelo_de_leitura"]
    elif any(k in texto for k in ("terror", "gótico", "gotico", "horror", "sombria", "grimdark")):
        pool += ["trope_em_julgamento", "vibe_microtrailer", "pergunta_comunidade"]
    else:
        pool += ["habito_de_leitor", "lista_sensacao", "debate_leitor"]
    return random.choice(pool)


def gerar_roteiro_editorial(
    titulo, categoria="", tags="", sinopse="", edicao="", opiniao="",
    formato=None, recentes=None
):
    formato_escolhido = formato if formato in FORMATOS_EDITORIAIS else _escolher_formato_editorial(categoria, tags)
    fatos_ed = {
        "titulo": titulo or "", "categoria": categoria or "", "tags": tags or "",
        "sinopse": (sinopse or "")[:1200], "edicao": edicao or "",
    }
    recentes = recentes or []

    def gerar(feedback):
        prompt = P_ROTEIRO_EDITORIAL.format(
            fatos=_fj(fatos_ed), opiniao=opiniao or "(nenhuma)",
            formato=formato_escolhido, recentes=_rec(recentes),
        )
        res = gerar_json(prompt + feedback, Roteiro, SYSTEM_EDITORIAL, temperatura=0.85, prazo_s=120)
        if res:
            res.formato = formato_escolhido
        return res

    def textos(out):
        return [out.gancho, out.legenda_tiktok, out.comentario_fixado] + list(out.falas)

    def extra(out):
        erros = []
        proibidas = re.compile(
            r"r\$|pre[cç]o|desconto|promo[cç][aã]o|oferta|afiliad|#ad\b|"
            r"\blink\b|\bbio\b|\bamazon\b|\bcompr(ar|e|a|as)\b|\bcupom\b|"
            r"\bestoque\b|\bgaranta\b|\baproveite\b", re.I
        )
        if any(proibidas.search(t) for t in textos(out)):
            erros.append("remova qualquer linguagem comercial ou referência a compra")
        if not 3 <= len(out.gancho.split()) <= 8:
            erros.append("gancho precisa ter de 3 a 8 palavras")
        if not 4 <= len(out.falas) <= 6:
            erros.append("use de 4 a 6 falas")
        total = sum(len(f.split()) for f in out.falas)
        if not 28 <= total <= 65:
            erros.append(f"roteiro precisa ter 28 a 65 palavras; veio com {total}")
        if any(not 5 <= len(f.split()) <= 12 for f in out.falas):
            erros.append("cada fala precisa ter de 5 a 12 palavras")
        if not out.falas or not re.search(r"\?\s*$", out.falas[-1]):
            erros.append("a última fala deve terminar com uma pergunta específica")
        if len(out.legenda_tiktok) > 180:
            erros.append("legenda acima de 180 caracteres")
        if "?" not in out.legenda_tiktok:
            erros.append("legenda precisa conter uma pergunta real")
        if len(re.findall(r"#\w+", out.legenda_tiktok)) > 3:
            erros.append("use no máximo 3 hashtags")
        if any(EMOJI.search(f) for f in out.falas):
            erros.append("não use emojis nas falas narradas")
        return erros

    return _tentar(gerar, textos, [], 3, 400, extra, permitir_hashtag=True)

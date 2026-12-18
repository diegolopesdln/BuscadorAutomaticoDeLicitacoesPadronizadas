"""
analise_padronizacao.py
------------------------
Lógica (sem chamadas de rede) usada pelo auditor para reduzir alucinações na Nota Técnica:

1. Manual por capítulo: em vez de mandar o PDF inteiro à IA, separa o Manual em capítulos
   (páginas fixas, ver CAPITULOS_MANUAL) e envia só o capítulo aplicável ao objeto.
2. Texto com páginas marcadas: o texto dos documentos do processo é extraído localmente,
   com marcação "[TR - pág. 5]", para que toda citação feita pela IA possa ser conferida.
3. Conferência de evidências: a IA devolve JSON com, para cada achado, o trecho literal do
   documento e do Manual. O código confere se esses trechos existem de fato; o que não for
   localizado vira "não confirmado" e sai da análise.
4. "Não verificável" é uma resposta permitida (e é imposta quando o documento está ausente).
"""

import io
import json
import re
import unicodedata
import zipfile
import html as html_lib

from pypdf import PdfReader

# ----------------------------------------------------------------------
# Capítulos do Manual_de_Padronizacao_DIRAD.pdf (números de página do ARQUIVO, começando em 1).
# Se o PDF do Manual for substituído, atualize esta tabela (o carregamento avisa se o total
# de páginas mudar).
# ----------------------------------------------------------------------
TOTAL_PAGINAS_MANUAL_ESPERADO = 103
OFICIO_INTERNALIZACAO = (102, 103)  # Ofício nº 20/AP1-1/14524 - DIRAD (política de internalização)

CAPITULOS_MANUAL = {
    "6.5": {
        "titulo": "Contratação de Serviços de Limpeza e Conservação",
        "escopo": "limpeza, asseio e conservação predial de áreas internas e externas, vidros, "
                  "manutenção de áreas verdes/jardinagem (o capítulo trata desse objeto e da política de "
                  "internalização que veda sua contratação externa)",
        "paginas": [(1, 60), OFICIO_INTERNALIZACAO],  # 1-38: instrumentos de apoio; 39-60: capítulo
    },
    "6.1": {
        "titulo": "Manutenção de Bens Imóveis",
        "escopo": "manutenção predial preventiva e corretiva de edificações e instalações prediais",
        "paginas": [(61, 73)],
    },
    "6.9": {
        "titulo": "Manutenção de Equipamentos de Refrigeração",
        "escopo": "manutenção de ar condicionado, climatização e refrigeração (PMOC)",
        "paginas": [(74, 84)],
    },
    "6.6": {
        "titulo": "Manutenção de Viaturas",
        "escopo": "manutenção de veículos e viaturas",
        "paginas": [(85, 101)],
    },
}

STATUS_VALIDOS = ("CONFORME", "NAO_CONFORME", "NAO_VERIFICAVEL", "REVISAR")
# Tópicos que toda Nota deve cobrir (um item por tópico, no mínimo), nesta ordem
TOPICOS = ["Aderência aos Modelos", "Estratégia", "Critérios de Julgamento", "Qualificação", "IMR",
           "Especificações", "Sustentabilidade", "Gestão"]
MIN_CARACTERES_TEXTO_UTIL = 200  # abaixo disso, consideramos o PDF escaneado (sem texto extraível)


# ----------------------------------------------------------------------
# Normalização e busca tolerante de trechos
# ----------------------------------------------------------------------
def normalizar_texto(txt):
    """Minúsculas, sem acentos, sem pontuação, espaços colapsados. Junta palavras hifenizadas
    na quebra de linha ("contra-\\ntação" -> "contratação")."""
    if not txt:
        return ""
    txt = re.sub(r'-\s*\n\s*', '', txt)
    txt = unicodedata.normalize('NFKD', txt)
    txt = ''.join(c for c in txt if unicodedata.category(c) != 'Mn').lower()
    txt = re.sub(r'[^a-z0-9]+', ' ', txt)
    return re.sub(r'\s+', ' ', txt).strip()


def trecho_presente(trecho, texto_normalizado, tamanho_bloco=6, proporcao_minima=0.8):
    """True se o trecho aparece no texto. Aceita pequenas diferenças de extração do PDF:
    se não houver correspondência exata, divide o trecho em blocos de N palavras e exige que
    ao menos 80% dos blocos estejam no texto."""
    t = normalizar_texto(trecho)
    palavras = t.split()
    if len(palavras) < 4:
        return False  # trecho curto demais para servir de evidência
    if t in texto_normalizado:
        return True
    blocos = [' '.join(palavras[i:i + tamanho_bloco]) for i in range(0, len(palavras), tamanho_bloco)]
    blocos = [b for b in blocos if len(b.split()) >= 3] or blocos
    achados = sum(1 for b in blocos if b in texto_normalizado)
    return achados / len(blocos) >= proporcao_minima


# ----------------------------------------------------------------------
# Manual
# ----------------------------------------------------------------------
def carregar_manual(caminho_pdf):
    """Lê o Manual e devolve {'paginas': [texto por página], 'capitulos': {cod: {...}}}."""
    leitor = PdfReader(caminho_pdf)
    paginas = [(p.extract_text() or "") for p in leitor.pages]
    if len(paginas) != TOTAL_PAGINAS_MANUAL_ESPERADO:
        print(f"⚠️  O Manual tem {len(paginas)} páginas (esperado: {TOTAL_PAGINAS_MANUAL_ESPERADO}). "
              f"Confira a tabela CAPITULOS_MANUAL em analise_padronizacao.py.")
    capitulos = {}
    for cod, info in CAPITULOS_MANUAL.items():
        partes, por_pagina, brutas = [], {}, {}
        for ini, fim in info["paginas"]:
            for n in range(ini, min(fim, len(paginas)) + 1):
                partes.append(f"[MANUAL - pág. {n}]\n{paginas[n - 1]}")
                por_pagina[n] = normalizar_texto(paginas[n - 1])
                brutas[n] = paginas[n - 1]
        capitulos[cod] = {**info, "texto": "\n\n".join(partes), "por_pagina": por_pagina, "paginas_brutas": brutas,
                          "normalizado": " ".join(por_pagina.values())}
    return {"paginas": paginas, "capitulos": capitulos}


def descricao_capitulos():
    return "\n".join(f'- "{c}": {i["titulo"]} ({i["escopo"]})' for c, i in CAPITULOS_MANUAL.items())


# ----------------------------------------------------------------------
# Documentos do processo
# ----------------------------------------------------------------------
def extrair_texto_documento(nome_arq, dados):
    """Devolve (lista_de_textos_por_pagina, tipo_arquivo). tipo_arquivo: 'pdf', 'docx' ou None
    (formato não suportado). Para DOCX não há páginas: o texto vem como página única."""
    if dados.startswith(b"%PDF"):
        try:
            leitor = PdfReader(io.BytesIO(dados))
            return [(p.extract_text() or "") for p in leitor.pages], "pdf"
        except Exception as e:
            print(f"   ⚠️ Não foi possível ler o PDF '{nome_arq}': {type(e).__name__}: {e}")
            return [], "pdf"
    if dados.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(dados)) as z:
                if "word/document.xml" in z.namelist():
                    xml = z.read("word/document.xml").decode("utf-8", errors="ignore")
                    xml = re.sub(r'</w:p>', '\n', xml)
                    return [html_lib.unescape(re.sub(r'<[^>]+>', '', xml))], "docx"
        except zipfile.BadZipFile:
            pass
    return [], None


def preparar_documentos(lista_arquivos):
    """lista_arquivos: [(nome, bytes, tipo)] com tipo em TR/ETP/EDITAL/IMR.
    Devolve lista de dicts com rótulo único (ex: 'TR', 'TR-2'), texto marcado por página e
    versões normalizadas para conferência. Documentos sem texto extraível vêm com
    'sem_texto'=True (devem ser enviados como arquivo e suas citações não podem ser conferidas)."""
    docs, contagem = [], {}
    for nome, dados, tipo in lista_arquivos:
        paginas, formato = extrair_texto_documento(nome, dados)
        if formato is None:
            print(f"   ⚠️ Formato não suportado, ignorando: {nome}")
            continue
        contagem[tipo] = contagem.get(tipo, 0) + 1
        rotulo = tipo if contagem[tipo] == 1 else f"{tipo}-{contagem[tipo]}"
        total_chars = sum(len(p.strip()) for p in paginas)
        sem_texto = formato == "pdf" and total_chars < MIN_CARACTERES_TEXTO_UTIL
        marcado = "\n\n".join(f"[{rotulo} - pág. {i}]\n{p}" for i, p in enumerate(paginas, start=1))
        por_pagina = {i: normalizar_texto(p) for i, p in enumerate(paginas, start=1)}
        docs.append({"rotulo": rotulo, "tipo": tipo, "nome": nome, "dados": dados, "formato": formato,
                     "sem_texto": sem_texto, "texto_marcado": marcado, "por_pagina": por_pagina,
                     "paginas_brutas": {i: p for i, p in enumerate(paginas, start=1)},
                     "normalizado": " ".join(por_pagina.values())})
    return docs


def normalizar_topico(topico):
    """Devolve o nome canônico do tópico (ex: "criterio de julgamento" -> "Critérios de Julgamento"),
    ou o texto original se não corresponder a nenhum."""
    n = normalizar_texto(topico)
    for canon in TOPICOS:
        c = normalizar_texto(canon)
        if n == c or (n and (n.startswith(c[:6]) or c.startswith(n[:6]))):
            return canon
    return (topico or "Outros").strip() or "Outros"


def completar_topicos(resultado):
    """Garante um item para cada tópico de TOPICOS. Tópico sem item confirmado recebe um item
    "Não verificável", dizendo se a análise não o abordou ou se o achado foi descartado."""
    itens = resultado.get("itens", [])
    descartados = resultado.get("itens_descartados", [])
    for i in itens + descartados:
        i["topico"] = normalizar_topico(i.get("topico"))
    presentes = {i["topico"] for i in itens}
    for topico in TOPICOS:
        if topico in presentes:
            continue
        if any(d["topico"] == topico for d in descartados):
            texto = "O achado deste tópico foi descartado por falta de evidência localizada (ver seção 7)."
        else:
            texto = "Tópico não abordado pela análise: não foram identificadas evidências suficientes."
        itens.append({"topico": topico, "status": "NAO_VERIFICAVEL", "analise": texto,
                      "observacao_conferencia": "", "completado": True})
    ordem = {t: n for n, t in enumerate(TOPICOS)}
    itens.sort(key=lambda i: ordem.get(i["topico"], len(TOPICOS)))
    resultado["itens"] = itens


def localizar_pagina(trecho, por_pagina, pagina_citada=None):
    """Página em que o trecho aparece (ou None). Se o trecho estiver na página citada pela IA,
    ela é mantida (textos repetidos, como cabeçalhos e rodapés, aparecem em várias páginas)."""
    try:
        pagina_citada = int(pagina_citada)
    except (TypeError, ValueError):
        pagina_citada = None
    if pagina_citada in por_pagina \
            and trecho_presente(trecho, por_pagina[pagina_citada]):
        return pagina_citada
    for n, txt in por_pagina.items():
        if trecho_presente(trecho, txt):
            return n
    return None


# ----------------------------------------------------------------------
# Resposta da IA
# ----------------------------------------------------------------------
def extrair_json(texto):
    """Lê o JSON da resposta da IA, tolerando cercas ```json ... ```."""
    if texto is None:
        raise ValueError("resposta vazia")
    t = texto.strip()
    t = re.sub(r'^```(?:json)?\s*|\s*```$', '', t)
    inicio, fim = t.find('{'), t.rfind('}')
    if inicio == -1 or fim == -1:
        raise ValueError("resposta sem objeto JSON")
    return json.loads(t[inicio:fim + 1])


# ----------------------------------------------------------------------
# Regras fixas (não dependem da IA)
# ----------------------------------------------------------------------
_RE_AREAS_VERDES = re.compile(r'(?i)\b(áreas? verdes?|jardinagem|jardins|paisagismo|roçada|roçagem|gramados?|poda de árvores)\b')
_RE_VALOR_TABELA = re.compile(r'R\$\s*\d|\d+,\d{2}')
TRECHO_VEDACAO_AREAS_VERDES = "Fica expressamente vedada a inclusão, no escopo dos contratos de limpeza e conservação, de atividades de manutenção de áreas verdes"


def verificar_areas_verdes(docs, capitulo_cod, capitulo):
    """Regra 6.5.18: contrato de limpeza não pode incluir manutenção de áreas verdes. Procura os termos
    no TR e no ETP (nesta ordem) e devolve um item já com as duas evidências, ou None.
    - Termo em linha com valores (tabela de itens/preços) -> NAO_CONFORME.
    - Termo só no texto corrido (pode ser menção à exclusão) -> REVISAR."""
    if capitulo_cod != "6.5":
        return None
    pag_man = localizar_pagina(TRECHO_VEDACAO_AREAS_VERDES, capitulo["por_pagina"])
    if pag_man is None:
        return None
    melhor = None
    for d in sorted(docs, key=lambda d: {"TR": 0, "ETP": 1}.get(d["tipo"], 2)):
        if d["tipo"] not in ("TR", "ETP"):
            continue
        for n, bruto in d.get("paginas_brutas", {}).items():
            texto = re.sub(r'\s+', ' ', bruto)
            for m in _RE_AREAS_VERDES.finditer(texto):
                palavras_antes = texto[:m.start()].split()[-10:]
                palavras_depois = texto[m.end():].split()[:14]
                trecho = " ".join(palavras_antes + [m.group(0)] + palavras_depois)
                em_tabela = bool(_RE_VALOR_TABELA.search(" ".join(palavras_depois[:8])))
                candidato = (0 if em_tabela else 1, d, n, trecho, em_tabela)
                if melhor is None or candidato[0] < melhor[0]:
                    melhor = candidato
                if em_tabela:
                    break
            if melhor and melhor[4]:
                break
        if melhor and melhor[4]:
            break
    if not melhor:
        return None
    _, d, n, trecho, em_tabela = melhor
    return {
        "topico": "Estratégia",
        "status": "NAO_CONFORME" if em_tabela else "REVISAR",
        "item_manual": "6.5.18",
        "trecho_manual": TRECHO_VEDACAO_AREAS_VERDES, "pagina_manual": pag_man,
        "documento": d["rotulo"], "trecho_documento": trecho, "pagina_documento": n,
        "analise": ("O documento inclui atividade de áreas verdes no escopo da contratação de limpeza, "
                    "vedada pelo item 6.5.18 do Manual e pelo Ofício nº 20/AP1-1/14524 da DIRAD (política de internalização)."
                    if em_tabela else
                    "O documento menciona áreas verdes/jardinagem. Verificar se a atividade integra o escopo, o que é "
                    "vedado pelo item 6.5.18 do Manual, ou se a menção é apenas para excluí-la."),
        "observacao_conferencia": "Verificação automática da regra 6.5.18 (independente da IA).",
        "regra_fixa": True,
    }


_RE_CRITERIO = re.compile(r'(?i)crit[ée]rio\s+de\s+julgamento\W{0,5}((?:\S+\s+){0,7}\S+)')
TRECHO_CRITERIO_LIMPEZA = "será adotado o critério de menor preço global, expresso em valor mensal"


def verificar_criterio_julgamento(docs, capitulo_cod, capitulo):
    """Regra 6.5.7: limpeza usa menor preço global. Lê o critério declarado no Edital (ou no TR).
    Critério por grupo/lote/item vira "Revisar" (pode ser equivalente se houver um só grupo)."""
    if capitulo_cod != "6.5":
        return None
    pag_man = localizar_pagina(TRECHO_CRITERIO_LIMPEZA, capitulo["por_pagina"])
    if pag_man is None:
        return None
    for d in sorted(docs, key=lambda d: {"EDITAL": 0, "TR": 1}.get(d["tipo"], 2)):
        if d["tipo"] not in ("EDITAL", "TR"):
            continue
        for n, bruto in sorted(d.get("paginas_brutas", {}).items()):
            for m in _RE_CRITERIO.finditer(re.sub(r'\s+', ' ', bruto)):
                declarado = normalizar_texto(m.group(1))
                if "preco" not in declarado and "desconto" not in declarado:
                    continue  # menção ao critério sem dizer qual é
                if re.search(r'\b(grupo|lote|item|itens)\b', declarado) and "global" not in declarado:
                    return {"topico": "Critérios de Julgamento", "status": "REVISAR", "item_manual": "6.5.7",
                            "trecho_manual": TRECHO_CRITERIO_LIMPEZA, "pagina_manual": pag_man,
                            "documento": d["rotulo"], "trecho_documento": m.group(0), "pagina_documento": n,
                            "analise": "O Manual determina o critério de menor preço global para limpeza; o documento "
                                       "adota julgamento por grupo/lote/item. Verificar se há um único grupo (o que "
                                       "equivale ao global) ou se a divisão contraria o Manual.",
                            "observacao_conferencia": "Verificação automática da regra 6.5.7 (independente da IA).",
                            "regra_fixa": True}
                return None  # critério declarado é o global (ou outro não coberto pela regra)
    return None


# ---- Modelo misto / internalização (6.5.15, 6.5.36 a 6.5.39) ----
TRECHO_MODELO_MISTO = ("O modelo de execução dos serviços de limpeza e conservação será, como regra, o modelo misto "
                       "(internalização parcial)")
TRECHO_DOIS_DIAS = ("a frequência de atuação da contratada nas rotinas invariáveis de execução mista será limitada, "
                    "como diretriz geral, a até 2 (dois) dias por semana")
_RE_MISTO = re.compile(r'(?i)\b(modelo|execu[çc][ãa]o|rotinas?|presta[çc][ãa]o)\s+mist[ao]s?\b|internaliza[çc][ãa]o|'
                       r'\bINTERNALIZAR\b|executad[ao]s?\s+pelo\s+efetivo')
_RE_DOIS_DIAS = re.compile(r'(?i)contratada\s*\(\s*2\s*d\s*\)|2\s*\(dois\)\s*dias\s*(úteis\s*)?(por|na)\s*semana|'
                           r'dois\s+dias\s*(úteis\s*)?(por|na)\s*semana|efetivo\s*\(\s*3\s*d\s*\)')


def _trecho_em_volta(texto, ini, fim, antes=10, depois=18):
    return " ".join(texto[:ini].split()[-antes:] + [texto[ini:fim]] + texto[fim:].split()[:depois])


def _procurar(docs, regex, tipos=("ETP", "TR")):
    """Primeira ocorrência do regex nos documentos (ETP antes do TR): (doc, página, trecho) ou None."""
    for d in sorted(docs, key=lambda d: tipos.index(d["tipo"]) if d["tipo"] in tipos else 99):
        if d["tipo"] not in tipos:
            continue
        for n, bruto in sorted(d.get("paginas_brutas", {}).items()):
            texto = re.sub(r'\s+', ' ', bruto)
            m = regex.search(texto)
            if m:
                return d, n, _trecho_em_volta(texto, m.start(), m.end())
    return None


def verificar_modelo_misto(docs, capitulo_cod, capitulo):
    """Regra 6.5.36/6.5.37: limpeza adota o modelo misto, com a contratada limitada a até 2 dias por
    semana nas rotinas invariáveis mistas. Procura no ETP e no TR."""
    if capitulo_cod != "6.5":
        return None
    pag_misto = localizar_pagina(TRECHO_MODELO_MISTO, capitulo["por_pagina"])
    pag_dias = localizar_pagina(TRECHO_DOIS_DIAS, capitulo["por_pagina"])
    if pag_misto is None or pag_dias is None:
        return None
    if not any(d["tipo"] in ("ETP", "TR") for d in docs):
        return None
    base = {"topico": "Estratégia", "observacao_conferencia": "Verificação automática das regras 6.5.36 e 6.5.37 "
                                                              "(independente da IA).", "regra_fixa": True}
    dias = _procurar(docs, _RE_DOIS_DIAS)
    misto = _procurar(docs, _RE_MISTO)
    if dias:
        d, n, trecho = dias
        return {**base, "status": "CONFORME", "item_manual": "6.5.37",
                "trecho_manual": TRECHO_DOIS_DIAS, "pagina_manual": pag_dias,
                "documento": d["rotulo"], "trecho_documento": trecho, "pagina_documento": n,
                "analise": "O documento distribui as rotinas entre a contratada e o efetivo, limitando a atuação "
                           "da contratada a 2 dias por semana, conforme o modelo misto do Manual."}
    if misto:
        d, n, trecho = misto
        return {**base, "status": "REVISAR", "item_manual": "6.5.37",
                "trecho_manual": TRECHO_DOIS_DIAS, "pagina_manual": pag_dias,
                "documento": d["rotulo"], "trecho_documento": trecho, "pagina_documento": n,
                "analise": "O documento menciona o modelo misto/internalização, mas não foi localizada a limitação "
                           "da contratada a até 2 dias por semana nas rotinas invariáveis mistas, nem a divisão "
                           "das rotinas com o efetivo. Verificar o quadro de rotinas e frequências."}
    return {**base, "status": "NAO_CONFORME", "item_manual": "6.5.36",
            "trecho_manual": TRECHO_MODELO_MISTO, "pagina_manual": pag_misto,
            "documento": "", "trecho_documento": "",
            "analise": "O ETP e o TR não adotam o modelo misto de execução: não há menção à internalização de "
                       "rotinas pelo efetivo nem à redução da atuação da contratada para até 2 dias por semana "
                       "(item 6.5.37, a). Exceções ao modelo misto exigem justificativa no ETP e aprovação do "
                       "Órgão Central do SISADM (item 6.5.39).",
            "observacao_conferencia": base["observacao_conferencia"] + " Apontamento de ausência: conferir "
                                      "se há justificativa aprovada para exceção."}


# ---- Produtividade (6.5.27 e tabela do 6.5.28) ----
# categoria: (regex do rótulo no ETP/TR, linha da tabela do Manual, produtividade mínima, faixa IN 05/2017)
PRODUTIVIDADES_MANUAL = [
    ("Banheiros", r'banheiros?|sanit[áa]rios?|vesti[áa]rios?', "Banheiros 250 200 - 300 Médio", 250, (200, 300)),
    ("Áreas internas – piso frio", r'pisos?\s+frios?', "Áreas internas – Piso frio (inclui copas) 1.000 800 – 1.200",
     1000, (800, 1200)),
    ("Áreas internas – acarpetadas", r'acarpetad[ao]s?', "Áreas internas – Acarpetadas 1.000 800 – 1.200", 1000, (800, 1200)),
    ("Áreas internas – circulação / halls", r'hall|sagu[ãa]o|circula[çc][ãa]o',
     "Áreas internas – Circulação / halls 1.375 1.000 – 1.500", 1375, (1000, 1500)),
    ("Áreas externas – pisos pavimentados adjacentes", r'pavimentad[ao]s?',
     "Áreas externas – Pisos pavimentados adjacentes 2.475 1.800 – 2.700", 2475, (1800, 2700)),
]
TRECHO_PRODUTIVIDADE_ETP = ("O ETP deverá indicar, para cada categoria de área, a faixa de produtividade mínima e máxima, "
                            "conforme Anexo VI-B da IN SEGES nº 5/2017")
_RE_NUMERO = re.compile(r'(R\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?)')


def _fmt(valor):
    """1375.0 -> "1.375"; 8966.1 -> "8.966,1" (formato brasileiro)."""
    inteiro, _, dec = f"{valor:,.1f}".partition(".")
    inteiro = inteiro.replace(",", ".")
    return inteiro if dec == "0" else f"{inteiro},{dec}"


def _numero(txt):
    return float(txt.replace(".", "").replace(",", "."))


def _produtividade_na_linha(linha):
    """Produtividade declarada numa linha de tabela: o primeiro número que não é dinheiro nem metragem com
    centavos (ex.: "Banheiros 7.280,84 R$ 7,64 R$ 55.625,98 667.511,72 800" -> 800)."""
    candidatos = []
    for m in _RE_NUMERO.finditer(linha):
        if m.group(1) or re.search(r',\d{2}$', m.group(2)):
            continue
        valor = _numero(m.group(2))
        if 50 <= valor <= 20000:
            candidatos.append((m, valor))
    return candidatos[0] if candidatos else None


def verificar_produtividade(docs, capitulo_cod, capitulo):
    """Regra 6.5.27/6.5.28: compara a produtividade de cada tipo de área do ETP/TR com a tabela do Manual.
    Abaixo do mínimo -> NAO_CONFORME; acima da faixa da IN 05/2017 -> REVISAR (exige justificativa técnica,
    Acórdão TCU 2896/2018); entre o mínimo e o teto -> CONFORME. Sem tabela -> NAO_CONFORME (ausência)."""
    if capitulo_cod != "6.5":
        return []
    if not any(d["tipo"] in ("ETP", "TR") for d in docs):
        return []
    rotulos = "|".join(f"(?:{r})" for _, r, *_ in PRODUTIVIDADES_MANUAL)
    itens = []
    base = {"topico": "Especificações", "regra_fixa": True,
            "observacao_conferencia": "Verificação automática das regras 6.5.27 e 6.5.28 (independente da IA)."}
    for d in sorted(docs, key=lambda d: {"ETP": 0, "TR": 1}.get(d["tipo"], 2)):
        if d["tipo"] not in ("ETP", "TR"):
            continue
        for n, bruto in sorted(d.get("paginas_brutas", {}).items()):
            texto = re.sub(r'\s+', ' ', bruto)
            if not re.search(r'(?i)produtividade', texto):
                continue
            achados = []
            for categoria, regex, linha_manual, minimo, (fmin, fmax) in PRODUTIVIDADES_MANUAL:
                for m in re.finditer(f"(?i)\\b(?:{regex})", texto):
                    # a linha vai do rótulo até o próximo rótulo de categoria (ou 160 caracteres)
                    resto = texto[m.end():m.end() + 160]
                    prox = re.search(f"(?i)\\b(?:{rotulos})", resto)
                    linha = texto[m.start():m.end() + (prox.start() if prox else len(resto))]
                    achado = _produtividade_na_linha(linha[len(m.group(0)):])
                    if achado and len(re.findall(r'\d', linha)) >= 8:  # linha de tabela, não texto corrido
                        # trecho: palavras do rótulo antes da categoria (sem números) até o valor da produtividade
                        antes = []
                        for palavra in reversed(texto[:m.start()].split()[-6:]):
                            if re.search(r'\d', palavra):
                                break
                            antes.insert(0, palavra)
                        trecho = " ".join(antes + [texto[m.start():m.end() + achado[0].end()].strip()])
                        achados.append((categoria, linha_manual, minimo, fmin, fmax, trecho, achado[1]))
                        break
            if len(achados) >= 2:  # tabela de produtividades encontrada nesta página
                pag_tab = localizar_pagina(PRODUTIVIDADES_MANUAL[0][2], capitulo["por_pagina"])
                for categoria, linha_manual, minimo, fmin, fmax, linha, valor in achados:
                    v, mn, f1, f2 = _fmt(valor), _fmt(minimo), _fmt(fmin), _fmt(fmax)
                    if valor < minimo:
                        status, txt = "NAO_CONFORME", (f"{categoria}: o documento adota {v} m² por servente, abaixo da "
                                                       f"produtividade mínima de {mn} m² fixada pelo Manual.")
                    elif valor > fmax:
                        status, txt = "REVISAR", (f"{categoria}: o documento adota {v} m² por servente, acima da faixa "
                                                  f"da IN 05/2017 ({f1} a {f2}) e do valor de referência do Manual "
                                                  f"({mn}). Valor fora da faixa exige justificativa técnica no ETP "
                                                  f"(Acórdão TCU 2896/2018); verificar também se a unidade de medida é a mesma.")
                    else:
                        status, txt = "CONFORME", (f"{categoria}: o documento adota {v} m² por servente, dentro do "
                                                   f"previsto pelo Manual (mínimo {mn}; faixa da IN 05/2017 {f1} a {f2}).")
                    itens.append({**base, "status": status, "item_manual": "6.5.28",
                                  "trecho_manual": linha_manual, "pagina_manual": pag_tab,
                                  "documento": d["rotulo"], "trecho_documento": linha, "pagina_documento": n,
                                  "analise": txt})
                return itens
    pag = localizar_pagina(TRECHO_PRODUTIVIDADE_ETP, capitulo["por_pagina"])
    if pag is None:
        return []
    return [{**base, "status": "NAO_CONFORME", "item_manual": "6.5.27",
             "trecho_manual": TRECHO_PRODUTIVIDADE_ETP, "pagina_manual": pag,
             "documento": "", "trecho_documento": "",
             "analise": "Não foi localizada no ETP nem no TR a tabela com a produtividade adotada por tipo de área, "
                        "o que impede comparar o dimensionamento com as produtividades mínimas do item 6.5.28.",
             "observacao_conferencia": base["observacao_conferencia"] + " Apontamento de ausência: conferir se a "
                                       "tabela consta de planilha anexa."}]


def aplicar_regras_fixas(resultado, docs, capitulo_cod, capitulo):
    """Aplica as regras fixas e ajusta a Nota. Devolve a lista de itens incluídos."""
    incluidos = []
    item = verificar_areas_verdes(docs, capitulo_cod, capitulo)
    if item:
        ja_existe = any(i.get("status") == "NAO_CONFORME" and
                        ("6.5.18" in (i.get("item_manual") or "") or _RE_AREAS_VERDES.search(i.get("trecho_documento") or ""))
                        for i in resultado.get("itens", []))
        if not ja_existe:
            resultado.setdefault("itens", []).append(item)
            incluidos.append(item)
        if item["status"] == "NAO_CONFORME":
            # Pela definição da própria Nota, descumprir a diretriz de internalização é BAIXA aderência
            resultado["classificacao"] = "BAIXA"
            recs = resultado.setdefault("recomendacoes", [])
            if not any(_RE_AREAS_VERDES.search(r or "") for r in recs):
                recs.insert(0, "Excluir do escopo da contratação as atividades de manutenção de áreas verdes, "
                               "vedadas pelo item 6.5.18 do Manual PADRONIZAR e pelo Ofício nº 20/AP1-1/14524 da DIRAD, "
                               "e avaliar sua execução por meios próprios.")
    # Modelo misto e produtividade: a verificação do código substitui o "conforme" da IA nesses assuntos
    misto = verificar_modelo_misto(docs, capitulo_cod, capitulo)
    if misto:
        resultado["itens"] = [i for i in resultado.get("itens", []) if not (
            i.get("status") == "CONFORME" and re.search(r'(?i)mist[ao]|internaliz',
                                                        (i.get("analise") or "") + (i.get("trecho_manual") or "")))]
        resultado["itens"].append(misto)
        incluidos.append(misto)
        if misto["status"] == "NAO_CONFORME":
            resultado["classificacao"] = "BAIXA"
            recs = resultado.setdefault("recomendacoes", [])
            recs.append("Adotar o modelo misto de execução (itens 6.5.36 e 6.5.37 do Manual): internalizar as rotinas "
                        "compatíveis com o efetivo e limitar a atuação da contratada nas rotinas invariáveis mistas a "
                        "até 2 dias por semana, ou justificar a exceção no ETP com aprovação do Órgão Central do SISADM.")
    produtividade = verificar_produtividade(docs, capitulo_cod, capitulo)
    if produtividade:
        resultado["itens"] = [i for i in resultado.get("itens", []) if not (
            i.get("status") == "CONFORME" and re.search(r'(?i)produtividade', (i.get("analise") or "")))]
        resultado["itens"] += produtividade
        incluidos += produtividade
        fora = [i for i in produtividade if i["status"] != "CONFORME"]
        if fora:
            recs = resultado.setdefault("recomendacoes", [])
            recs.append("Revisar as produtividades do ETP conforme a tabela do item 6.5.28 do Manual"
                        + (": " + "; ".join(i["analise"].split(":")[0] for i in fora if i["trecho_documento"])
                           if any(i["trecho_documento"] for i in fora) else "")
                        + ", justificando tecnicamente qualquer valor fora da faixa da IN 05/2017.")

    criterio = verificar_criterio_julgamento(docs, capitulo_cod, capitulo)
    if criterio:
        # A leitura direta do Edital prevalece sobre o que a IA concluiu para este tópico
        resultado["itens"] = [i for i in resultado.get("itens", [])
                              if normalizar_topico(i.get("topico")) != "Critérios de Julgamento"
                              or i.get("status") != "CONFORME"]
        resultado["itens"].append(criterio)
        incluidos.append(criterio)
    return incluidos


def texto_pagina(fonte, pagina, limite=4000):
    """Texto bruto (espaços colapsados) de uma página de um documento ou do capítulo do Manual."""
    try:
        bruto = fonte.get("paginas_brutas", {}).get(int(pagina), "")
    except (TypeError, ValueError):
        bruto = ""
    return re.sub(r'\s+', ' ', bruto).strip()[:limite]


def conferir_evidencias(resultado, docs, capitulo):
    """Confere cada achado contra os textos reais. Altera 'resultado' e devolve estatísticas.

    Regras:
    - Documento citado ausente do processo -> NAO_VERIFICAVEL (a IA não pode avaliar o que não recebeu).
    - CONFORME / NAO_CONFORME exigem trecho do Manual localizado no capítulo; senão o achado é
      descartado como "não confirmado".
    - CONFORME exige trecho do documento localizado. NAO_CONFORME pode não ter trecho quando o
      apontamento é de AUSÊNCIA de algo no documento; nesse caso fica marcado para conferência manual.
    - Se o trecho estiver em outra página/documento, a referência é corrigida.
    - Citações de documentos sem texto extraível (escaneados) ficam marcadas como não conferíveis.
    """
    por_rotulo = {d["rotulo"]: d for d in docs}
    confirmados, descartados = [], []
    stats = {"total": 0, "confirmados": 0, "descartados": 0, "corrigidos": 0}

    for item in resultado.get("itens", []) or []:
        stats["total"] += 1
        status = str(item.get("status", "")).upper().replace("Ã", "A").replace(" ", "_")
        if status not in STATUS_VALIDOS:
            status = "NAO_VERIFICAVEL"
        item["status"] = status
        item["observacao_conferencia"] = ""
        doc_rotulo = (item.get("documento") or "").strip().upper()
        trecho_doc = (item.get("trecho_documento") or "").strip()
        trecho_man = (item.get("trecho_manual") or "").strip()

        # Item do Manual citado (ex: 6.5.13) precisa existir no capítulo
        item_manual = (item.get("item_manual") or "").strip()
        if item_manual and item_manual.rstrip('.') not in capitulo["texto"]:
            item["item_manual"] = ""

        if status == "NAO_VERIFICAVEL":
            confirmados.append(item)
            continue

        motivo = None
        # Documento citado não foi recebido -> não pode ser avaliado
        if doc_rotulo and doc_rotulo not in ("NENHUM", "") and doc_rotulo not in por_rotulo \
                and not any(r.startswith(doc_rotulo) for r in por_rotulo):
            item["status"] = "NAO_VERIFICAVEL"
            item["observacao_conferencia"] = f"Documento {doc_rotulo} não consta do processo analisado."
            confirmados.append(item)
            continue

        # Trecho do Manual
        pag_man = localizar_pagina(trecho_man, capitulo["por_pagina"], item.get("pagina_manual")) if trecho_man else None
        if pag_man is None:
            motivo = "trecho do Manual não localizado no capítulo aplicável"
        else:
            if item.get("pagina_manual") != pag_man:
                stats["corrigidos"] += 1 if item.get("pagina_manual") else 0
                item["pagina_manual"] = pag_man

        # Trecho do documento
        if motivo is None:
            if trecho_doc:
                doc_encontrado, pag_doc = None, None
                candidatos = [d for d in docs if d["rotulo"] == doc_rotulo] + \
                             [d for d in docs if d["rotulo"] != doc_rotulo]
                for d in candidatos:
                    pag_doc = localizar_pagina(trecho_doc, d["por_pagina"],
                                               item.get("pagina_documento") if d["rotulo"] == doc_rotulo else None)
                    if pag_doc:
                        doc_encontrado = d
                        break
                if doc_encontrado:
                    if doc_encontrado["rotulo"] != doc_rotulo or item.get("pagina_documento") != pag_doc:
                        stats["corrigidos"] += 1
                    item["documento"] = doc_encontrado["rotulo"]
                    item["pagina_documento"] = pag_doc
                elif any(d["sem_texto"] for d in docs if d["rotulo"] == doc_rotulo):
                    item["observacao_conferencia"] = ("Citação de documento digitalizado (sem texto "
                                                      "extraível): conferir manualmente.")
                else:
                    motivo = "trecho do documento não localizado nos documentos do processo"
            elif status in ("CONFORME", "REVISAR"):
                motivo = "conformidade declarada sem trecho do documento que a comprove"
            else:
                item["observacao_conferencia"] = ("Apontamento de ausência no documento: "
                                                  "conferir manualmente.")

        if motivo:
            item["motivo_descarte"] = motivo
            descartados.append(item)
        else:
            confirmados.append(item)

    resultado["itens"] = confirmados
    resultado["itens_descartados"] = descartados
    stats["confirmados"] = len(confirmados)
    stats["descartados"] = len(descartados)
    return stats


# ----------------------------------------------------------------------
# Texto final da Nota (mesma estrutura de 6 seções do relatório anterior)
# ----------------------------------------------------------------------
_ROTULO_STATUS = {"CONFORME": "Conforme", "NAO_CONFORME": "Não conforme", "NAO_VERIFICAVEL": "Não verificável",
                  "REVISAR": "Revisar"}
_CLASSIFICACAO = {
    "ALTA": "🟢 ALTA ADERÊNCIA: Processo segue integralmente os modelos.",
    "MEDIA": "🟡 MÉDIA ADERÊNCIA: Processo possui divergências pontuais.",
    "BAIXA": "🔴 BAIXA ADERÊNCIA: Processo utiliza modelos próprios/obsoletos ou descumpre diretriz de internalização.",
}


def _cit(rotulo, pagina, trecho):
    ref = f"{rotulo}, pág. {pagina}" if pagina else rotulo
    return f'[{ref}] "{trecho.strip()}"'


def montar_texto_nota(resultado, capitulo_cod, capitulo, ausentes, stats, documentos_cortados=False):
    ident = resultado.get("identificacao", {}) or {}
    linhas = [
        "1. IDENTIFICAÇÃO DO PROCESSO",
        f"Organização Militar (OM): {ident.get('om') or 'não informado'}",
        f"UASG: {ident.get('uasg') or 'não informado'}",
        f"Objeto: {ident.get('objeto') or 'não informado'}",
        f"Cronograma: Publicado em {ident.get('data_publicacao') or 'não informado'} | "
        f"Fase de lances em {ident.get('data_lances') or 'não informado'}",
        f"Referência Normativa: Manual PADRONIZAR, Capítulo {capitulo_cod} - {capitulo['titulo']}; Lei nº 14.133/2021.",
        "",
        "2. OBSERVAÇÃO DE ALINHAMENTO NORMATIVO",
        (resultado.get("alinhamento_normativo") or "Sem observações.").strip(),
    ]
    if ausentes:
        linhas.append(f"Documentos não localizados no processo: {', '.join(ausentes)}. "
                      f"Os itens que dependem deles foram registrados como não verificáveis.")
    if documentos_cortados:
        linhas.append("Atenção: parte dos documentos não pôde ser enviada à análise por limite de volume.")

    itens = resultado.get("itens", [])
    linhas += ["", "3. ANÁLISE DE CONFORMIDADE DOCUMENTAL"]
    linhas += _bloco_itens([i for i in itens if i.get("topico") == "Aderência aos Modelos"])
    linhas += ["", "4. ANÁLISE DE CONFORMIDADE ADMINISTRATIVA"]
    linhas += _bloco_itens([i for i in itens if i.get("topico") != "Aderência aos Modelos"])

    linhas += ["", "5. RECOMENDAÇÕES PARA ADEQUAÇÃO (PLANO DE MELHORIA)"]
    recs = [r for r in (resultado.get("recomendacoes") or []) if (r or "").strip()]
    linhas += [f"{n}. {r.strip()}" for n, r in enumerate(recs, start=1)] or ["Sem recomendações."]

    linhas += ["", "6. CLASSIFICAÇÃO GERAL DE ADERÊNCIA"]
    linhas.append(_CLASSIFICACAO.get(str(resultado.get("classificacao", "")).upper(),
                                     "Classificação não informada pela análise."))

    contagem = {s: sum(1 for i in itens if i["status"] == s) for s in STATUS_VALIDOS}
    linhas += ["", "7. CONFERÊNCIA AUTOMÁTICA DE EVIDÊNCIAS",
               f"Achados analisados: {stats['total']} | confirmados com evidência localizada: "
               f"{stats['confirmados']} | descartados por falta de evidência: {stats['descartados']}"
               + (f" | recuperados após pedido de correção dos trechos: {stats['recuperados']}"
                  if stats.get("recuperados") else "")
               + (f" | itens das regras fixas do código: {stats['regras_fixas']}"
                  if stats.get("regras_fixas") else "") + ".",
               f"Resultado por item: {contagem['CONFORME']} conforme, {contagem['NAO_CONFORME']} não conforme, "
               f"{contagem['REVISAR']} a revisar, {contagem['NAO_VERIFICAVEL']} não verificável "
               f"({len(TOPICOS)} tópicos cobertos)."]
    if contagem["REVISAR"]:
        linhas.append("Itens \"Revisar\": pontos em que o documento pode divergir do Manual, apontados pela segunda "
                      "checagem independente ou pelas regras fixas do código (ver \"Obs.\" de cada item); "
                      "exigem decisão do analisador.")
    if stats["descartados"]:
        linhas.append("A classificação acima foi atribuída antes da conferência e deve ser revista "
                      "considerando os achados descartados abaixo:")
        for i in resultado.get("itens_descartados", []):
            linhas.append(f"- {i.get('topico') or 'Item'}: {(i.get('analise') or '').strip()} "
                          f"(motivo: {i.get('motivo_descarte')})")
    linhas.append("Documento gerado automaticamente como apoio à análise administrativa; requer revisão humana.")
    return "\n".join(linhas)


def _bloco_itens(itens):
    if not itens:
        return ["Nenhum item com evidência suficiente para registro."]
    saida = []
    for i in itens:
        cab = f"{i.get('topico') or 'Item'} — {_ROTULO_STATUS.get(i['status'], i['status'])}"
        if i.get("item_manual"):
            cab += f" (Manual, item {i['item_manual']})"
        saida.append(cab)
        saida.append((i.get("analise") or "").strip())
        if i["status"] != "NAO_VERIFICAVEL":
            if (i.get("trecho_manual") or "").strip():
                saida.append("Manual: " + _cit("MANUAL", i.get("pagina_manual"), i["trecho_manual"]))
            if (i.get("trecho_documento") or "").strip():
                saida.append("Processo: " + _cit(i.get("documento") or "DOC", i.get("pagina_documento"),
                                                 i["trecho_documento"]))
        if i.get("observacao_conferencia"):
            saida.append(f"Obs.: {i['observacao_conferencia']}")
        saida.append("")
    return saida


_ROTULO_CHECKLIST = {"NAO_CONFORME": "Não conforme", "REVISAR": "Revisar", "CONFORME": "Conforme",
                     "NAO_APLICAVEL": "Não se aplica"}


def montar_anexo_checklist(itens, capitulo_cod="6.5"):
    """Texto do anexo "Checklist por regra" (gerado por checklist_rag.py). Não conformes e itens a revisar
    vêm primeiro, com evidência; os conformes, de forma resumida."""
    cont = {s: sum(1 for i in itens if i["status"] == s) for s in _ROTULO_CHECKLIST}
    linhas = [
        f"ANEXO - CHECKLIST POR REGRA DO MANUAL (CAPÍTULO {capitulo_cod})",
        f"Cada uma das {len(itens)} regras do capítulo verificáveis na fase de planejamento foi conferida "
        "separadamente: o sistema buscou no ETP, no TR e no Edital os trechos mais relacionados à regra e a análise "
        "considerou apenas esses trechos. Toda citação foi conferida no texto do documento, e os itens conformes "
        "passaram por uma segunda checagem independente. Regras já tratadas no corpo da Nota por verificação "
        "automática (critério de julgamento, áreas verdes, modelo misto e produtividade) não se repetem aqui.",
        "\"Revisar\" significa que não foi possível confirmar o atendimento com os trechos localizados: a informação "
        "pode existir em outra parte do processo. Não equivale a descumprimento.",
        f"Resultado: {cont['NAO_CONFORME']} não conforme, {cont['REVISAR']} a revisar, {cont['CONFORME']} conforme, "
        f"{cont['NAO_APLICAVEL']} não se aplica.",
        "",
    ]
    for status in ("NAO_CONFORME", "REVISAR", "NAO_APLICAVEL", "CONFORME"):
        grupo = [i for i in itens if i["status"] == status]
        if not grupo:
            continue
        linhas.append(f"{_ROTULO_CHECKLIST[status].upper()} ({len(grupo)})")
        for i in grupo:
            linhas.append(f"Item {i['item']} (Manual, pág. {i['pagina_manual']}) — {_ROTULO_CHECKLIST[status]}")
            if i.get("motivo"):
                linhas.append(i["motivo"])
            if i.get("trecho") and i.get("documento"):
                linhas.append("Processo: " + _cit(i["documento"], i.get("pagina"), i["trecho"]))
            if i.get("obs"):
                linhas.append(f"Obs.: {i['obs']}")
            linhas.append("")
    return "\n".join(linhas).rstrip()


def montar_texto_nao_aplicavel(objeto, justificativa):
    return "\n".join([
        "1. IDENTIFICAÇÃO DO PROCESSO",
        f"Objeto: {objeto or 'não informado'}",
        "",
        "2. OBSERVAÇÃO DE ALINHAMENTO NORMATIVO",
        "O objeto desta contratação não é contemplado por nenhum capítulo do Manual PADRONIZAR "
        "disponível para a análise (capítulos: " + ", ".join(
            f"{c} {i['titulo']}" for c, i in CAPITULOS_MANUAL.items()) + ").",
        f"Fundamentação da triagem: {justificativa or 'não informada'}",
        "",
        "6. CLASSIFICAÇÃO GERAL DE ADERÊNCIA",
        "⚪ NÃO APLICÁVEL: não há modelo padronizado para comparação.",
        "",
        "Documento gerado automaticamente como apoio à análise administrativa; requer revisão humana.",
    ])

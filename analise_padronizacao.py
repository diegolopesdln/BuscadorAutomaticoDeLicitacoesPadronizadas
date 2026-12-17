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

STATUS_VALIDOS = ("CONFORME", "NAO_CONFORME", "NAO_VERIFICAVEL")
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
        partes, por_pagina = [], {}
        for ini, fim in info["paginas"]:
            for n in range(ini, min(fim, len(paginas)) + 1):
                partes.append(f"[MANUAL - pág. {n}]\n{paginas[n - 1]}")
                por_pagina[n] = normalizar_texto(paginas[n - 1])
        capitulos[cod] = {**info, "texto": "\n\n".join(partes), "por_pagina": por_pagina,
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
                     "normalizado": " ".join(por_pagina.values())})
    return docs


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
            elif status == "CONFORME":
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
_ROTULO_STATUS = {"CONFORME": "Conforme", "NAO_CONFORME": "Não conforme", "NAO_VERIFICAVEL": "Não verificável"}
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
    linhas += _bloco_itens([i for i in itens if (i.get("topico") or "").lower().startswith("ader")])
    linhas += ["", "4. ANÁLISE DE CONFORMIDADE ADMINISTRATIVA"]
    linhas += _bloco_itens([i for i in itens if not (i.get("topico") or "").lower().startswith("ader")])

    linhas += ["", "5. RECOMENDAÇÕES PARA ADEQUAÇÃO (PLANO DE MELHORIA)"]
    recs = [r for r in (resultado.get("recomendacoes") or []) if (r or "").strip()]
    linhas += [f"{n}. {r.strip()}" for n, r in enumerate(recs, start=1)] or ["Sem recomendações."]

    linhas += ["", "6. CLASSIFICAÇÃO GERAL DE ADERÊNCIA"]
    linhas.append(_CLASSIFICACAO.get(str(resultado.get("classificacao", "")).upper(),
                                     "Classificação não informada pela análise."))

    linhas += ["", "7. CONFERÊNCIA AUTOMÁTICA DE EVIDÊNCIAS",
               f"Achados analisados: {stats['total']} | confirmados com evidência localizada: "
               f"{stats['confirmados']} | descartados por falta de evidência: {stats['descartados']}."]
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

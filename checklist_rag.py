"""
PROTÓTIPO - Checklist por regra com busca nos documentos (RAG).

Em vez de enviar o processo inteiro e pedir uma análise geral, este módulo:
  1. extrai do capítulo 6.5 do Manual as regras verificáveis na fase de planejamento;
  2. divide o ETP, o TR e o Edital em trechos e os indexa (busca por palavras + embeddings do Gemini);
  3. para cada regra, recupera os trechos mais parecidos e faz à IA uma pergunta estreita;
  4. confere no código se a citação devolvida existe nos trechos.

"Não localizado" nunca vira "Não conforme": a busca pode ter falhado, então vira "Revisar".
Não é chamado pelo robô diário. Uso: python checklist_rag.py <pasta_local_ou_pickle>
"""
import os
import re
import json
import math
import hashlib
from collections import Counter

import google.generativeai as genai

import analise_padronizacao as ap
import auditor_inteligente as aud

MODELO_EMBEDDING = "models/gemini-embedding-001"
PASTA_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache_embeddings")
PALAVRAS_POR_TRECHO, PASSO = 120, 90
TRECHOS_POR_REGRA = 6
REGRAS_POR_CHAMADA = 6

# Regras do 6.5 verificáveis no ETP/TR/Edital (fase de planejamento).
# Ficam de fora: definições, fiscalização/encerramento (fase de execução) e as que já têm regra fixa
# no código (6.5.7, 6.5.18, 6.5.27, 6.5.28, 6.5.36, 6.5.37 e 6.5.39, a exceção ao modelo misto).
REGRAS_VERIFICAVEIS = [
    "6.5.4", "6.5.5", "6.5.8", "6.5.9", "6.5.11", "6.5.12", "6.5.13", "6.5.14", "6.5.17", "6.5.19",
    "6.5.23", "6.5.24", "6.5.25", "6.5.26", "6.5.30", "6.5.31", "6.5.32", "6.5.34", "6.5.38",
    "6.5.42", "6.5.46", "6.5.48", "6.5.49", "6.5.50", "6.5.52", "6.5.53", "6.5.54", "6.5.55", "6.5.57",
    "6.5.58", "6.5.59", "6.5.60", "6.5.62", "6.5.65", "6.5.67", "6.5.69", "6.5.72", "6.5.73", "6.5.74",
    "6.5.76",
]
PAGINAS_CAPITULO_65 = (39, 60)

SYSTEM_CHECKLIST = """
Você verifica, regra por regra, se um processo de contratação de limpeza e conservação do COMAER atende ao
Manual PADRONIZAR. Para cada regra você recebe o texto da regra e os TRECHOS do processo recuperados por busca
(com documento e página). Use SOMENTE esses trechos; não use conhecimento externo.

Para cada regra, responda:
- "ATENDE": os trechos mostram que o processo cumpre a regra.
- "NAO_ATENDE": os trechos mostram que o processo faz algo contrário à regra.
- "NAO_LOCALIZADO": os trechos não permitem concluir (a busca pode não ter trazido a parte certa).
- "NAO_SE_APLICA": a regra trata de situação que não existe neste processo (ex.: áreas hospitalares,
  ranchos, áreas educacionais), e os trechos mostram isso.

Em ATENDE e NAO_ATENDE, "trecho" deve ser COPIADO LITERALMENTE de um dos trechos recebidos (8 a 40 palavras),
e "ref" deve ser o rótulo desse trecho (ex.: "T12"). Em "motivo", uma frase objetiva.
Responda SOMENTE com JSON: {"regras": [{"item": "6.5.x", "veredito": "...", "ref": "Tn", "trecho": "...",
"motivo": "..."}]}
"""


# ----------------------------------------------------------------------
# 1) Regras do Manual
# ----------------------------------------------------------------------
_RE_SUBSECAO = re.compile(r'(?:Subseção|Seção) [IVXL]+ ?[-–] ?(.+?)(?= 6\.5\.\d|$)')


def _consulta(regra):
    """Texto de busca da regra: título da subseção do Manual + primeira frase (a obrigação principal).
    O título traz o vocabulário do assunto (ex.: "Da Qualificação Técnica"), que o documento costuma usar."""
    corpo = re.sub(r'^6\.5\.\d+ ', '', regra["texto"])
    frase = re.split(r'(?<=[a-z\)])\. (?=[A-Z])', corpo)[0]
    return f'{regra.get("secao", "")} {frase}'.strip()


def extrair_regras(manual):
    """{"6.5.12": {"texto", "pagina", "secao"}} para as regras de REGRAS_VERIFICAVEIS."""
    regras, secao = {}, ""
    for n in range(PAGINAS_CAPITULO_65[0], PAGINAS_CAPITULO_65[1] + 1):
        texto = re.sub(r'\s+', ' ', manual["paginas"][n - 1])
        texto = re.sub(r'Documento: Manual 6\.5 do SISADM.*?Hash MD5: \w+', ' ', texto)
        for parte in re.split(r'(?=\b6\.5\.\d{1,3}\b(?!\.\d))', texto):
            m = re.match(r'(6\.5\.\d+) ', parte)
            if m and m.group(1) not in regras:
                regras[m.group(1)] = {"texto": parte.strip(), "pagina": n, "secao": secao}
            # títulos de subseção no fim do item valem para os itens seguintes
            for s in _RE_SUBSECAO.finditer(parte):
                secao = s.group(1).strip()
            if m and m.group(1) in regras:
                regras[m.group(1)]["texto"] = _RE_SUBSECAO.sub("", regras[m.group(1)]["texto"]).strip()
            elif not m and regras and parte.strip():
                # continuação do último item na página seguinte
                ultimo = list(regras)[-1]
                if n > regras[ultimo]["pagina"] and len(regras[ultimo]["texto"]) < 1500:
                    regras[ultimo]["texto"] += " " + parte.strip()
    return {c: regras[c] for c in REGRAS_VERIFICAVEIS if c in regras}


# ----------------------------------------------------------------------
# 2) Índice dos documentos do processo
# ----------------------------------------------------------------------
_RE_CABECALHO = re.compile(r'Documento: .{0,160}?Hash MD5: ?[0-9a-fA-F]{32}|\b\d{1,3} de \d{1,3}\b|'
                           r'Página \d{1,3}/\d{1,3}')


def limpar_pagina(bruto):
    """Remove cabeçalhos e rodapés repetidos (ex.: "Documento: ... Hash MD5: ...") que poluem a busca."""
    return re.sub(r'\s+', ' ', _RE_CABECALHO.sub(' ', re.sub(r'\s+', ' ', bruto))).strip()


def dividir_em_trechos(docs):
    trechos = []
    for d in docs:
        if d["tipo"] not in ("ETP", "TR", "EDITAL"):
            continue
        for pag, bruto in sorted(d.get("paginas_brutas", {}).items()):
            palavras = limpar_pagina(bruto).split()
            for ini in range(0, max(len(palavras) - 30, 1), PASSO):
                bloco = " ".join(palavras[ini:ini + PALAVRAS_POR_TRECHO])
                if len(bloco.split()) >= 15:
                    trechos.append({"id": f"T{len(trechos) + 1}", "documento": d["rotulo"], "pagina": pag,
                                    "texto": bloco})
    return trechos


_STOP = set("a o as os de da do das dos e em no na nos nas para por com que se ao aos um uma ou como "
            "pela pelo pelas pelos sua seu suas seus ser sera serao deve devera deverao este esta "
            "isso nao mais quando".split())


def _tokens(texto):
    return [t for t in ap.normalizar_texto(texto).split() if len(t) > 2 and t not in _STOP]


class IndiceBM25:
    def __init__(self, textos, k1=1.4, b=0.75):
        self.docs = [Counter(_tokens(t)) for t in textos]
        self.tam = [sum(d.values()) for d in self.docs]
        self.media = sum(self.tam) / max(len(self.tam), 1)
        df = Counter(t for d in self.docs for t in d)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.k1, self.b = k1, b

    def pontuar(self, consulta):
        q = set(_tokens(consulta))
        notas = []
        for d, tam in zip(self.docs, self.tam):
            s = 0.0
            for t in q:
                f = d.get(t)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * tam / self.media))
            notas.append(s)
        return notas


def _embeddings(textos, tipo):
    """Embeddings do Gemini com cache em disco (o mesmo texto não é enviado duas vezes)."""
    os.makedirs(PASTA_CACHE, exist_ok=True)
    chaves = [hashlib.sha1(f"{tipo}|{t}".encode("utf-8")).hexdigest() for t in textos]
    resultado, faltando = {}, []
    for k, t in zip(chaves, textos):
        arq = os.path.join(PASTA_CACHE, k + ".json")
        if os.path.exists(arq):
            with open(arq, encoding="utf-8") as f:
                resultado[k] = json.load(f)
        else:
            faltando.append((k, t))
    for i in range(0, len(faltando), 100):
        lote = faltando[i:i + 100]
        resp = genai.embed_content(model=MODELO_EMBEDDING, content=[t for _, t in lote], task_type=tipo)
        for (k, _), vetor in zip(lote, resp["embedding"]):
            resultado[k] = vetor
            with open(os.path.join(PASTA_CACHE, k + ".json"), "w", encoding="utf-8") as f:
                json.dump(vetor, f)
    return [resultado[k] for k in chaves]


def _cosseno(a, b):
    num = sum(x * y for x, y in zip(a, b))
    return num / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)) or 1)


def recuperar(regras, trechos, usar_embeddings=True):
    """Para cada regra, os TRECHOS_POR_REGRA trechos mais relevantes (fusão BM25 + embeddings, por RRF)."""
    bm25 = IndiceBM25([t["texto"] for t in trechos])
    vet_trechos = vet_regras = None
    if usar_embeddings:
        try:
            vet_trechos = _embeddings([t["texto"] for t in trechos], "retrieval_document")
            vet_regras = _embeddings([_consulta(r) for r in regras.values()], "retrieval_query")
        except Exception as e:  # sem embeddings, segue só com a busca por palavras
            print(f"   ⚠️ Embeddings indisponíveis ({e}); usando só busca por palavras.")
    saida = {}
    for n, (cod, regra) in enumerate(regras.items()):
        rankings = [sorted(range(len(trechos)), key=lambda i, s=bm25.pontuar(_consulta(regra)): -s[i])]
        if vet_trechos:
            sims = [_cosseno(vet_regras[n], v) for v in vet_trechos]
            rankings.append(sorted(range(len(trechos)), key=lambda i: -sims[i]))
        fusao = Counter()
        for ranking in rankings:
            for pos, i in enumerate(ranking[:30]):
                fusao[i] += 1 / (60 + pos)
        saida[cod] = [trechos[i] for i, _ in fusao.most_common(TRECHOS_POR_REGRA)]
    return saida


# ----------------------------------------------------------------------
# 3) Perguntas regra a regra + conferência
# ----------------------------------------------------------------------
_STATUS = {"ATENDE": "CONFORME", "NAO_ATENDE": "NAO_CONFORME", "NAO_LOCALIZADO": "REVISAR",
           "NAO_SE_APLICA": "NAO_APLICAVEL"}


def avaliar(regras, recuperados, nome="processo"):
    itens = []
    codigos = list(regras)
    for i in range(0, len(codigos), REGRAS_POR_CHAMADA):
        lote = codigos[i:i + REGRAS_POR_CHAMADA]
        partes = []
        for cod in lote:
            bloco = "\n".join(f'[{t["id"]} | {t["documento"]}, pág. {t["pagina"]}] {t["texto"]}'
                              for t in recuperados[cod])
            partes.append(f"REGRA {cod}: {regras[cod]['texto']}\nTRECHOS DO PROCESSO:\n{bloco}")
        resposta = aud._chamar_gemini("\n\n=====\n\n".join(partes), SYSTEM_CHECKLIST, nome)
        try:
            dados = {r.get("item"): r for r in ap.extrair_json(resposta).get("regras", [])} if resposta else {}
        except (ValueError, json.JSONDecodeError):
            dados = {}
        for cod in lote:
            r = dados.get(cod) or {}
            veredito = str(r.get("veredito", "NAO_LOCALIZADO")).upper().replace("Ã", "A").replace(" ", "_")
            status = _STATUS.get(veredito, "REVISAR")
            item = {"item": cod, "status": status, "motivo": (r.get("motivo") or "").strip(),
                    "trecho": (r.get("trecho") or "").strip(), "documento": "", "pagina": None,
                    "regra": regras[cod]["texto"], "pagina_manual": regras[cod]["pagina"], "obs": ""}
            if not r:
                item["obs"] = "A IA não respondeu sobre esta regra."
            if status in ("CONFORME", "NAO_CONFORME", "NAO_APLICAVEL"):
                # a citação precisa existir em um dos trechos recuperados para esta regra
                achado = next((t for t in recuperados[cod]
                               if ap.trecho_presente(item["trecho"], ap.normalizar_texto(t["texto"]))), None)
                if achado:
                    item["documento"], item["pagina"] = achado["documento"], achado["pagina"]
                else:
                    item["obs"] = f"Citação não localizada nos trechos (veredito original: {veredito})."
                    item["status"] = "REVISAR"
            itens.append(item)
    return itens


def segunda_checagem(itens, docs, capitulo, nome):
    """Os "Conforme" passam pela mesma checagem independente da Nota (auditor_inteligente._segunda_checagem):
    uma citação que existe mas não prova a regra vira "Revisar"."""
    conformes = [i for i in itens if i["status"] == "CONFORME"]
    adaptados = [{"topico": i["item"], "status": "CONFORME", "trecho_manual": i["regra"][:600],
                  "trecho_documento": i["trecho"], "documento": i["documento"],
                  "pagina_documento": i["pagina"], "pagina_manual": i["pagina_manual"],
                  "observacao_conferencia": ""} for i in conformes]
    mudaram = aud._segunda_checagem({"itens": adaptados}, nome, docs, capitulo)
    for original, adaptado in zip(conformes, adaptados):
        if adaptado["status"] != "CONFORME" or "não realizada" in adaptado["observacao_conferencia"]:
            original["status"] = adaptado["status"]
            original["obs"] = adaptado["observacao_conferencia"].strip()
    return mudaram


def checklist(manual, docs, nome="processo", usar_embeddings=True):
    regras = extrair_regras(manual)
    trechos = dividir_em_trechos(docs)
    print(f"   📚 {len(regras)} regras verificáveis | {len(trechos)} trechos indexados")
    recuperados = recuperar(regras, trechos, usar_embeddings)
    itens = avaliar(regras, recuperados, nome)
    mudaram = segunda_checagem(itens, docs, manual["capitulos"]["6.5"], nome)
    if mudaram:
        print(f"   🔁 Segunda checagem: {mudaram} regra(s) \"Conforme\" passaram a \"Revisar\".")
    return itens, recuperados


if __name__ == "__main__":
    import sys
    import pickle
    caminho = sys.argv[1]
    if caminho.endswith(".pkl"):
        lote = pickle.load(open(caminho, "rb"))
    else:
        lote = []
        for arq in sorted(os.listdir(caminho)):
            ok, tipo = aud.classificar_documento(arq, b"")
            if ok:
                lote.append((arq, open(os.path.join(caminho, arq), "rb").read(), tipo))
    itens, _ = checklist(aud.carregar_manual(), ap.preparar_documentos(lote), os.path.basename(caminho))
    for i in itens:
        print(f"{i['item']:8} {i['status']:14} {i['motivo'][:90]}")

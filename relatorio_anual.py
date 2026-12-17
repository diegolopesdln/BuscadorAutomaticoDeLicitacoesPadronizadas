"""
gerar_relatorio_anual.py
-------------------------
Script AVULSO (não roda automaticamente com o orquestrador.py) para gerar uma planilha
Excel (.xlsx) com TODAS as licitações publicadas pelas UASGs do COMAER no PNCP.

Por padrão, o período vai de 01/01 do ano corrente até a data atual (ou o último dia
útil, se hoje for fim de semana) - mas é possível informar um período customizado
com --inicio e --fim.

Diferente do robô diário: aqui não há filtro por objeto padronizado - traz TODAS as
licitações (qualquer objeto), com paginação completa da API do PNCP.

Como rodar (todas as UASGs, período padrão: 01/01 do ano até hoje/último dia útil):
    python gerar_relatorio_anual.py

Como rodar para UASG(s) específica(s) - ex: só o CAE (120195):
    python gerar_relatorio_anual.py --uasgs 120195

Várias UASGs de uma vez (separadas por vírgula, sem espaço):
    python gerar_relatorio_anual.py --uasgs 120195,120001

Período customizado (todas as UASGs), datas no formato DD/MM/AAAA:
    python gerar_relatorio_anual.py --inicio 01/08/2026 --fim 10/08/2026

Período customizado + UASGs específicas:
    python gerar_relatorio_anual.py --uasgs 120195,120001 --inicio 01/08/2026 --fim 10/08/2026

Observação: se apenas --inicio ou apenas --fim for informado, o outro extremo usa o
padrão (01/01 do ano corrente para início; hoje/último dia útil para fim).

Dependência extra (se ainda não tiver): pip install openpyxl
"""

import argparse
import json
import os
import sys
import time
import requests
from datetime import datetime, timedelta

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

# Reaproveita a lista de UASGs e a tabela de modalidades já mantidas no projeto principal
from buscador_pncp import NOMES_UASG, MODALIDADES_CONTRATACAO

CNPJ_COMAER = "00394429000100"

# As 12 UASGs subordinadas à DIRAD. Usado para filtrar automaticamente NOMES_UASG
# (que contém TODAS as UASGs do COMAER) apenas para essas unidades, sem precisar
# saber os códigos de cor.
UNIDADES_DIRAD = [
    "CAE", "GAP-AF", "GAP-BE", "GAP-BR", "GAP-CO", "GAP-DF",
    "GAP-GL", "GAP-LS", "GAP-MN", "GAP-RF", "GAP-RJ", "GAP-SP",
]


def obter_uasgs_dirad():
    """Filtra NOMES_UASG (todas as UASGs do COMAER) para retornar apenas as 12
    unidades subordinadas à DIRAD, na ordem de UNIDADES_DIRAD.
    Retorna um dict {codigo_uasg: nome_unidade}.

    Casa cada token de UNIDADES_DIRAD com o nome da unidade em NOMES_UASG,
    de forma insensível a maiúsculas/minúsculas. Se algum token não for
    encontrado, ele é simplesmente omitido do resultado (mas o chamador pode
    conferir len(resultado) < 12 para detectar isso)."""
    resultado = {}
    for token in UNIDADES_DIRAD:
        for codigo, nome in NOMES_UASG.items():
            if token.upper() in nome.upper():
                resultado[codigo] = nome
                break
    return resultado


def obter_data_final():
    """Retorna a data atual, exceto se hoje for sábado ou domingo,
    caso em que retorna a última sexta-feira (último dia útil).

    Observação: trata apenas fins de semana, não feriados nacionais/da
    Aeronáutica. Se o script rodar num dia útil após um feriado, ele
    considera esse dia como data final normalmente (o PNCP apenas não
    terá novas publicações do feriado, sem causar erro)."""
    hoje = datetime.now()
    dia_semana = hoje.weekday()  # 0=segunda ... 5=sábado, 6=domingo

    if dia_semana == 5:      # sábado -> volta 1 dia (sexta-feira)
        return hoje - timedelta(days=1)
    elif dia_semana == 6:    # domingo -> volta 2 dias (sexta-feira)
        return hoje - timedelta(days=2)
    else:                    # segunda a sexta -> usa a data de hoje
        return hoje


def parse_data_br(texto):
    """Converte uma data no formato DD/MM/AAAA (string) para um objeto datetime.
    Lança ValueError com mensagem clara se o formato for inválido."""
    try:
        return datetime.strptime(texto, "%d/%m/%Y")
    except ValueError:
        raise ValueError(
            f"Data inválida: '{texto}'. Use o formato DD/MM/AAAA, ex: 01/08/2026."
        )


MAX_TENTATIVAS = 5

URL_BASE_CONSULTA = "https://pncp.gov.br/api/consulta/v1"

# Endpoints de DETALHE de uma contratação específica (itens, resultados) vivem
# num namespace diferente do de LISTAGEM por período. Testes ao vivo mostraram
# 404 consistente em /api/consulta/v1/orgaos/.../itens (rota inexistente nesse
# namespace), então o principal passou a ser /api/pncp/v1 - mas como isso não
# está 100% documentado, cada função tenta os dois automaticamente.
URLS_BASE_ORGAOS = [
    "https://pncp.gov.br/api/pncp/v1",
    "https://pncp.gov.br/api/consulta/v1",
]


def verificar_saude_pncp(timeout=12):
    """Faz uma checagem rápida (uma única tentativa, sem retry) para saber se a
    API de consulta do PNCP está respondendo, ANTES de gastar minutos tentando
    todas as modalidades/UASGs.

    Usa o endpoint /v1/contratacoes/proposta (janela curta, só exige 'dataFinal'
    e 'pagina') em vez do /v1/contratacoes/publicacao - a própria documentação do
    PNCP recomenda endpoints de janela curta para health-check, já que o de
    publicação é mais lento e mais sujeito a timeout mesmo com a API saudável.

    Retorna (saudavel: bool, detalhe: str)."""
    params = {
        "dataFinal": datetime.now().strftime("%Y%m%d"),
        "pagina": 1,
        "tamanhoPagina": 10,
    }
    try:
        r = requests.get(
            f"{URL_BASE_CONSULTA}/contratacoes/proposta",
            params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout,
        )
    except requests.exceptions.RequestException as e:
        return False, f"erro de rede ({type(e).__name__}): {e}"

    if r.status_code in (200, 204):
        return True, f"HTTP {r.status_code}"
    if r.status_code in (429, 500, 502, 503, 504):
        return False, f"HTTP {r.status_code} (API indisponível/instável)"
    # Outros códigos (400, 422, etc.) não indicam necessariamente que a API está
    # fora do ar - podem ser erro de parâmetro nosso - mas nesse endpoint fixo e
    # simples isso não é esperado; trata como inconclusivo, não bloqueia a busca.
    return True, f"HTTP {r.status_code} (inconclusivo, seguindo em frente)"


def buscar_licitacoes_periodo(uasg, nome_unidade, codigo_modalidade, data_inicial, data_final):
    """Busca TODAS as páginas de licitações de uma UASG, numa modalidade específica, no período informado.
    Trata com espera progressiva (backoff): limite de requisições (429), instabilidade
    do banco de dados do PNCP (500/502/503/504) e timeouts de rede.
    Retorna (lista_de_resultados, coleta_completa: bool)."""
    resultados = []
    pagina = 1
    tentativas = 0

    while True:
        params = {
            "dataInicial": data_inicial,
            "dataFinal": data_final,
            "codigoModalidadeContratacao": codigo_modalidade,
            "codigoUnidadeAdministrativa": uasg,
            "cnpj": CNPJ_COMAER,
            "pagina": pagina,
        }
        try:
            r = requests.get(
                "https://pncp.gov.br/api/consulta/v1/contratacoes/publicacao",
                params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=90,
            )
        except requests.exceptions.RequestException as e:
            tentativas += 1
            if tentativas > MAX_TENTATIVAS:
                print(f"      🛑 pág {pagina}: erro de rede persistente após {MAX_TENTATIVAS} tentativas — {e}")
                return resultados, False
            espera = 10 * tentativas
            print(f"      ⏳ erro de rede ({type(e).__name__}). Aguardando {espera}s (tentativa {tentativas}/{MAX_TENTATIVAS})...")
            time.sleep(espera)
            continue  # tenta a mesma página de novo

        if r.status_code == 200:
            tentativas = 0
            corpo = r.json()
            dados = corpo.get("data", [])
            resultados.extend(dados)

            total_paginas = corpo.get("totalPaginas", 1)
            if pagina >= total_paginas or not dados:
                break
            pagina += 1
            time.sleep(1.0)  # respeito à API entre páginas

        elif r.status_code == 204:
            break  # sem resultados, encerra sem erro

        elif r.status_code in (429, 500, 502, 503, 504):
            tentativas += 1
            if tentativas > MAX_TENTATIVAS:
                print(f"      🛑 pág {pagina}: HTTP {r.status_code} persistente após {MAX_TENTATIVAS} tentativas — desistindo de {nome_unidade}.")
                return resultados, False
            espera = 15 * tentativas  # backoff crescente: 15s, 30s, 45s...
            print(f"      ⏳ HTTP {r.status_code} (instabilidade do PNCP). Aguardando {espera}s (tentativa {tentativas}/{MAX_TENTATIVAS})...")
            time.sleep(espera)
            # não incrementa 'pagina' - tenta a mesma página de novo

        else:
            print(f"      ⚠️ pág {pagina}: HTTP {r.status_code} - {r.text[:200]}")
            return resultados, False

    return resultados, True


def buscar_itens_contratacao(cnpj, ano, sequencial, max_tentativas=2):
    """Busca os itens de UMA contratação específica (endpoint de detalhe, não de
    listagem por período). Usa poucas tentativas (max_tentativas) porque esta
    função é chamada uma vez POR CONTRATAÇÃO - com muitas licitações, um retry
    tão agressivo quanto o de buscar_licitacoes_periodo tornaria a busca de
    itens proibitivamente lenta.

    Tenta as bases em URLS_BASE_ORGAOS, na ordem, e usa a primeira que não
    devolver 404 (ou seja, que existir). Isso protege contra a incerteza sobre
    qual namespace da API hospeda esse endpoint de detalhe.

    Retorna (itens: list, sucesso: bool, motivo_falha: str|None)."""
    ultimo_motivo = None
    for base in URLS_BASE_ORGAOS:
        url = f"{base}/orgaos/{cnpj}/compras/{ano}/{sequencial}/itens"
        tentativas = 0
        while True:
            try:
                r = requests.get(
                    url, params={"pagina": 1, "tamanhoPagina": 500},
                    headers={"User-Agent": "Mozilla/5.0"}, timeout=30,
                )
            except requests.exceptions.RequestException as e:
                tentativas += 1
                if tentativas > max_tentativas:
                    ultimo_motivo = f"erro de rede ({type(e).__name__})"
                    break
                time.sleep(5 * tentativas)
                continue

            if r.status_code == 200:
                corpo = r.json()
                # A API pode devolver uma lista direta OU um envelope com 'data' -
                # trata os dois formatos defensivamente.
                if isinstance(corpo, list):
                    return corpo, True, None
                return corpo.get("data", []), True, None

            if r.status_code == 204:
                return [], True, None  # contratação sem itens cadastrados

            if r.status_code == 404:
                # Rota não existe nesta base - tenta a próxima base da lista,
                # sem gastar as tentativas de retry (404 não é instabilidade).
                ultimo_motivo = "HTTP 404"
                break

            if r.status_code in (429, 500, 502, 503, 504):
                tentativas += 1
                if tentativas > max_tentativas:
                    ultimo_motivo = f"HTTP {r.status_code} persistente"
                    break
                time.sleep(5 * tentativas)
                continue

            # 400/422: provavelmente parâmetro errado - não adianta tentar outra base
            return [], False, f"HTTP {r.status_code}"

    return [], False, ultimo_motivo


def buscar_resultado_item(cnpj, ano, sequencial, numero_item, timeout=20):
    """Busca o resultado (fornecedor vencedor, valor homologado) de UM item
    específico. Chamada opcional e mais pesada - uma requisição por item.
    Falhas aqui não interrompem a busca, apenas deixam o resultado em branco.
    Tenta as bases em URLS_BASE_ORGAOS, na mesma lógica de buscar_itens_contratacao."""
    for base in URLS_BASE_ORGAOS:
        url = f"{base}/orgaos/{cnpj}/compras/{ano}/{sequencial}/itens/{numero_item}/resultados"
        try:
            r = requests.get(
                url, params={"pagina": 1},
                headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout,
            )
        except requests.exceptions.RequestException:
            continue
        if r.status_code == 404:
            continue  # tenta a próxima base
        if r.status_code != 200:
            return []
        corpo = r.json()
        return corpo if isinstance(corpo, list) else corpo.get("data", [])
    return []


def carregar_historico_status(caminho):
    """Carrega o histórico local de status de licitações já vistas em execuções
    anteriores. Retorna {} se o arquivo ainda não existir ou estiver corrompido."""
    if not os.path.exists(caminho):
        return {}
    try:
        with open(caminho, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        print(f"⚠️  Não foi possível ler o histórico de status em '{caminho}' (arquivo corrompido?). "
              f"Começando um histórico novo.")
        return {}


def salvar_historico_status(caminho, historico):
    """Salva o histórico local de status, sobrescrevendo o arquivo anterior."""
    try:
        with open(caminho, "w", encoding="utf-8") as f:
            json.dump(historico, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"⚠️  Não foi possível salvar o histórico de status em '{caminho}': {e}")


def gerar_relatorio_anual(uasgs_filtro=None, data_inicio_custom=None, data_fim_custom=None,
                           modalidades_filtro=None, pular_verificacao_saude=False,
                           com_itens=False, com_resultados_item=False,
                           caminho_historico=None):
    """Se 'uasgs_filtro' for informado (lista de códigos de UASG), processa só essas unidades.
    Caso contrário, processa todas as UASGs do COMAER.

    'data_inicio_custom' e 'data_fim_custom' (objetos datetime, opcionais) permitem
    delimitar um período customizado de busca. Se omitidos, usa o padrão:
    início = 01/01 do ano corrente | fim = hoje (ou último dia útil, se fim de semana).

    'modalidades_filtro' (lista de códigos de modalidade, opcional) permite restringir
    a busca a modalidade(s) específica(s) de MODALIDADES_CONTRATACAO. Se omitido,
    busca em todas as modalidades.

    'pular_verificacao_saude' (bool): se True, pula a checagem rápida de saúde da
    API do PNCP feita no início e vai direto para a busca completa.

    'com_itens' (bool): se True, para CADA licitação encontrada faz uma chamada
    extra à API para buscar seus itens (descrição, quantidade, valor, situação),
    e adiciona uma aba "Itens" na planilha. Mais lento (1 chamada extra por
    licitação) - desligado por padrão.

    'com_resultados_item' (bool): se True (e com_itens também True), busca
    adicionalmente o fornecedor vencedor e valor homologado de CADA item.
    Ainda mais lento (1 chamada extra por item) - desligado por padrão.

    'caminho_historico' (str, opcional): caminho do arquivo JSON usado para
    lembrar o status de cada licitação entre execuções, e sinalizar mudanças.
    Padrão: 'historico_status_pncp.json' na pasta atual."""
    if not pular_verificacao_saude:
        print("🩺 Verificando se a API do PNCP está respondendo...")
        saudavel, detalhe = verificar_saude_pncp()
        if not saudavel:
            print(f"🛑 A API do PNCP parece estar fora do ar ou muito instável agora ({detalhe}).")
            print("   Tente novamente mais tarde. Se quiser forçar a busca mesmo assim, "
                  "use pular_verificacao_saude=True (ou --pular-verificacao no CLI).")
            return None
        print(f"✅ API do PNCP respondendo normalmente ({detalhe}).\n")

    ano_atual = datetime.now().year

    data_inicio_ref = data_inicio_custom if data_inicio_custom else datetime(ano_atual, 1, 1)
    data_fim_ref = data_fim_custom if data_fim_custom else obter_data_final()

    if data_inicio_ref > data_fim_ref:
        print(f"❌ Período inválido: data de início ({data_inicio_ref.strftime('%d/%m/%Y')}) "
              f"é posterior à data final ({data_fim_ref.strftime('%d/%m/%Y')}). Encerrando.")
        return None

    data_inicial = data_inicio_ref.strftime("%Y%m%d")
    data_final = data_fim_ref.strftime("%Y%m%d")
    data_referencia = data_fim_ref  # usado no nome do arquivo e mensagens

    uasgs_para_processar = NOMES_UASG
    if uasgs_filtro:
        uasgs_para_processar = {codigo: nome for codigo, nome in NOMES_UASG.items() if codigo in uasgs_filtro}
        nao_encontrados = [codigo for codigo in uasgs_filtro if codigo not in NOMES_UASG]
        if nao_encontrados:
            print(f"⚠️  Código(s) de UASG não encontrado(s) na lista do projeto: {', '.join(nao_encontrados)}")
        if not uasgs_para_processar:
            print("❌ Nenhuma UASG válida para processar. Encerrando.")
            return None

    modalidades_para_processar = MODALIDADES_CONTRATACAO
    if modalidades_filtro:
        # O app web e o CLI enviam os códigos como texto ("6"), mas a tabela usa inteiros (6).
        modalidades_filtro = [
            int(c) if isinstance(c, str) and c.strip().isdigit() else c for c in modalidades_filtro
        ]
        modalidades_para_processar = {
            codigo: nome for codigo, nome in MODALIDADES_CONTRATACAO.items() if codigo in modalidades_filtro
        }
        modalidades_nao_encontradas = [c for c in modalidades_filtro if c not in MODALIDADES_CONTRATACAO]
        if modalidades_nao_encontradas:
            print(f"⚠️  Código(s) de modalidade não encontrado(s): {', '.join(map(str, modalidades_nao_encontradas))}")
        if not modalidades_para_processar:
            print("❌ Nenhuma modalidade válida para processar. Encerrando.")
            return None

    print(f"📅 Período: {data_inicio_ref.strftime('%d/%m/%Y')} até {data_fim_ref.strftime('%d/%m/%Y')}")
    if uasgs_filtro:
        print(f"🎯 Rodando apenas para: {', '.join(f'{n} ({c})' for c, n in uasgs_para_processar.items())}")
    if modalidades_filtro:
        print(f"📋 Modalidade(s): {', '.join(modalidades_para_processar.values())}")
    print(f"🛰️  Buscando TODAS as licitações do COMAER no PNCP - {len(modalidades_para_processar)} modalidades, "
          f"{len(uasgs_para_processar)} UASG(s) (isso pode levar vários minutos)...\n")

    todas_licitacoes = []
    uasgs_incompletas = set()
    for uasg, nome in uasgs_para_processar.items():
        print(f"   🔎 {nome} ({uasg})...")
        total_uasg = 0

        for codigo_modalidade, nome_modalidade in modalidades_para_processar.items():
            itens, completo = buscar_licitacoes_periodo(uasg, nome, codigo_modalidade, data_inicial, data_final)
            if not completo:
                uasgs_incompletas.add(f"{nome} ({nome_modalidade})")
            total_uasg += len(itens)

            for item in itens:
                cnpj_orgao = (item.get("orgaoEntidade") or {}).get("cnpj", CNPJ_COMAER)
                ano_compra = item.get("anoCompra")
                seq_compra = item.get("sequencialCompra")
                todas_licitacoes.append({
                    "numero_pncp": item.get("numeroControlePNCP") or "-",
                    "numero_licitacao": item.get("numeroCompra") or "-",
                    "numero_processo": item.get("processo") or "-",
                    "uasg": uasg,
                    "unidade": nome,
                    "objeto": item.get("objetoCompra") or "-",
                    "modalidade": item.get("modalidadeNome") or nome_modalidade,
                    "valor_estimado": item.get("valorTotalEstimado"),
                    "data_publicacao": (item.get("dataPublicacaoPncp") or "")[:10],
                    "situacao": item.get("situacaoCompraNome") or "-",
                    "link": f"https://pncp.gov.br/app/editais/{cnpj_orgao}/{ano_compra}/{seq_compra}",
                    "cnpj_orgao": cnpj_orgao,
                    "ano_compra": ano_compra,
                    "seq_compra": seq_compra,
                })
            time.sleep(0.8)  # pausa entre modalidades da mesma UASG

        print(f"      → {total_uasg} licitação(ões) encontrada(s) (todas as modalidades)")
        time.sleep(1.0)  # pausa entre UASGs

    uasgs_incompletas = sorted(uasgs_incompletas)
    print(f"\n✅ Total geral: {len(todas_licitacoes)} licitações publicadas pelo COMAER "
          f"entre {data_inicio_ref.strftime('%d/%m/%Y')} e {data_fim_ref.strftime('%d/%m/%Y')}.")

    if uasgs_incompletas:
        print(f"\n⚠️  ATENÇÃO: {len(uasgs_incompletas)} combinação(ões) UASG/modalidade tiveram a coleta interrompida "
              f"por instabilidade do PNCP e podem estar com dados INCOMPLETOS nesta planilha:")
        for nome_incompleta in uasgs_incompletas:
            print(f"   - {nome_incompleta}")
        print("   Recomenda-se rodar o script novamente mais tarde para conferir/completar essas unidades.")

    if not todas_licitacoes:
        print("Nenhuma licitação encontrada no período — nada a salvar.")
        return None

    # --- Compara com o histórico de execuções anteriores para detectar mudanças de status ---
    caminho_historico = caminho_historico or os.path.join(os.getcwd(), "historico_status_pncp.json")
    historico = carregar_historico_status(caminho_historico)
    agora_texto = datetime.now().strftime("%d/%m/%Y %H:%M")
    total_mudou = 0
    total_novas = 0
    for lic in todas_licitacoes:
        registro_anterior = historico.get(lic["numero_pncp"])
        if registro_anterior is None:
            lic["situacao_anterior"] = "-"
            lic["mudou_status"] = "Nova"
            total_novas += 1
        elif registro_anterior.get("situacao") != lic["situacao"]:
            lic["situacao_anterior"] = registro_anterior.get("situacao", "-")
            lic["mudou_status"] = "Sim"
            total_mudou += 1
        else:
            lic["situacao_anterior"] = registro_anterior.get("situacao", "-")
            lic["mudou_status"] = "Não"
        historico[lic["numero_pncp"]] = {
            "situacao": lic["situacao"],
            "objeto": lic["objeto"],
            "unidade": lic["unidade"],
            "data_verificacao": agora_texto,
        }
    salvar_historico_status(caminho_historico, historico)

    if total_mudou or total_novas:
        print(f"🔄 Comparando com o histórico local ({os.path.basename(caminho_historico)}): "
              f"{total_mudou} licitação(ões) mudaram de status, {total_novas} são novas desde a última execução.")

    # --- Busca opcional de itens (e, opcionalmente, resultados de cada item) ---
    todos_itens = []
    licitacoes_sem_itens = []
    if com_itens:
        print(f"\n📦 Buscando itens de {len(todas_licitacoes)} licitação(ões) "
              f"(1 chamada extra por licitação, pode levar um tempo)...")
        for i, lic in enumerate(todas_licitacoes, start=1):
            if not (lic.get("cnpj_orgao") and lic.get("ano_compra") and lic.get("seq_compra")):
                licitacoes_sem_itens.append(lic["numero_pncp"])
                continue
            itens_da_licitacao, sucesso, motivo = buscar_itens_contratacao(
                lic["cnpj_orgao"], lic["ano_compra"], lic["seq_compra"]
            )
            if not sucesso:
                licitacoes_sem_itens.append(f"{lic['numero_pncp']} ({motivo})")
            for it in itens_da_licitacao:
                registro_item = {
                    "numero_pncp": lic["numero_pncp"],
                    "numero_item": it.get("numeroItem") or "-",
                    "descricao": it.get("descricao") or "-",
                    "quantidade": it.get("quantidade"),
                    "unidade_medida": it.get("unidadeMedida") or "-",
                    "valor_unitario_estimado": it.get("valorUnitarioEstimado"),
                    "valor_total_estimado": it.get("valorTotal"),
                    "situacao_item": (
                        it.get("situacaoCompraItemNome") or it.get("situacaoItemNome")
                        or it.get("situacao") or "-"
                    ),
                    "fornecedor_vencedor": "-",
                    "valor_homologado": None,
                }
                if com_resultados_item:
                    resultados_item = buscar_resultado_item(
                        lic["cnpj_orgao"], lic["ano_compra"], lic["seq_compra"], registro_item["numero_item"]
                    )
                    if resultados_item:
                        primeiro = resultados_item[0]
                        registro_item["fornecedor_vencedor"] = primeiro.get("nomeRazaoSocialFornecedor") or "-"
                        registro_item["valor_homologado"] = primeiro.get("valorTotalHomologado") or primeiro.get("valorTotal")
                    time.sleep(0.3)  # cortesia extra, já que é 1 chamada por item
                todos_itens.append(registro_item)
            time.sleep(0.5)  # cortesia entre licitações
            if i % 20 == 0:
                print(f"   ... {i}/{len(todas_licitacoes)} licitações processadas")

        print(f"✅ Itens coletados: {len(todos_itens)} item(ns) de {len(todas_licitacoes) - len(licitacoes_sem_itens)} "
              f"licitação(ões).")
        if licitacoes_sem_itens:
            print(f"⚠️  Não foi possível obter itens de {len(licitacoes_sem_itens)} licitação(ões) "
                  f"(ver aba '⚠️ Avisos' na planilha).")

    # --- Monta a planilha Excel ---
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"COMAER_{data_fim_ref.year}"[:31]  # limite de 31 caracteres no nome da aba

    colunas = ["Nº PNCP", "Número da Licitação", "Nº Processo", "UASG", "Unidade", "Objeto", "Modalidade",
               "Valor Estimado (R$)", "Data de Publicação", "Situação", "Situação Anterior",
               "Mudou Status?", "Link PNCP"]
    ws.append(colunas)

    header_fill = PatternFill(start_color="003366", end_color="003366", fill_type="solid")
    header_font = Font(name="Arial", color="FFFFFF", bold=True)
    for col_idx in range(1, len(colunas) + 1):
        cel = ws.cell(row=1, column=col_idx)
        cel.fill = header_fill
        cel.font = header_font
        cel.alignment = Alignment(horizontal="center", vertical="center")

    fonte_padrao = Font(name="Arial", size=10)
    destaque_mudou = PatternFill(start_color="FFF3CD", end_color="FFF3CD", fill_type="solid")
    for lic in sorted(todas_licitacoes, key=lambda x: x["data_publicacao"]):
        ws.append([
            lic["numero_pncp"], lic["numero_licitacao"], lic["numero_processo"], lic["uasg"],
            lic["unidade"], lic["objeto"], lic["modalidade"],
            lic["valor_estimado"], lic["data_publicacao"], lic["situacao"],
            lic["situacao_anterior"], lic["mudou_status"], lic["link"],
        ])
        if lic["mudou_status"] == "Sim":
            for cel in ws[ws.max_row]:
                cel.fill = destaque_mudou
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        for cel in row:
            cel.font = fonte_padrao

    # Formatação de moeda na coluna de Valor Estimado (coluna H, após inserção de Nº Licitação e Nº Processo)
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, min_col=8, max_col=8):
        for cel in row:
            cel.number_format = 'R$ #,##0.00'

    larguras = [22, 20, 20, 10, 16, 55, 22, 18, 16, 18, 18, 14, 45]
    for i, largura in enumerate(larguras, start=1):
        ws.column_dimensions[get_column_letter(i)].width = largura

    ws.freeze_panes = "A2"  # trava o cabeçalho ao rolar

    # Aba com apenas as licitações que MUDARAM de status desde a última execução
    mudancas = [lic for lic in todas_licitacoes if lic["mudou_status"] == "Sim"]
    if mudancas:
        ws_mudancas = wb.create_sheet("🔄 Mudanças de Status")
        colunas_mud = ["Nº PNCP", "Objeto", "Unidade", "Situação Anterior", "Situação Atual", "Link PNCP"]
        ws_mudancas.append(colunas_mud)
        for col_idx in range(1, len(colunas_mud) + 1):
            cel = ws_mudancas.cell(row=1, column=col_idx)
            cel.fill = header_fill
            cel.font = header_font
            cel.alignment = Alignment(horizontal="center", vertical="center")
        for lic in sorted(mudancas, key=lambda x: x["data_publicacao"]):
            ws_mudancas.append([
                lic["numero_pncp"], lic["objeto"], lic["unidade"],
                lic["situacao_anterior"], lic["situacao"], lic["link"],
            ])
        for row in ws_mudancas.iter_rows(min_row=2, max_row=ws_mudancas.max_row):
            for cel in row:
                cel.font = fonte_padrao
        for i, largura in enumerate([22, 55, 16, 20, 20, 45], start=1):
            ws_mudancas.column_dimensions[get_column_letter(i)].width = largura
        ws_mudancas.freeze_panes = "A2"

    # Aba de itens, se com_itens=True
    if com_itens and todos_itens:
        ws_itens = wb.create_sheet("Itens")
        colunas_item = ["Nº PNCP (licitação)", "Nº do Item", "Descrição", "Quantidade", "Unidade de Medida",
                         "Valor Unitário Estimado (R$)", "Valor Total Estimado (R$)", "Situação do Item"]
        if com_resultados_item:
            colunas_item += ["Fornecedor Vencedor", "Valor Homologado (R$)"]
        ws_itens.append(colunas_item)
        for col_idx in range(1, len(colunas_item) + 1):
            cel = ws_itens.cell(row=1, column=col_idx)
            cel.fill = header_fill
            cel.font = header_font
            cel.alignment = Alignment(horizontal="center", vertical="center")

        for it in todos_itens:
            linha = [
                it["numero_pncp"], it["numero_item"], it["descricao"], it["quantidade"],
                it["unidade_medida"], it["valor_unitario_estimado"], it["valor_total_estimado"],
                it["situacao_item"],
            ]
            if com_resultados_item:
                linha += [it["fornecedor_vencedor"], it["valor_homologado"]]
            ws_itens.append(linha)
        for row in ws_itens.iter_rows(min_row=2, max_row=ws_itens.max_row):
            for cel in row:
                cel.font = fonte_padrao

        idx_valor_unit = 6
        idx_valor_total = 7
        for row in ws_itens.iter_rows(min_row=2, max_row=ws_itens.max_row, min_col=idx_valor_unit, max_col=idx_valor_total):
            for cel in row:
                cel.number_format = 'R$ #,##0.0000'
        if com_resultados_item:
            idx_valor_homologado = len(colunas_item)
            for row in ws_itens.iter_rows(min_row=2, max_row=ws_itens.max_row,
                                           min_col=idx_valor_homologado, max_col=idx_valor_homologado):
                for cel in row:
                    cel.number_format = 'R$ #,##0.00'

        larguras_item = [22, 10, 55, 12, 16, 20, 20, 20]
        if com_resultados_item:
            larguras_item += [35, 20]
        for i, largura in enumerate(larguras_item, start=1):
            ws_itens.column_dimensions[get_column_letter(i)].width = largura
        ws_itens.freeze_panes = "A2"

    # Aba de avisos, se alguma UASG ficou com coleta incompleta ou itens não obtidos
    if uasgs_incompletas or licitacoes_sem_itens:
        ws_avisos = wb.create_sheet("⚠️ Avisos")
        linha_atual = 1
        if uasgs_incompletas:
            ws_avisos[f"A{linha_atual}"] = "As UASGs abaixo tiveram a coleta interrompida por instabilidade do PNCP durante a busca."
            ws_avisos[f"A{linha_atual}"].font = Font(name="Arial", bold=True, color="CC0000")
            linha_atual += 1
            ws_avisos[f"A{linha_atual}"] = "Os números delas nesta planilha podem estar INCOMPLETOS. Recomenda-se rodar o script novamente."
            ws_avisos[f"A{linha_atual}"].font = Font(name="Arial", italic=True)
            linha_atual += 2
            ws_avisos[f"A{linha_atual}"] = "UASG com coleta incompleta"
            ws_avisos[f"A{linha_atual}"].font = Font(name="Arial", bold=True)
            linha_atual += 1
            for nome_incompleta in uasgs_incompletas:
                ws_avisos[f"A{linha_atual}"] = nome_incompleta
                ws_avisos[f"A{linha_atual}"].font = Font(name="Arial")
                linha_atual += 1
            linha_atual += 1

        if licitacoes_sem_itens:
            ws_avisos[f"A{linha_atual}"] = "Não foi possível obter os itens das licitações abaixo (ver aba 'Itens')."
            ws_avisos[f"A{linha_atual}"].font = Font(name="Arial", bold=True, color="CC0000")
            linha_atual += 2
            ws_avisos[f"A{linha_atual}"] = "Licitação (Nº PNCP / motivo)"
            ws_avisos[f"A{linha_atual}"].font = Font(name="Arial", bold=True)
            linha_atual += 1
            for descricao_falha in licitacoes_sem_itens:
                ws_avisos[f"A{linha_atual}"] = descricao_falha
                ws_avisos[f"A{linha_atual}"].font = Font(name="Arial")
                linha_atual += 1

        ws_avisos.column_dimensions["A"].width = 90

    sufixo_uasg = f"_{'-'.join(uasgs_para_processar.values())}" if uasgs_filtro else ""
    sufixo_periodo = f"_{data_inicio_ref.strftime('%d-%m-%Y')}_a_{data_fim_ref.strftime('%d-%m-%Y')}"
    nome_arquivo = f"Licitacoes_COMAER{sufixo_uasg}{sufixo_periodo}.xlsx"
    try:
        wb.save(nome_arquivo)
        print(f"📁 Planilha salva em: {nome_arquivo}")
        return os.path.abspath(nome_arquivo)
    except PermissionError:
        # Arquivo provavelmente aberto no Excel (ou outro programa) - salva com nome alternativo
        # para não perder todo o trabalho de busca já feito.
        nome_alternativo = f"Licitacoes_COMAER{sufixo_uasg}{sufixo_periodo}_{datetime.now().strftime('%Hh%Mm%Ss')}.xlsx"
        print(f"⚠️  Não foi possível salvar em '{nome_arquivo}' (arquivo pode estar aberto no Excel).")
        try:
            wb.save(nome_alternativo)
            print(f"📁 Planilha salva com nome alternativo: {nome_alternativo}")
            return os.path.abspath(nome_alternativo)
        except Exception as e:
            print(f"❌ Também falhou ao salvar com nome alternativo: {e}")
            print("   Feche o Excel (se o arquivo estiver aberto) e rode o script novamente.")
            return None


def _criar_parser():
    parser = argparse.ArgumentParser(
        description="Gera planilha Excel com licitações do COMAER no PNCP (período customizável).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Exemplos:\n"
            "  python gerar_relatorio_anual.py\n"
            "  python gerar_relatorio_anual.py --uasgs 120195\n"
            "  python gerar_relatorio_anual.py --uasgs 120195,120001\n"
            "  python gerar_relatorio_anual.py --inicio 01/08/2026 --fim 10/08/2026\n"
            "  python gerar_relatorio_anual.py --uasgs 120195 --inicio 01/08/2026 --fim 10/08/2026\n"
        ),
    )
    parser.add_argument(
        "uasgs_posicional", nargs="?", default=None,
        help=argparse.SUPPRESS,  # forma antiga (posicional), mantida por compatibilidade
    )
    parser.add_argument(
        "--uasgs", dest="uasgs_flag", default=None,
        help="Código(s) de UASG separados por vírgula (ex: 120195,120001). Sem isso, roda para todas as UASGs.",
    )
    parser.add_argument(
        "--dirad", dest="dirad", action="store_true",
        help="Atalho: roda apenas para as 12 UASGs subordinadas à DIRAD (CAE, GAP-AF, GAP-BE, ..., GAP-SP).",
    )
    parser.add_argument(
        "--inicio", dest="inicio", default=None,
        help="Data inicial no formato DD/MM/AAAA. Padrão: 01/01 do ano corrente.",
    )
    parser.add_argument(
        "--fim", dest="fim", default=None,
        help="Data final no formato DD/MM/AAAA. Padrão: hoje (ou último dia útil, se hoje for fim de semana).",
    )
    parser.add_argument(
        "--modalidades", dest="modalidades_flag", default=None,
        help="Código(s) de modalidade separados por vírgula (ex: 6,8). Sem isso, busca em todas as modalidades.",
    )
    parser.add_argument(
        "--pular-verificacao", dest="pular_verificacao", action="store_true",
        help="Pula a checagem rápida de saúde da API do PNCP feita no início e vai direto para a busca.",
    )
    parser.add_argument(
        "--com-itens", dest="com_itens", action="store_true",
        help="Busca também os itens de cada licitação (descrição, quantidade, valor, situação). "
             "Mais lento: 1 chamada extra à API por licitação.",
    )
    parser.add_argument(
        "--com-resultados", dest="com_resultados", action="store_true",
        help="Junto com --com-itens, busca também o fornecedor vencedor e valor homologado de cada item. "
             "Ainda mais lento: 1 chamada extra à API por item.",
    )
    return parser


if __name__ == "__main__":
    args = _criar_parser().parse_args()

    # Aceita tanto a forma antiga (posicional) quanto a nova (--uasgs); --uasgs tem prioridade.
    uasgs_texto = args.uasgs_flag or args.uasgs_posicional
    filtro_uasgs = None
    if args.dirad:
        filtro_uasgs = list(obter_uasgs_dirad().keys())
    elif uasgs_texto:
        filtro_uasgs = [codigo.strip() for codigo in uasgs_texto.split(",") if codigo.strip()]

    data_inicio_custom = None
    data_fim_custom = None
    try:
        if args.inicio:
            data_inicio_custom = parse_data_br(args.inicio)
        if args.fim:
            data_fim_custom = parse_data_br(args.fim)
    except ValueError as e:
        print(f"❌ {e}")
        sys.exit(1)

    filtro_modalidades = None
    if args.modalidades_flag:
        filtro_modalidades = [c.strip() for c in args.modalidades_flag.split(",") if c.strip()]

    gerar_relatorio_anual(
        uasgs_filtro=filtro_uasgs,
        data_inicio_custom=data_inicio_custom,
        data_fim_custom=data_fim_custom,
        modalidades_filtro=filtro_modalidades,
        pular_verificacao_saude=args.pular_verificacao,
        com_itens=args.com_itens,
        com_resultados_item=args.com_resultados,
    )
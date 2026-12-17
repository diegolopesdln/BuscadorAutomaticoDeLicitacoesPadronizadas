import re, requests, os, time, unicodedata, zipfile, rarfile, io
from datetime import datetime, timedelta
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload

# CONFIGURAÇÃO UNRAR
for path in [r"C:\Program Files\WinRAR\UnRAR.exe", r"C:\Program Files (x86)\WinRAR\UnRAR.exe"]:
    if os.path.exists(path): rarfile.UNRAR_TOOL = path; break

NOMES_UASG = {
    "120001": "GABAER", "120625": "GAP-DF", "120006": "GAP-BR", "120630": "GAP-MN",
    "120631": "BANT", "120641": "BAPV", "120023": "BASV", "120637": "BABV",
    "120628": "GAP-BE", "120013": "CLA", "120632": "GAP-RF", "120624": "BAAN",
    "120638": "BACG", "120014": "BAFZ", "120025": "EPCAR", "120636": "GAP-LS",
    "120064": "EEAR", "120060": "AFA", "120633": "GAP-SP", "120016": "GAP-SJ",
    "120073": "BAFL", "120645": "GAP-GL", "120623": "GAP-AF", "120039": "GAP-RJ",
    "120629": "GAP-CO", "120669": "BASC", "120072": "CINDACTA-2", "120195": "CAE"
}

OBJETOS_ALVO = ["limpeza", "conservação", "refrigeração", "ar condicionado", "climatização", "impressão",
                "manutenção predial", "livre de energia", "ambiente de contratação livre"]
TERMOS_EXCLUSAO = ["material de limpeza", "generos alimenticios", "expediente", "aquisição de materiais",
                   "aquisição de material", "serviços gráficos", "impressão gráfica"]

# Tabela oficial de modalidades de contratação do PNCP (Manual de Integração PNCP)
MODALIDADES_CONTRATACAO = {
    1: "Leilão - Eletrônico",
    2: "Diálogo Competitivo",
    3: "Concurso",
    4: "Concorrência - Eletrônica",
    5: "Concorrência - Presencial",
    6: "Pregão - Eletrônico",
    7: "Pregão - Presencial",
    8: "Dispensa de Licitação",
    9: "Inexigibilidade",
    10: "Manifestação de Interesse",
    11: "Pré-qualificação",
    12: "Credenciamento",
    13: "Leilão - Presencial",
}
# A captura/auditoria de objetos padronizados (Manual PADRONIZAR) continua restrita ao Pregão
# Eletrônico - ampliar isso multiplicaria por 13 o volume de downloads e chamadas ao Gemini.
MODALIDADE_PREGAO_ELETRONICO = 6

DIAS_ATRAS = 30
ID_PASTA_RAIZ = "1sKcyMXIgiXsecEklW3bu3VMv_W1JO4ph"
NOME_PLANILHA_HISTORICO = "Licitacoes_COMAER_Historico"
SCOPES = ['https://www.googleapis.com/auth/drive', 'https://www.googleapis.com/auth/documents',
          'https://www.googleapis.com/auth/spreadsheets']


def get_google_services():
    """Autentica e retorna os serviços do Drive e do Sheets, usando o mesmo token."""
    creds = None
    if os.path.exists('token.json'): creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)
        with open('token.json', 'w') as token:
            token.write(creds.to_json())
    return build('drive', 'v3', credentials=creds), build('sheets', 'v4', credentials=creds)


def criar_pasta_drive(service, nome_pasta, id_pai):
    query = f"name='{escapar_query_drive(nome_pasta)}' and '{id_pai}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
    res = service.files().list(q=query, fields='files(id)').execute().get('files', [])
    if not res:
        return service.files().create(
            body={'name': nome_pasta, 'mimeType': 'application/vnd.google-apps.folder', 'parents': [id_pai]},
            fields='id').execute().get('id')
    return res[0].get('id')


def normalizar(txt):
    return ''.join(
        c for c in unicodedata.normalize('NFKD', txt) if unicodedata.category(c) != 'Mn').lower() if txt else ""


def verificar_match(descricao):
    desc = normalizar(descricao)
    if any(normalizar(ex) in desc for ex in TERMOS_EXCLUSAO): return None
    for obj in OBJETOS_ALVO:
        if normalizar(obj) in desc: return obj.upper()
    return None


def escapar_query_drive(texto):
    """Escapa aspas simples e barras invertidas para uso dentro de q='...' na API do Drive."""
    return str(texto).replace("\\", "\\\\").replace("'", "\\'")


def pasta_tem_arquivos(service, folder_id):
    res = service.files().list(q=f"'{folder_id}' in parents and trashed=false",
                               fields='files(id)', pageSize=1).execute().get('files', [])
    return bool(res)


def extrair_e_subir_recursivo(service, content, nome_ref, folder_id):
    """Envia o arquivo (ou o conteúdo de ZIP/RAR, recursivamente) para o Drive.
    Retorna quantos arquivos foram efetivamente enviados."""
    if not content: return 0
    is_zip = content.startswith(b"PK\x03\x04")
    is_rar = content.startswith(b"Rar!\x1a\x07")
    enviados = 0
    if is_zip:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as z:
                for info in z.infolist():
                    if not info.is_dir():
                        enviados += extrair_e_subir_recursivo(service, z.read(info), info.filename, folder_id)
        except zipfile.BadZipFile as e:
            print(f"         ⚠️ ZIP corrompido ({nome_ref}): {e}")
    elif is_rar:
        try:
            with rarfile.RarFile(io.BytesIO(content)) as r:
                for info in r.infolist():
                    if not info.isdir():
                        enviados += extrair_e_subir_recursivo(service, r.read(info), info.filename, folder_id)
        except Exception as e:
            print(f"         ⚠️ Falha ao extrair RAR ({nome_ref}): {type(e).__name__}: {e}")
    else:
        media = MediaIoBaseUpload(io.BytesIO(content), mimetype='application/octet-stream', resumable=True)
        service.files().create(body={'name': os.path.basename(nome_ref), 'parents': [folder_id]},
                               media_body=media).execute()
        print(f"         ☁️ Enviando: {os.path.basename(nome_ref)}")
        enviados = 1
    return enviados


def processar_arquivos(service, cnpj, ano, seq, unidade, num, objeto_resumo, objeto_completo):
    nome_pasta_final = f"{unidade}_{objeto_resumo}_{num}_{ano}".replace("/", "-")

    query = (f"name='{escapar_query_drive(nome_pasta_final)}' and '{ID_PASTA_RAIZ}' in parents "
             f"and mimeType='application/vnd.google-apps.folder' and trashed=false")
    check = service.files().list(q=query, fields='files(id)').execute().get('files', [])

    if check and pasta_tem_arquivos(service, check[0]['id']):
        print(f"   ✨ Match: {unidade} - {objeto_resumo} (📂 Já se encontra na pasta)")
        # Retorna o dicionário mesmo que já exista, para o e-mail poder listar se necessário
        return {"id": check[0].get('id'), "novo": False, "unidade": unidade, "objeto": objeto_completo,
                "numero": f"{num}/{ano}"}

    if check:
        # Pasta criada numa execução anterior em que o download falhou: tenta baixar de novo
        print(f"   ✨ Match: {unidade} - {objeto_resumo} (📂 pasta existe mas está vazia, baixando novamente)")
        id_destino = check[0]['id']
    else:
        print(f"   ✨ Match: {unidade} - {objeto_resumo}")
        id_destino = criar_pasta_drive(service, nome_pasta_final, ID_PASTA_RAIZ)
    url_base = f"https://pncp.gov.br/api/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/arquivos"

    try:
        res = requests.get(url_base, headers={'User-Agent': 'Mozilla/5.0'}, timeout=35)
        if res.status_code != 200:
            print(f"      ⚠️ Lista de arquivos indisponível (HTTP {res.status_code}). Nova tentativa na próxima execução.")
            return None

        total_enviados = 0
        for arq in res.json():
            doc_res = requests.get(f"{url_base}/{arq.get('sequencialDocumento')}",
                                   headers={'User-Agent': 'Mozilla/5.0'}, timeout=45)
            if doc_res.status_code != 200:
                print(f"      ⚠️ Documento {arq.get('sequencialDocumento')} indisponível (HTTP {doc_res.status_code}).")
                continue
            nome_real = arq.get('nomeArquivo') or arq.get('titulo')
            if not nome_real:
                # Fallback: tenta extrair o nome real do cabeçalho HTTP retornado pelo PNCP
                cd = doc_res.headers.get('Content-Disposition', '')
                m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
                nome_real = m.group(1) if m else f"documento_{arq.get('sequencialDocumento')}.pdf"
            total_enviados += extrair_e_subir_recursivo(service, doc_res.content, nome_real, id_destino)

        if total_enviados == 0:
            # Pasta continua vazia: a próxima execução vai detectar isso e tentar de novo
            print(f"      ⚠️ Nenhum arquivo enviado. Nova tentativa na próxima execução.")
            return None

        return {"id": id_destino, "novo": True, "unidade": unidade, "objeto": objeto_completo,
                "numero": f"{num}/{ano}"}
    except Exception as e:
        print(f"      ⚠️ Falha ao baixar/enviar arquivos: {type(e).__name__}: {e}")
        return None


def obter_data_referencia_relatorio():
    """Data cujas publicações devem aparecer na tabela 'Publicações do Dia'.
    Como o PNCP não tem movimento em fins de semana, aos sábados e domingos
    usamos a sexta-feira anterior como referência."""
    hoje = datetime.now()
    dia_semana = hoje.weekday()  # 0=segunda ... 5=sábado, 6=domingo
    if dia_semana == 5:      # sábado -> volta 1 dia (sexta)
        data_ref = hoje - timedelta(days=1)
    elif dia_semana == 6:    # domingo -> volta 2 dias (sexta)
        data_ref = hoje - timedelta(days=2)
    else:
        data_ref = hoje
    return data_ref.strftime("%Y-%m-%d")


def obter_id_planilha_historico(drive_serv, sheets_serv):
    """Localiza a planilha permanente de histórico na pasta raiz do Drive, ou cria uma nova se ainda não existir."""
    query = (f"name='{NOME_PLANILHA_HISTORICO}' and '{ID_PASTA_RAIZ}' in parents and "
             f"mimeType='application/vnd.google-apps.spreadsheet' and trashed=false")
    resultado = drive_serv.files().list(q=query, fields='files(id)').execute().get('files', [])
    if resultado:
        return resultado[0]['id']

    # Não existe ainda: cria a planilha (nasce em "Meu Drive") e depois move para a pasta raiz
    nova = sheets_serv.spreadsheets().create(body={'properties': {'title': NOME_PLANILHA_HISTORICO}}).execute()
    spreadsheet_id = nova['spreadsheetId']
    drive_serv.files().update(fileId=spreadsheet_id, addParents=ID_PASTA_RAIZ, removeParents='root',
                              fields='id, parents').execute()
    print(f"📊 Planilha histórica '{NOME_PLANILHA_HISTORICO}' criada na pasta raiz.")
    return spreadsheet_id


def salvar_lista_em_planilha(drive_serv, sheets_serv, lista_publicacoes, data_referencia):
    """Adiciona (ou sobrescreve, se já existir - ex: reexecução no mesmo dia) uma aba com a
    data de referência dentro da planilha histórica permanente."""
    if not lista_publicacoes:
        print("📊 Nenhuma publicação para salvar em planilha hoje.")
        return

    try:
        spreadsheet_id = obter_id_planilha_historico(drive_serv, sheets_serv)

        nome_aba = data_referencia  # ex: "2026-08-22"
        meta = sheets_serv.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
        abas_existentes = {s['properties']['title']: s['properties']['sheetId'] for s in meta.get('sheets', [])}

        if nome_aba not in abas_existentes:
            sheets_serv.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={'requests': [{'addSheet': {'properties': {'title': nome_aba}}}]}
            ).execute()
            # Se essa era a única aba e ainda era a "Página1"/"Sheet1" padrão (vazia), remove-a
            if len(abas_existentes) == 1 and ('Sheet1' in abas_existentes or 'Página1' in abas_existentes):
                aba_padrao_id = abas_existentes.get('Sheet1', abas_existentes.get('Página1'))
                sheets_serv.spreadsheets().batchUpdate(
                    spreadsheetId=spreadsheet_id,
                    body={'requests': [{'deleteSheet': {'sheetId': aba_padrao_id}}]}
                ).execute()
        else:
            # Aba já existe (reexecução no mesmo dia): limpa antes de reescrever, evita duplicar linhas
            sheets_serv.spreadsheets().values().clear(
                spreadsheetId=spreadsheet_id, range=f"'{nome_aba}'!A1:Z10000"
            ).execute()

        cabecalho = [["Nº PNCP", "UASG", "Unidade", "Objeto", "Modalidade", "Valor Estimado (R$)", "Link PNCP"]]
        linhas = [[
            pub["numero_pncp"], pub["uasg"], pub["unidade"], pub["objeto"], pub["modalidade"],
            pub["valor_estimado"] if pub["valor_estimado"] is not None else "", pub["link"]
        ] for pub in lista_publicacoes]

        sheets_serv.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id, range=f"'{nome_aba}'!A1",
            valueInputOption="USER_ENTERED", body={"values": cabecalho + linhas}
        ).execute()

        print(f"📊 Aba '{nome_aba}' atualizada na planilha histórica ({len(linhas)} licitações).")
    except Exception as e:
        print(f"⚠️ Falha ao salvar a planilha de licitações: {e}")


def executar_busca_diaria():
    print("🛰️  Iniciando Varredura PNCP...")
    service, sheets_service = get_google_services()
    lista_licitacoes = [] # Mudamos de pastas_ids para lista_licitacoes
    lista_geral_dia = []  # NOVO: TODAS as publicações do dia por UASG do COMAER, sem filtro de objeto
    uasgs_verificadas = []

    fim = datetime.now().strftime("%Y%m%d")
    ini = (datetime.now() - timedelta(days=DIAS_ATRAS)).strftime("%Y%m%d")
    hoje_str = obter_data_referencia_relatorio()

    for uasg, nome in NOMES_UASG.items():
        print(f"   🔎 Verificando {nome} ({uasg})...")
        uasg_teve_sucesso = False
        ultimo_erro = None

        for codigo_modalidade, nome_modalidade in MODALIDADES_CONTRATACAO.items():
            tentativas = 0
            pagina = 1
            while True:
                params = {
                    "dataInicial": ini, "dataFinal": fim,
                    "codigoModalidadeContratacao": codigo_modalidade, "codigoUnidadeAdministrativa": uasg,
                    "cnpj": "00394429000100", "pagina": pagina
                }
                try:
                    r = requests.get("https://pncp.gov.br/api/consulta/v1/contratacoes/publicacao", params=params, timeout=60)
                except Exception as e:
                    tentativas += 1
                    ultimo_erro = f"{type(e).__name__}: {e}"
                    if tentativas > 3:
                        break
                    time.sleep(5 * tentativas)
                    continue

                if r.status_code == 200:
                    uasg_teve_sucesso = True
                    corpo = r.json()
                    dados = corpo.get("data", [])
                    total_paginas = corpo.get("totalPaginas", 1) or 1

                    for item in dados:
                        # Lista geral do dia (todas as modalidades, independente do filtro de objeto padronizado)
                        data_publicacao = (item.get("dataPublicacaoPncp") or "")[:10]
                        if data_publicacao == hoje_str:
                            cnpj_orgao = (item.get("orgaoEntidade") or {}).get("cnpj", "00394429000100")
                            ano_compra = item.get("anoCompra")
                            seq_compra = item.get("sequencialCompra")
                            lista_geral_dia.append({
                                "numero_pncp": item.get("numeroControlePNCP") or "-",
                                "uasg": uasg,
                                "unidade": nome,
                                "objeto": item.get("objetoCompra") or "-",
                                "modalidade": item.get("modalidadeNome") or nome_modalidade,
                                "valor_estimado": item.get("valorTotalEstimado"),
                                "link": f"https://pncp.gov.br/app/editais/{cnpj_orgao}/{ano_compra}/{seq_compra}"
                            })

                        # Captura/auditoria de objetos padronizados: só para Pregão Eletrônico
                        if codigo_modalidade == MODALIDADE_PREGAO_ELETRONICO:
                            obj_resumo = verificar_match(item.get("objetoCompra", ""))
                            if obj_resumo:
                                resultado = processar_arquivos(
                                    service, "00394429000100", item.get("anoCompra"),
                                    item.get("sequencialCompra"), nome, item.get("numeroCompra"),
                                    obj_resumo, item.get("objetoCompra")
                                )
                                if resultado and resultado['novo']:
                                    lista_licitacoes.append(resultado)
                    if dados and pagina < total_paginas:
                        pagina += 1
                        tentativas = 0
                        time.sleep(0.5)  # pausa entre páginas
                        continue
                    break

                elif r.status_code == 204:
                    uasg_teve_sucesso = True  # sem resultados para essa modalidade - não é erro
                    break

                elif r.status_code == 429 or r.status_code >= 500:
                    tentativas += 1
                    if tentativas > 3:
                        ultimo_erro = f"HTTP {r.status_code} - {r.text[:150]}"
                        break
                    espera = 10 * tentativas
                    print(f"      ⏳ {nome} ({nome_modalidade}): HTTP {r.status_code} - aguardando {espera}s...")
                    time.sleep(espera)  # backoff: 10s, 20s, 30s
                    continue

                else:
                    ultimo_erro = f"HTTP {r.status_code} - {r.text[:200]}"
                    break

            time.sleep(0.5)  # pausa entre modalidades da mesma UASG

        if uasg_teve_sucesso:
            uasgs_verificadas.append(nome)
        elif ultimo_erro:
            print(f"   ⚠️ {nome} ({uasg}): falha — {ultimo_erro}")
        time.sleep(0.5)


    # --- BLOCO DE RELATÓRIO FINAL (O PAINEL DE CONTROLE) ---
    uasgs_faltantes = [n for n in NOMES_UASG.values() if n not in uasgs_verificadas]
    print(f"\n📊 PAINEL DE CONTROLE: {len(uasgs_verificadas)}/{len(NOMES_UASG)} UASGs patrulhadas com sucesso.")

    if uasgs_faltantes:
        print(f"⚠️  UASGs fora de radar (Lentidão PNCP):")
        for nome_falha in sorted(uasgs_faltantes):
            print(f"   - {nome_falha}")
    else:
        print("✅ Operação completa: Todas as unidades responderam ao chamado.")

    print(f"📋 {len(lista_geral_dia)} publicações identificadas para {hoje_str} nas UASGs do COMAER (todas as modalidades).")

    # NOVO: salva a lista completa do dia como uma aba na planilha histórica permanente do Drive
    salvar_lista_em_planilha(service, sheets_service, lista_geral_dia, hoje_str)

    # Retornamos as duas listas para o orquestrador montar o e-mail
    return lista_licitacoes, lista_geral_dia
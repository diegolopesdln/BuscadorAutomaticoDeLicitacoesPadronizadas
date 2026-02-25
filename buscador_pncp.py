import requests, os, time, unicodedata, zipfile, rarfile, io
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
    "120629": "GAP-CO", "120669": "BASC", "120072": "CINDACTA-2"
}

OBJETOS_ALVO = ["limpeza", "conservação", "refrigeração", "ar condicionado", "climatização", "impressão",
                "manutenção predial"]
TERMOS_EXCLUSAO = ["material de limpeza", "generos alimenticios", "expediente", "aquisição de materiais",
                   "aquisição de material", "serviços gráficos", "impressão gráfica"]

DIAS_ATRAS = 30
ID_PASTA_RAIZ = "1sKcyMXIgiXsecEklW3bu3VMv_W1JO4ph"
SCOPES = ['https://www.googleapis.com/auth/drive', 'https://www.googleapis.com/auth/documents']


def get_drive_service():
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
    return build('drive', 'v3', credentials=creds)


def criar_pasta_drive(service, nome_pasta, id_pai):
    query = f"name='{nome_pasta}' and '{id_pai}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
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


def extrair_e_subir_recursivo(service, content, nome_ref, folder_id):
    if not content: return
    is_zip = content.startswith(b"PK\x03\x04");
    is_rar = content.startswith(b"Rar!\x1a\x07")
    if is_zip:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            for info in z.infolist():
                if not info.is_dir(): extrair_e_subir_recursivo(service, z.read(info), info.filename, folder_id)
    elif is_rar:
        try:
            with rarfile.RarFile(io.BytesIO(content)) as r:
                for info in r.infolist():
                    if not info.isdir(): extrair_e_subir_recursivo(service, r.read(info), info.filename, folder_id)
        except:
            pass
    else:
        media = MediaIoBaseUpload(io.BytesIO(content), mimetype='application/octet-stream', resumable=True)
        service.files().create(body={'name': os.path.basename(nome_ref), 'parents': [folder_id]},
                               media_body=media).execute()
        print(f"         ☁️ Enviando: {os.path.basename(nome_ref)}")


def processar_arquivos(service, cnpj, ano, seq, unidade, num, objeto_resumo, objeto_completo):
    nome_pasta_final = f"{unidade}_{objeto_resumo}_{num}_{ano}".replace("/", "-")

    query = f"name='{nome_pasta_final}' and '{ID_PASTA_RAIZ}' in parents and trashed=false"
    check = service.files().list(q=query, fields='files(id)').execute().get('files', [])

    if check:
        print(f"   ✨ Match: {unidade} - {objeto_resumo} (📂 Já se encontra na pasta)")
        # Retorna o dicionário mesmo que já exista, para o e-mail poder listar se necessário
        return {"id": check[0].get('id'), "novo": False, "unidade": unidade, "objeto": objeto_completo,
                "numero": f"{num}/{ano}"}

    print(f"   ✨ Match: {unidade} - {objeto_resumo}")
    id_destino = criar_pasta_drive(service, nome_pasta_final, ID_PASTA_RAIZ)
    url_base = f"https://pncp.gov.br/api/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/arquivos"

    try:
        res = requests.get(url_base, headers={'User-Agent': 'Mozilla/5.0'}, timeout=35)
        if res.status_code == 200:
            for arq in res.json():
                doc_res = requests.get(f"{url_base}/{arq.get('sequencialDocumento')}",
                                       headers={'User-Agent': 'Mozilla/5.0'}, timeout=45)
                if doc_res.status_code == 200:
                    extrair_e_subir_recursivo(service, doc_res.content, arq.get('nomeArquivo') or 'doc', id_destino)

            # Retorna o dicionário completo após o sucesso
            return {"id": id_destino, "novo": True, "unidade": unidade, "objeto": objeto_completo,
                    "numero": f"{num}/{ano}"}
    except:
        return None


def executar_busca_diaria():
    print("🛰️  Iniciando Varredura PNCP...")
    service = get_drive_service()
    lista_licitacoes = [] # Mudamos de pastas_ids para lista_licitacoes
    uasgs_verificadas = []

    fim = datetime.now().strftime("%Y%m%d")
    ini = (datetime.now() - timedelta(days=DIAS_ATRAS)).strftime("%Y%m%d")

    for uasg, nome in NOMES_UASG.items():
        sucesso_conexao = False
        for tentativa in range(3):
            params = {
                "dataInicial": ini, "dataFinal": fim,
                "codigoModalidadeContratacao": 6, "codigoUnidadeAdministrativa": uasg,
                "cnpj": "00394429000100", "pagina": 1
            }
            try:
                r = requests.get("https://pncp.gov.br/api/consulta/v1/contratacoes/publicacao", params=params, timeout=60)
                if r.status_code == 200:
                    sucesso_conexao = True
                    dados = r.json().get("data", [])

                    for item in dados:
                        obj_resumo = verificar_match(item.get("objetoCompra", ""))
                        if obj_resumo:
                            # Agora passamos também o objetoCompra completo do PNCP
                            resultado = processar_arquivos(
                                service, "00394429000100", item.get("anoCompra"),
                                item.get("sequencialCompra"), nome, item.get("numeroCompra"),
                                obj_resumo, item.get("objetoCompra")
                            )
                            if resultado and resultado['novo']:
                                lista_licitacoes.append(resultado)
                    break
            except:
                if tentativa < 2: time.sleep(1.5)

        if sucesso_conexao:
            uasgs_verificadas.append(nome)
        time.sleep(0.3)

    # --- BLOCO DE RELATÓRIO FINAL (O PAINEL DE CONTROLE) ---
    uasgs_faltantes = [n for n in NOMES_UASG.values() if n not in uasgs_verificadas]
    print(f"\n📊 PAINEL DE CONTROLE: {len(uasgs_verificadas)}/{len(NOMES_UASG)} UASGs patrulhadas com sucesso.")

    if uasgs_faltantes:
        print(f"⚠️  UASGs fora de radar (Lentidão PNCP):")
        for nome_falha in sorted(uasgs_faltantes):
            print(f"   - {nome_falha}")
    else:
        print("✅ Operação completa: Todas as unidades responderam ao chamado.")

    # Retornamos a lista de dicionários para o orquestrador montar o e-mail
    return lista_licitacoes
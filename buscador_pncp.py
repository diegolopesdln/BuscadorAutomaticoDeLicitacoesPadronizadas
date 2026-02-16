import requests
import os
import time
import unicodedata
from datetime import datetime, timedelta

# --- LIBRARIES DO GOOGLE DRIVE (DEPENDENCIES) ---
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# ==========================================================
# CONFIGURAÇÕES DE AMBIENTE (CONSTANTS)
# ==========================================================
URL_CONSULTA = "https://pncp.gov.br/api/consulta/v1/contratacoes/publicacao"
URL_BASE_ARQUIVOS = "https://pncp.gov.br/api/pncp/v1/orgaos"

# Mapeamento de UASGs da sua seção
NOMES_UASG = {
    "120001": "GABAER", "120625": "GAP-DF", "120006": "GAP-BR", "120630": "GAP-MN",
    "120024": "BAPV", "120641": "BAPV", "120023": "BASV", "120637": "BABV",
    "120628": "GAP-BE", "120013": "CLA", "120632": "GAP-RF", "120624": "BAAN",
    "120638": "BACG", "120014": "BAFZ", "120025": "EPCAR", "120636": "GAP-LS",
    "120064": "EEAR", "120060": "AFA", "120633": "GAP-SP", "120016": "GAP-SJ",
    "120073": "BAFL", "120645": "GAP-GL", "120623": "GAP-AF", "120039": "GAP-RJ"
}

OBJETOS_ALVO = ["limpeza", "conservação", "refrigeração", "ar condicionado", "climatização", "impressão",
                "manutenção predial"]
TERMOS_EXCLUSAO = ["material de limpeza", "generos alimenticios", "expediente", "aquisição de materiais", "aquisição de material", "serviços gráficos", "impressão gráfica" ]
CNPJ_DIRAD = "00394429000100"
DIAS_ATRAS = 30

# Mapeamento de IDs de documentos do PNCP
DOC_TYPES = {1: "AVISO", 2: "EDITAL", 4: "TR", 7: "ETP", 12: "CONTRATO"}

# --- CONFIGURAÇÃO DO GOOGLE DRIVE ---
SCOPES = ['https://www.googleapis.com/auth/drive.file']
# ATENÇÃO: Cole aqui o ID da pasta que você criou no navegador
ID_PASTA_RAIZ = "1sKcyMXIgiXsecEklW3bu3VMv_W1JO4ph"


# ==========================================================
# CAMADA DE AUTENTICAÇÃO (AUTH LAYER)
# ==========================================================
def get_drive_service():
    creds = None
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)
        with open('token.json', 'w') as token:
            token.write(creds.to_json())

    return build('drive', 'v3', credentials=creds)


# ==========================================================
# LÓGICA DE NEGÓCIO (BUSINESS LOGIC)
# ==========================================================

def criar_pasta_drive(service, nome_pasta, id_pai):
    """Cria uma subpasta no Drive e retorna o ID dela."""
    query = f"name='{nome_pasta}' and '{id_pai}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
    resultados = service.files().list(q=query, spaces='drive', fields='files(id, name)').execute()
    pastas = resultados.get('files', [])

    if not pastas:
        metadados = {'name': nome_pasta, 'mimeType': 'application/vnd.google-apps.folder', 'parents': [id_pai]}
        pasta = service.files().create(body=metadados, fields='id').execute()
        return pasta.get('id')
    return pastas[0].get('id')


def normalizar(txt):
    return unicodedata.normalize('NFKD', txt).encode('ASCII', 'ignore').decode('ASCII').lower() if txt else ""


def verificar_match(descricao):
    desc = normalizar(descricao)
    # Primeiro, checa se tem algum termo de exclusão
    if any(normalizar(ex) in desc for ex in TERMOS_EXCLUSAO):
        return None

    # Depois, procura qual objeto deu o "match"
    for obj in OBJETOS_ALVO:
        if normalizar(obj) in desc:
            return obj.upper()  # Retorna o termo encontrado (ex: "CLIMATIZACAO")

    return None  # Se não achar nada, retorna nulo


def processar_arquivos(service, cnpj, ano, seq, unidade_nome, num_compra, objeto_encontrado):
    # O nome da pasta agora inclui o Objeto (ex: GAP-DF_CLIMATIZACAO_90001_2026)
    nome_pasta = f"{unidade_nome}_{objeto_encontrado}_{num_compra}_{ano}".replace("/", "-")
    id_pasta_destino = criar_pasta_drive(service, nome_pasta, ID_PASTA_RAIZ)

    url_lista = f"{URL_BASE_ARQUIVOS}/{cnpj}/compras/{ano}/{seq}/arquivos"
    headers = {'User-Agent': 'Mozilla/5.0'}

    try:
        res = requests.get(url_lista, headers=headers, timeout=15)
        if res.status_code == 200:
            arquivos = res.json()
            for arq in arquivos:
                doc_id = arq.get('sequencialDocumento')
                t_id = arq.get('tipoDocumentoId')
                prefixo = DOC_TYPES.get(t_id, "OUTRO")

                doc_res = requests.get(f"{url_lista}/{doc_id}", headers=headers, timeout=30)

                if doc_res.status_code == 200:
                    content = doc_res.content
                    # Identifica extensão
                    ext = ".pdf" if content.startswith(b"%PDF") else ".zip" if content.startswith(
                        b"PK\x03\x04") else ".bin"
                    nome_final = f"{prefixo}_{arq.get('nomeArquivo') or f'doc_{doc_id}'}"
                    if not nome_final.lower().endswith(ext): nome_final += ext

                    # Caminho temporário no PC
                    caminho_local = nome_final
                    with open(caminho_local, 'wb') as f:
                        f.write(content)

                    # --- UPLOAD PARA O DRIVE ---
                    file_metadata = {'name': nome_final, 'parents': [id_pasta_destino]}
                    media = MediaFileUpload(caminho_local, resumable=True)
                    service.files().create(body=file_metadata, media_body=media, fields='id').execute()

                    # Limpa o arquivo local (não temos o Drive instalado)
                    os.remove(caminho_local)
            return "Sucesso"
    except Exception as e:
        return f"Erro: {e}"


# ==========================================================
# PONTO DE ENTRADA (MAIN ENTRY POINT)
# ==========================================================
def main():
    print("🚀 Iniciando Monitor PNCP -> Google Drive SDAP...")
    drive_service = get_drive_service()

    fim = datetime.now().strftime("%Y%m%d")
    ini = (datetime.now() - timedelta(days=DIAS_ATRAS)).strftime("%Y%m%d")

    for uasg in NOMES_UASG.keys():
        print(f"📡 Checando UASG: {NOMES_UASG[uasg]}...")
        params = {
            "dataInicial": ini,
            "dataFinal": fim,
            "codigoModalidadeContratacao": 6,
            "codigoUnidadeAdministrativa": uasg,
            "cnpj": CNPJ_DIRAD,
            "pagina": 1
        }

        try:
            r = requests.get(URL_CONSULTA, params=params, timeout=15)
            if r.status_code == 200:
                for item in r.json().get("data", []):
                    objeto_encontrado = verificar_match(item.get("objetoCompra", ""))

                    if objeto_encontrado:  # Se não for None, o processo continua
                        print(f"   ✨ Match encontrado ({objeto_encontrado})! Processando arquivos...")
                        processar_arquivos(
                            drive_service,
                            item.get("orgaoEntidade", {}).get("cnpj") or CNPJ_DIRAD,
                            item.get("anoCompra"),
                            item.get("sequencialCompra"),
                            NOMES_UASG[uasg],
                            item.get("numeroCompra"),
                            objeto_encontrado  # Passamos o nome do objeto aqui
                        )
            time.sleep(1)  # Evita o bloqueio por excesso de requisições
        except Exception as e:
            print(f"❌ Erro na UASG {uasg}: {e}")


if __name__ == "__main__":
    main()
import os
import io
import time
import zipfile
from dotenv import load_dotenv
import google.generativeai as genai
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

# --- 1. CONFIGURAÇÕES ---
load_dotenv()
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))

SCOPES = ['https://www.googleapis.com/auth/drive']


def autenticar_drive():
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


# --- 2. CONFIGURAÇÃO DA IA ---

# Usaremos o 'gemini-1.5-flash'. É o mais rápido e compatível em 2026.
NOME_MODELO = "models/gemini-2.5-flash"

instrucao_sistema = """
Você é o Auditor-Geral da DIRAD/SDAP. Analise o Edital/TR/ETP em anexo.
Compare com o Manual de Padronização fornecido.
Retorne: Grau de Acurácia (0-100%), falhas críticas e um texto para Ofício.
"""

model = genai.GenerativeModel(
    model_name=NOME_MODELO,
    system_instruction=instrucao_sistema
)


def carregar_manual_referencia(caminho_pdf):
    nome_exibicao = "Manual_DIRAD_Final"
    for f in genai.list_files():
        if f.display_name == nome_exibicao:
            print(f"♻️ Manual localizado no servidor.")
            return f
    print(f"📤 Enviando manual ({caminho_pdf})...")
    file = genai.upload_file(path=caminho_pdf, display_name=nome_exibicao)
    while file.state.name == "PROCESSING":
        print(".", end="", flush=True);
        time.sleep(2)
        file = genai.get_file(file.name)
    print("\n✅ Manual pronto!")
    return file


# --- 3. LÓGICA DE AUDITORIA ---

def analisar_licitacao_completa(manual_ref, nome_identificador, lista_pdfs):
    try:
        print(f"🧐 Auditando processo: {nome_identificador}...")
        conteudo = [manual_ref]
        for nome, dados in lista_pdfs:
            conteudo.append({'mime_type': 'application/pdf', 'data': dados})

        # Chamada principal
        response = model.generate_content(["Analise este lote de licitação conforme o manual.", ] + conteudo)
        return response.text
    except Exception as e:
        print(f"❌ Erro na análise do Gemini: {e}")
        # SE DER ERRO 404, VAMOS LISTAR OS MODELOS PARA VOCÊ VER
        if "404" in str(e):
            print("\n🔍 DIAGNÓSTICO: Modelos disponíveis para sua chave:")
            for m in genai.list_models():
                if 'generateContent' in m.supported_generation_methods:
                    print(f" > {m.name}")
        return None


def salvar_relatorio(nome, texto):
    if not os.path.exists("relatorios_auditoria"): os.makedirs("relatorios_auditoria")
    caminho = f"relatorios_auditoria/Parecer_{nome.replace('.zip', '')}.txt"
    with open(caminho, "w", encoding="utf-8") as f: f.write(texto)
    print(f"💾 Salvo: {caminho}")


# --- 4. VARREDURA ---

def processar_repositorio(service, manual_ref, folder_id):
    query_pastas = f"'{folder_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    pastas = service.files().list(q=query_pastas).execute().get('files', [])

    for pasta in pastas:
        print(f"\n--- 📁 PASTA: {pasta['name']} ---")
        query_zip = f"'{pasta['id']}' in parents and trashed = false"
        arquivos = service.files().list(q=query_zip).execute().get('files', [])

        # Trava de duplicidade
        ja_processado = set()

        for z in arquivos:
            if z['name'].lower().endswith('.zip') and z['name'] not in ja_processado:
                print(f"📦 Abrindo pacote: {z['name']}")
                ja_processado.add(z['name'])

                request = service.files().get_media(fileId=z['id'])
                file_io = io.BytesIO()
                downloader = MediaIoBaseDownload(file_io, request)
                done = False
                while not done: _, done = downloader.next_chunk()

                file_io.seek(0)
                pdfs_lote = []
                with zipfile.ZipFile(file_io) as zip_ref:
                    for arq in zip_ref.namelist():
                        if arq.lower().endswith('.pdf'):
                            with zip_ref.open(arq) as p: pdfs_lote.append((arq, p.read()))

                if pdfs_lote:
                    res = analisar_licitacao_completa(manual_ref, z['name'], pdfs_lote)
                    if res: salvar_relatorio(f"{pasta['name']}_{z['name']}", res)


if __name__ == "__main__":
    ID_REPOSITORIO = "1sKcyMXIgiXsecEklW3bu3VMv_W1JO4ph"
    try:
        drive = autenticar_drive()
        manual = carregar_manual_referencia("manual_padronizacao.pdf")
        processar_repositorio(drive, manual, ID_REPOSITORIO)
        print("\n✅ Auditoria finalizada.")
    except Exception as e:
        print(f"⚠️ Erro: {e}")
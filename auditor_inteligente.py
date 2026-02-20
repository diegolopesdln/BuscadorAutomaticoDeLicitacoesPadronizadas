import os
import io
import time
import zipfile
import warnings
import re
from dotenv import load_dotenv

warnings.filterwarnings("ignore", category=FutureWarning)

import google.generativeai as genai
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

load_dotenv()
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))

SCOPES = ['https://www.googleapis.com/auth/drive']
NOME_MODELO = "models/gemini-2.5-flash"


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


def analisar_com_retry(model, conteudo, max_tentativas=5):
    for i in range(max_tentativas):
        try:
            response = model.generate_content(conteudo)
            return response.text
        except Exception as e:
            if "429" in str(e):
                print(f"⚠️ Cota atingida. Aguardando 65s...")
                time.sleep(65)
            else:
                print(f"❌ Erro na IA: {e}")
                return None
    return None


def processar_lote_completo(manual_ref, nome_zip, lista_arquivos):
    model = genai.GenerativeModel(
        model_name=NOME_MODELO,
        system_instruction=(
            "Você é o Auditor-Geral da DIRAD. Analise TODOS os documentos enviados (Edital, TR, ETP, Relação de Itens). "
            "Compare-os com o Manual de Padronização. Identifique se o objeto e as exigências batem entre os documentos. "
            "Retorne: 1. Grau de Acurácia Geral, 2. Divergências entre documentos do próprio lote, 3. Falhas críticas frente ao Manual, 4. Texto para Ofício."
        )
    )

    arquivos_gemini = [manual_ref]
    temp_files_created = []

    try:
        for nome_arq, dados_arq in lista_arquivos:
            # Limpa o nome do arquivo para evitar erro de pastas inexistentes
            nome_seguro = os.path.basename(nome_arq)
            tmp_path = f"tmp_{nome_seguro}"

            with open(tmp_path, "wb") as f:
                f.write(dados_arq)

            print(f"📤 Enviando para IA: {nome_seguro}...")
            g_file = genai.upload_file(path=tmp_path)

            while g_file.state.name == "PROCESSING":
                time.sleep(2)
                g_file = genai.get_file(g_file.name)

            arquivos_gemini.append(g_file)
            temp_files_created.append(g_file)
            os.remove(tmp_path)

        prompt = f"Analise este conjunto completo da licitação: {nome_zip}. Verifique se o TR está em harmonia com o Edital e com a Relação de Itens conforme o manual."
        resultado = analisar_com_retry(model, [prompt] + arquivos_gemini)

        for gf in temp_files_created:
            try:
                genai.delete_file(gf.name)
            except:
                pass

        return resultado
    except Exception as e:
        print(f"❌ Falha no processamento: {e}")
        return None


def processar_repositorio(service, manual_ref, folder_id):
    query_pastas = f"'{folder_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    pastas = service.files().list(q=query_pastas).execute().get('files', [])

    for pasta in pastas:
        print(f"\n--- 📁 PASTA: {pasta['name']} ---")
        query_zip = f"'{pasta['id']}' in parents and trashed = false"
        arquivos = service.files().list(q=query_zip).execute().get('files', [])

        for z in arquivos:
            if z['name'].lower().endswith('.zip'):
                # Verificação de existência do relatório
                nome_limpo_rel = "".join(
                    c for c in f"{pasta['name']}_{z['name']}" if c.isalnum() or c in (' ', '_')).replace(" ", "_")
                if os.path.exists(f"relatorios_auditoria/Parecer_{nome_limpo_rel}.txt"):
                    print(f"⏭️  Pulando {z['name']} (Já auditado).")
                    continue

                print(f"📦 Abrindo pacote: {z['name']}")
                request = service.files().get_media(fileId=z['id'])
                file_io = io.BytesIO()
                downloader = MediaIoBaseDownload(file_io, request)
                done = False
                while not done: _, done = downloader.next_chunk()

                file_io.seek(0)
                arquivos_lote = []
                with zipfile.ZipFile(file_io) as zip_ref:
                    todos_arquivos = zip_ref.namelist()
                    # Filtramos apenas PDF e DOCX (Edital e TR costumam ser esses)
                    documentos = [f for f in todos_arquivos if f.lower().endswith(('.pdf', '.docx'))]

                    print(f"🔎 Arquivos identificados no ZIP: {len(documentos)}")
                    for doc in documentos:
                        print(f"   - {doc}")
                        with zip_ref.open(doc) as p:
                            arquivos_lote.append((doc, p.read()))

                if arquivos_lote:
                    res = processar_lote_completo(manual_ref, z['name'], arquivos_lote)
                    if res:
                        if not os.path.exists("relatorios_auditoria"): os.makedirs("relatorios_auditoria")
                        caminho = f"relatorios_auditoria/Parecer_{nome_limpo_rel}.txt"
                        with open(caminho, "w", encoding="utf-8") as f:
                            f.write(res)
                        print(f"💾 Relatório salvo: {caminho}")


if __name__ == "__main__":
    ID_REPOSITORIO = "1sKcyMXIgiXsecEklW3bu3VMv_W1JO4ph"
    try:
        drive_service = autenticar_drive()
        manual_nome = "Manual_DIRAD_Final"
        manual_gemini = next((f for f in genai.list_files() if f.display_name == manual_nome), None)

        if not manual_gemini:
            manual_gemini = genai.upload_file(path="manual_padronizacao.pdf", display_name=manual_nome)
            while manual_gemini.state.name == "PROCESSING": time.sleep(2); manual_gemini = genai.get_file(
                manual_gemini.name)

        processar_repositorio(drive_service, manual_gemini, ID_REPOSITORIO)
        print("\n✅ Auditoria finalizada.")
    except Exception as e:
        print(f"⚠️ Erro Geral: {e}")
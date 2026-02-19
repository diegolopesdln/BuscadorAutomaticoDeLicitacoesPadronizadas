import os
import io
import zipfile
import rarfile  # Nova dependência
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

# --- CONFIGURAÇÃO DO EXTRATOR RAR (WINDOWS) ---
# Aponte para o executável do UnRAR (geralmente vem com o WinRAR)
rarfile.UNRAR_TOOL = r"C:\Program Files\WinRAR\UnRAR.exe"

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


def extrair_recursivo(service, folder_id, content_bytes, current_name):
    """Abre ZIPs/RARs e sobe PDFs. Suporta recursividade para ambos os formatos."""
    print(f"🔎 Analisando conteúdo de: {current_name}")

    # Define qual handler usar baseado na extensão
    try:
        file_buffer = io.BytesIO(content_bytes)
        if current_name.lower().endswith('.zip'):
            archive = zipfile.ZipFile(file_buffer)
        elif current_name.lower().endswith('.rar'):
            archive = rarfile.RarFile(file_buffer)
        else:
            return

        with archive as a:
            for filename in a.namelist():
                # 1. Processamento de PDF
                if filename.lower().endswith('.pdf'):
                    clean_name = os.path.basename(filename)
                    if not clean_name: continue

                    print(f"  📄 Extraindo PDF: {clean_name}")
                    with a.open(filename) as f:
                        data = f.read()
                        metadata = {'name': clean_name, 'parents': [folder_id]}
                        media = MediaIoBaseUpload(io.BytesIO(data), mimetype='application/pdf')
                        service.files().create(body=metadata, media_body=media).execute()

                # 2. Processamento de Recursividade (ZIP ou RAR dentro do pacote)
                elif filename.lower().endswith(('.zip', '.rar')):
                    print(f"  📦 Pacote interno detectado: {filename}. Entrando...")
                    with a.open(filename) as inner_file:
                        # Precisamos ler o conteúdo do arquivo interno para recursão
                        extrair_recursivo(service, folder_id, inner_file.read(), filename)

    except Exception as e:
        print(f"⚠️ Falha ao processar {current_name}: {e}")


def organizar_missao(service, repo_id):
    print(f"🚀 Iniciando varredura em profundidade (ZIP/RAR): {repo_id}")
    query = f"'{repo_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    pastas = service.files().list(q=query).execute().get('files', [])

    for pasta in pastas:
        print(f"\n--- 📁 PASTA: {pasta['name']} ---")
        query_files = f"'{pasta['id']}' in parents and trashed = false"
        arquivos = service.files().list(q=query_files).execute().get('files', [])

        for arq in arquivos:
            nome = arq['name']
            # Filtro atualizado para aceitar .zip e .rar
            if nome.lower().endswith(('.zip', '.rar')):
                print(f"📥 Baixando pacote principal: {nome}")

                request = service.files().get_media(fileId=arq['id'])
                fh = io.BytesIO()
                downloader = MediaIoBaseDownload(fh, request)
                done = False
                while not done:
                    _, done = downloader.next_chunk()

                # Executa a extração agnóstica ao formato
                extrair_recursivo(service, pasta['id'], fh.getvalue(), nome)

                # Marca como processado se ainda não tiver o prefixo
                if not nome.startswith('[EXTRAIDO]'):
                    service.files().update(fileId=arq['id'], body={'name': f"[EXTRAIDO]_{nome}"}).execute()


if __name__ == "__main__":
    ID_REPOSITORIO = "1sKcyMXIgiXsecEklW3bu3VMv_W1JO4ph"
    try:
        drive = autenticar_drive()
        organizar_missao(drive, ID_REPOSITORIO)
        print("\n🎯 Pipeline finalizada! Documentos extraídos (ZIP e RAR).")
    except Exception as e:
        print(f"⚠️ Erro na execução: {e}")
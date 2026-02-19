import os
import time
import zipfile
import rarfile
from dotenv import load_dotenv

# --- NOVA SDK (GOOGLE GENAI) ---
from google import genai
from google.genai import types

# --- LIBS DRIVE ---
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

# --- 1. CONFIGURAÇÕES (MODO PRO) ---
load_dotenv()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
rarfile.UNRAR_TOOL = r"C:\Program Files\WinRAR\UnRAR.exe"

SCOPES = ['https://www.googleapis.com/auth/drive']
ID_REPOSITORIO = "1sKcyMXIgiXsecEklW3bu3VMv_W1JO4ph"

# 🚀 O MODELO MAIS PODEROSO DISPONÍVEL
# Se der erro 404, mude para "gemini-2.0-flash"
NOME_MODELO = "gemini-3-pro-preview"

SYSTEM_PROMPT = """
ATUE COMO: Auditor-Geral Sênior da DIRAD/SDAP.
MISSÃO: Auditar os documentos PDF anexos (Edital, TR, ETP) cruzando com o Manual de Padronização.

RACIOCÍNIO (THINKING):
1. Identifique visualmente as cláusulas no PDF original.
2. Cruze as exigências do Manual com o texto do Edital.
3. Se houver divergência, cite a página exata.

OUTPUT (MARKDOWN):
# RELATÓRIO DE CONFORMIDADE
## 1. DADOS
* **Objeto:** [Extrair]
* **Status:** [APROVADO / REPROVADO]

## 2. CHECKLIST (Rigoroso)
| Item | Status | Evidência (Página) |
| :--- | :--- | :--- |
| Definição Objeto | [OK/ERRO] | ... |
| Justificativa | [OK/ERRO] | ... |
| Habilitação Técnica | [OK/ERRO] | ... |

## 3. FALHAS CRÍTICAS
* ❌ [Descrição detalhada do erro e impacto]

## 4. CONCLUSÃO
[Parecer técnico final]
"""


# --- 2. AUTH DRIVE ---
def autenticar_drive():
    creds = None
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except:
                if os.path.exists('token.json'): os.remove('token.json')
                return autenticar_drive()
        else:
            flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)
        with open('token.json', 'w') as f:
            f.write(creds.to_json())
    return build('drive', 'v3', credentials=creds)


# --- 3. UPLOAD NATIVO (GEMINI FILES API) ---
# Aqui está a mágica: Enviamos o PDF real para a Google processar

def upload_para_gemini(nome_arquivo, dados_bytes, mime_type="application/pdf"):
    """Sobe o arquivo para o servidor da Google (Cache Temporário)"""
    print(f"      ☁️ Uploading Nativo: {nome_arquivo}...", end="")
    try:
        # Upload direto via bytes
        file_ref = client.files.upload(
            file=dados_bytes,
            config={'mime_type': mime_type, 'display_name': nome_arquivo}
        )

        # Espera processar (Polling)
        while file_ref.state.name == "PROCESSING":
            print(".", end="", flush=True)
            time.sleep(1)
            file_ref = client.files.get(name=file_ref.name)

        if file_ref.state.name == "FAILED":
            print(" ❌ Falha no processamento remoto.")
            return None

        print(" ✅ Pronto!")
        return file_ref
    except Exception as e:
        print(f" ❌ Erro upload: {e}")
        return None


# --- 4. CORE: AUDITORIA PRO ---

def analisar_licitacao_completa(manual_ref, nome_identificador, lista_pdfs):
    print(f"🧐 Auditoria Pro (Gemini 3): {nome_identificador}...")

    # 1. Triagem (Ainda necessária para economizar tempo/cota)
    arquivos_para_enviar = []

    # Adiciona o Manual (Sempre)
    arquivos_para_enviar.append(manual_ref)

    # Filtra e Sobe os PDFs do Processo
    for nome, dados in lista_pdfs:
        nome_lower = nome.lower()
        # Filtro de relevância básico
        if any(x in nome_lower for x in ["edital", "termo", "referencia", "projeto", "etp", "estudo"]):
            # Upload Nativo
            file_ref = upload_para_gemini(nome, dados)
            if file_ref:
                arquivos_para_enviar.append(file_ref)

    if len(arquivos_para_enviar) <= 1:  # Só tem o manual
        print("      ⚠️ Nenhum documento relevante (Edital/TR/ETP) encontrado.")
        return None

    # 2. Monta Payload (Só URIs, super leve para o envio inicial)
    partes = []
    for arq in arquivos_para_enviar:
        partes.append(types.Part.from_uri(file_uri=arq.uri, mime_type=arq.mime_type))

    partes.append(types.Part.from_text(text="Analise os documentos acima com Raciocínio Profundo."))

    # 3. Request (Com Thinking Config se disponível, ou padrão)
    MAX_RETRIES = 3
    WAIT = 60

    for i in range(MAX_RETRIES):
        try:
            print(f"   🧠 Raciocinando (Tentativa {i + 1})...")
            response = client.models.generate_content(
                model=NOME_MODELO,
                contents=[types.Content(role="user", parts=partes)],
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    temperature=0.2,
                    # Habilita o "Thinking" se o modelo suportar
                    # thinking_config=types.ThinkingConfig(include_thoughts=True)
                )
            )
            return response.text
        except Exception as e:
            if "429" in str(e):
                print(f"   🛑 Cota de Tokens/Minuto cheia. Esperando {WAIT}s...")
                time.sleep(WAIT)
                WAIT += 30
            else:
                print(f"   ❌ Erro Gemini 3: {e}")
                return None


def salvar_relatorio(nome, texto):
    if not os.path.exists("relatorios_auditoria"): os.makedirs("relatorios_auditoria")
    safe = "".join([c for c in nome if c.isalpha() or c.isdigit() or c in ' _']).rstrip()
    with open(f"relatorios_auditoria/Parecer_{safe}.md", "w", encoding="utf-8") as f: f.write(texto)
    print(f"💾 Salvo!")


# --- 5. RECURSÃO (Mantida) ---
def extrair_conteudo_comprimido(nome, dados):
    pdfs = []
    fobj = io.BytesIO(dados)
    try:
        if nome.lower().endswith('.zip'):
            with zipfile.ZipFile(fobj) as z:
                for i in z.namelist():
                    if i.lower().endswith('.pdf'):
                        with z.open(i) as f:
                            pdfs.append((i, f.read()))
                    elif i.lower().endswith(('.zip', '.rar')):
                        with z.open(i) as f:
                            pdfs.extend(extrair_conteudo_comprimido(i, f.read()))
        elif nome.lower().endswith('.rar'):
            with rarfile.RarFile(fobj) as r:
                for i in r.namelist():
                    if i.lower().endswith('.pdf'):
                        with r.open(i) as f:
                            pdfs.append((i, f.read()))
                    elif i.lower().endswith(('.zip', '.rar')):
                        with r.open(i) as f:
                            pdfs.extend(extrair_conteudo_comprimido(i, f.read()))
    except:
        pass
    return pdfs


def processar_repositorio(service, manual_ref, folder_id):
    query = f"'{folder_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    pastas = service.files().list(q=query).execute().get('files', [])
    for pasta in pastas:
        print(f"\n--- 📁 {pasta['name']} ---")
        arquivos = service.files().list(q=f"'{pasta['id']}' in parents and trashed=false").execute().get('files', [])
        ja = set()
        for arq in arquivos:
            nome = arq['name'].lower()
            if (nome.endswith('.zip') or nome.endswith('.rar')) and nome not in ja:
                print(f"📦 Pacote: {arq['name']}")
                ja.add(nome)
                req = service.files().get_media(fileId=arq['id'])
                fh = io.BytesIO()
                dl = MediaIoBaseDownload(fh, req)
                done = False
                while not done: _, done = dl.next_chunk()

                pdfs = extrair_conteudo_comprimido(arq['name'], fh.getvalue())
                if pdfs:
                    res = analisar_licitacao_completa(manual_ref, arq['name'], pdfs)
                    if res: salvar_relatorio(f"{pasta['name']}_{arq['name']}", res)


if __name__ == "__main__":
    print("🚀 Iniciando Auditoria v6.0 (Gemini 3 Pro Nativo)...")
    try:
        drive = autenticar_drive()

        # Upload do Manual uma vez só (Nativo)
        if os.path.exists("manual_padronizacao.pdf"):
            print("📤 Subindo Manual para o Gemini Cloud...")
            with open("manual_padronizacao.pdf", "rb") as f:
                manual_ref = upload_para_gemini("Manual_Padronizacao", f.read())

            if manual_ref:
                processar_repositorio(drive, manual_ref, ID_REPOSITORIO)
        else:
            print("❌ Manual não encontrado.")
    except Exception as e:
        print(f"🔥 Erro: {e}")
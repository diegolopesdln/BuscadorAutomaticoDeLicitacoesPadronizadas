import os
import io
import time
import zipfile
import rarfile
from dotenv import load_dotenv

# --- NOVA SDK DO GEMINI ---
from google import genai
from google.genai import types

# --- LIBS DO DRIVE ---
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

# --- LIB DE LEITURA DE PDF ---
from pypdf import PdfReader

# --- 1. CONFIGURAÇÕES ---
load_dotenv()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
rarfile.UNRAR_TOOL = r"C:\Program Files\WinRAR\UnRAR.exe"
SCOPES = ['https://www.googleapis.com/auth/drive']
ID_REPOSITORIO = "1sKcyMXIgiXsecEklW3bu3VMv_W1JO4ph"
NOME_MODELO = "gemini-2.0-flash"

# Limite de caracteres por arquivo para não estourar a cota (aprox. 150k tokens)
LIMITE_CARACTERES_POR_ARQUIVO = 300000

SYSTEM_PROMPT = """
ATUE COMO: Auditor-Geral Sênior da DIRAD/SDAP (FAB).
SUA MISSÃO: Auditar os textos extraídos dos artefatos de licitação (Edital, TR, ETP) comparando-os com o Manual de Padronização.

DIRETRIZES:
1. Cite a página/item do Manual para cada erro.
2. Se o texto parecer truncado, analise o que estiver disponível.

OUTPUT (MARKDOWN):
# RELATÓRIO DE CONFORMIDADE
## 1. DADOS
* **Objeto:** ...
## 2. CHECKLIST
| Item | Status | Ref |
| :--- | :--- | :--- |
| Definição Objeto | [OK/ERRO] | ... |
## 3. FALHAS CRÍTICAS
* ❌ [Descrição]
## 4. MINUTA DE PARECER
[Texto formal]
"""


# --- 2. AUTH DO DRIVE ---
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
        with open('token.json', 'w') as token:
            token.write(creds.to_json())
    return build('drive', 'v3', credentials=creds)


def carregar_manual_referencia(caminho_pdf):
    # O Manual a gente envia como arquivo mesmo, pois ele fica em cache
    print(f"📤 Uploading Manual de Referência ({caminho_pdf})...")
    try:
        file_ref = client.files.upload(file=caminho_pdf)
        print(f"✅ Manual enviado! URI: {file_ref.uri}")
        while file_ref.state.name == "PROCESSING":
            time.sleep(2)
            file_ref = client.files.get(name=file_ref.name)
        return file_ref
    except Exception as e:
        print(f"❌ Erro ao subir manual: {e}")
        return None


# --- 3. EXTRAÇÃO DE TEXTO PURO (A MÁGICA DA LEVEZA) ---

def extrair_texto_pdf(nome_arquivo, dados_bytes):
    """
    Transforma o PDF binário em TEXTO PURO.
    Retorna: (Booleano se é relevante, String com o texto)
    """
    try:
        leitor = PdfReader(io.BytesIO(dados_bytes))
        texto_completo = ""

        # 1. Leitura inicial para triagem
        paginas_triagem = min(3, len(leitor.pages))
        texto_triagem = ""
        for i in range(paginas_triagem):
            t = leitor.pages[i].extract_text()
            if t: texto_triagem += t.lower() + "\n"

        nome_lower = nome_arquivo.lower()

        # 2. Filtros de Exclusão (LIXO)
        termos_lixo = ["minuta", "ata de", "planilha", "custos", "mapa", "portaria", "declaração", "checklist"]
        if any(bad in nome_lower for bad in termos_lixo):
            return False, None  # Ignora

        # 3. Filtros de Inclusão (OURO)
        termos_ouro = ["edital", "termo de referência", "projeto básico", "estudo técnico", "etp"]
        eh_relevante = False

        if any(good in nome_lower for good in termos_ouro):
            eh_relevante = True
        elif any(good in texto_triagem for good in termos_ouro):
            eh_relevante = True
        elif len(leitor.pages) > 10:  # Arquivos grandes costumam ser Editais
            eh_relevante = True

        if not eh_relevante:
            return False, None

        # 4. Extração Completa (Se passou na triagem)
        for pagina in leitor.pages:
            t = pagina.extract_text()
            if t: texto_completo += t + "\n"

        # Truncamento de Segurança (Cota)
        if len(texto_completo) > LIMITE_CARACTERES_POR_ARQUIVO:
            texto_completo = texto_completo[
                                 :LIMITE_CARACTERES_POR_ARQUIVO] + "\n...[TEXTO TRUNCADO POR LIMITE DE COTA]..."

        return True, f"--- INÍCIO DO ARQUIVO: {nome_arquivo} ---\n{texto_completo}\n--- FIM DO ARQUIVO ---\n"

    except Exception as e:
        print(f"      ⚠️ Erro ao ler texto de {nome_arquivo}: {e}")
        return False, None


# --- 4. CORE: LÓGICA DE AUDITORIA ---

def analisar_licitacao_completa(manual_ref, nome_identificador, lista_pdfs):
    MAX_TENTATIVAS = 3
    TEMPO_ESPERA = 60

    print(f"🧐 Iniciando Auditoria: {nome_identificador}...")

    # Payload de Texto Gigante
    texto_para_ia = ""
    arquivos_processados = 0

    print("   📝 Extraindo texto dos PDFs...")
    for nome, dados in lista_pdfs:
        relevante, conteudo_texto = extrair_texto_pdf(nome, dados)
        if relevante and conteudo_texto:
            print(f"      ✅ Texto extraído: {nome} ({len(conteudo_texto)} chars)")
            texto_para_ia += conteudo_texto
            arquivos_processados += 1
        else:
            pass  # Ignorado silenciosamente ou com log leve

    if arquivos_processados == 0:
        print("   ⚠️ Nenhum texto relevante extraído. Pulando.")
        return None

    # Monta Payload Híbrido: Manual (Arquivo) + Textão dos PDFs (String)
    partes_conteudo = []

    # Adiciona o Manual
    partes_conteudo.append(types.Content(
        role="user",
        parts=[types.Part.from_uri(file_uri=manual_ref.uri, mime_type=manual_ref.mime_type)]
    ))

    # Adiciona o TEXTÃO
    partes_conteudo.append(types.Content(
        role="user",
        parts=[types.Part.from_text(text=f"Analise os documentos abaixo:\n{texto_para_ia}")]
    ))

    # Loop de Envio
    for tentativa in range(1, MAX_TENTATIVAS + 1):
        try:
            print(f"   🔄 Tentativa {tentativa} enviando...")
            response = client.models.generate_content(
                model=NOME_MODELO,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    temperature=0.2
                ),
                contents=partes_conteudo
            )
            return response.text
        except Exception as e:
            if "429" in str(e):
                print(f"   🛑 Cota excedida. Aguardando {TEMPO_ESPERA}s...")
                time.sleep(TEMPO_ESPERA)
                TEMPO_ESPERA += 30
            else:
                print(f"   ❌ Erro API: {e}")
                return None


def salvar_relatorio(nome, texto):
    if not os.path.exists("relatorios_auditoria"): os.makedirs("relatorios_auditoria")
    safe_name = "".join([c for c in nome if c.isalpha() or c.isdigit() or c == ' ' or c == '_']).rstrip()
    caminho = f"relatorios_auditoria/Parecer_{safe_name}.md"
    with open(caminho, "w", encoding="utf-8") as f: f.write(texto)
    print(f"💾 Salvo: {caminho}")


# --- 5. EXTRAÇÃO RECURSIVA ---

def extrair_conteudo_comprimido(nome_arquivo, dados_bytes):
    pdfs = []
    file_obj = io.BytesIO(dados_bytes)
    try:
        if nome_arquivo.lower().endswith('.zip'):
            with zipfile.ZipFile(file_obj) as z:
                for item in z.namelist():
                    if item.lower().endswith('.pdf'):
                        with z.open(item) as f:
                            pdfs.append((item, f.read()))
                    elif item.lower().endswith(('.zip', '.rar')):
                        with z.open(item) as f:
                            pdfs.extend(extrair_conteudo_comprimido(item, f.read()))
        elif nome_arquivo.lower().endswith('.rar'):
            with rarfile.RarFile(file_obj) as r:
                for item in r.namelist():
                    if item.lower().endswith('.pdf'):
                        with r.open(item) as f:
                            pdfs.append((item, f.read()))
                    elif item.lower().endswith(('.zip', '.rar')):
                        with r.open(item) as f:
                            pdfs.extend(extrair_conteudo_comprimido(item, f.read()))
    except Exception as e:
        print(f"⚠️ Erro extração {nome_arquivo}: {e}")
    return pdfs


def processar_repositorio(service, manual_ref, folder_id):
    query = f"'{folder_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    pastas = service.files().list(q=query).execute().get('files', [])
    for pasta in pastas:
        print(f"\n--- 📁 AUDITANDO: {pasta['name']} ---")
        arquivos = service.files().list(q=f"'{pasta['id']}' in parents and trashed=false").execute().get('files', [])
        ja_feito = set()
        for arq in arquivos:
            nome = arq['name'].lower()
            if (nome.endswith('.zip') or nome.endswith('.rar')) and nome not in ja_feito:
                print(f"📦 Baixando: {arq['name']}")
                ja_feito.add(nome)
                req = service.files().get_media(fileId=arq['id'])
                fh = io.BytesIO()
                dl = MediaIoBaseDownload(fh, req)
                done = False
                while not done: _, done = dl.next_chunk()

                pdfs = extrair_conteudo_comprimido(arq['name'], fh.getvalue())
                if pdfs:
                    res = analisar_licitacao_completa(manual_ref, arq['name'], pdfs)
                    if res: salvar_relatorio(pasta['name'], arq['name'], res)


if __name__ == "__main__":
    try:
        print("🚀 Iniciando Auditoria v4.0 (Text-Only Mode)...")
        drive = autenticar_drive()
        if os.path.exists("manual_padronizacao.pdf"):
            manual = carregar_manual_referencia("manual_padronizacao.pdf")
            if manual: processar_repositorio(drive, manual, ID_REPOSITORIO)
    except Exception as e:
        print(f"🔥 Erro Fatal: {e}")
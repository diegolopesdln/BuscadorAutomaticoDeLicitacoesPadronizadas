import os
import io
import re
import time
import warnings
import PyPDF2
import unicodedata
from dotenv import load_dotenv

# Silencia avisos de bibliotecas legadas
warnings.filterwarnings("ignore", category=FutureWarning)

import google.generativeai as genai
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

# --- 1. CONFIGURAÇÕES ---
load_dotenv()
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))

SCOPES = [
    'https://www.googleapis.com/auth/drive',
    'https://www.googleapis.com/auth/documents'
]

# Modelo estável com alta capacidade de processamento
NOME_MODELO = "models/gemini-2.5-flash"


def autenticar_servicos():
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
    return build('drive', 'v3', credentials=creds), build('docs', 'v1', credentials=creds)


def remover_acentos(txt):
    return ''.join(c for c in unicodedata.normalize('NFD', txt) if unicodedata.category(c) != 'Mn')


def limpar_markdown(texto):
    """Remove marcações de Markdown para o Google Docs."""
    texto = texto.replace('**', '').replace('*', '').replace('__', '')
    texto = re.sub(r'^#+\s*', '', texto, flags=re.MULTILINE)
    texto = re.sub(r'^>\s*', '', texto, flags=re.MULTILINE)
    return texto


# --- 2. TRIAGEM DE DOCUMENTOS ---

def classificar_documento(nome_arq, dados_bytes):
    nome_norm = remover_acentos(nome_arq.lower())
    lixo = ['relacao', 'planilha', 'cotacao', 'pesquisa', 'justificativa', 'empenho', 'sigilo', 'vistoria',
            'tributario', 'encargos', 'minuta', 'portaria', 'ata', 'contrato', 'declaracao', 'oficio', 'modelo',
            'proposta', 'memoria']
    if any(x in nome_norm for x in lixo): return False, None
    if any(x in nome_norm for x in ['etp', 'estudo tecnico']): return True, "ETP"
    if any(x in nome_norm for x in ['edital', 'pr ', 'pe ']): return True, "EDITAL"
    if 'termo de referencia' in nome_norm or nome_norm.startswith('tr'): return True, "TR"
    return False, None


# --- 3. AUDITORIA TÉCNICA (REGRAS DE REDAÇÃO E ISOLAMENTO) ---

def processar_lote_completo(manual_ref, nome_pasta, lista_arquivos):
    instrucao_sistema = (
        "Você é o Auditor-Geral da DIRAD/SDAP. Redija um Parecer Técnico formal e discursivo.\n\n"
        "⚠️ REGRA DE OURO (ISOLAMENTO DE CAPÍTULO):\n"
        "1. Identifique o objeto central (Limpeza, Manutenção Predial, Refrigeração ou Viaturas).\n"
        "2. Utilize EXCLUSIVAMENTE o capítulo do manual referente a este objeto.\n"
        "3. Não mencione critérios de outros capítulos.\n\n"
        "⚠️ REGRAS DE REDAÇÃO INSTITUCIONAL:\n"
        "1. PROIBIDO: Mencionar nomes de pastas (ex: 'GAP-RJ_LIMPEZA...').\n"
        "2. OBRIGATÓRIO: Extraia o objeto oficial da licitação do Termo de Referência (TR). Use essa descrição no parágrafo inicial.\n"
        "3. Inicie o texto diretamente no tópico: '1. Introdução e Objeto'. Não repita títulos externos.\n\n"
        "⚠️ ESTRUTURA DO TEXTO:\n"
        "## 1. Introdução e Objeto\n"
        "## 2. Análise de Conformidade e Acurácia\n"
        "## 3. Conclusão e Recomendações"
    )

    model = genai.GenerativeModel(model_name=NOME_MODELO, system_instruction=instrucao_sistema)
    arquivos_gemini = [manual_ref]
    temp_remote_files = []

    try:
        for i, (nome_arq, dados_arq) in enumerate(lista_arquivos):
            nome_seguro = f"tmp_{i}_{os.path.basename(nome_arq)}"
            with open(nome_seguro, "wb") as f:
                f.write(dados_arq)
            g_file = genai.upload_file(path=nome_seguro, display_name=nome_seguro)
            while g_file.state.name == "PROCESSING": time.sleep(2); g_file = genai.get_file(g_file.name)
            arquivos_gemini.append(g_file)
            temp_remote_files.append(g_file)
            os.remove(nome_seguro)

        prompt = "Auditoria técnica: extraia o objeto oficial do TR/Edital. Proibido citar nome de pastas ou diretórios."

        for tentativa in range(5):
            try:
                response = model.generate_content([prompt] + arquivos_gemini)
                for gf in temp_remote_files:
                    try:
                        genai.delete_file(gf.name)
                    except:
                        pass
                return response.text
            except Exception as e:
                if "429" in str(e):
                    time.sleep(60)
                else:
                    raise e
        return None
    except Exception as e:
        print(f"❌ Erro IA: {e}");
        return None


# --- 4. GOOGLE DOCS (AJUSTE DE BRASÃO PARA 120 PT) ---

def criar_parecer_google_docs(drive_service, docs_service, folder_id, titulo_doc, conteudo_ia):
    conteudo_limpo = limpar_markdown(conteudo_ia)
    body = {'name': titulo_doc, 'mimeType': 'application/vnd.google-apps.document', 'parents': [folder_id]}
    doc = drive_service.files().create(body=body, fields='id').execute()
    doc_id = doc.get('id')

    header_text = (
        "\n"  # Linha 1: Brasão
        "MINISTÉRIO DA DEFESA\n"
        "COMANDO DA AERONÁUTICA\n"
        "DIRETORIA DE ADMINISTRAÇÃO DA AERONÁUTICA\n"
        "SUBDIRETORIA DE APOIO ADMINISTRATIVO\n\n"
    )

    titulo_central = "PARECER DE CONFORMIDADE\n\n"

    id_imagem_drive = "16F9uAp2v5oGyPSUgNrA3wRnO3Pj2SXPQ"
    brasao_url = f"https://drive.google.com/thumbnail?authuser=0&sz=w320&id={id_imagem_drive}"

    len_header = len(header_text)
    len_titulo = len(titulo_central)
    total_doc_len = 1 + len_header + len_titulo + len(conteudo_limpo) + 2

    requests = [
        # Inserir Hierarquia
        {'insertText': {'location': {'index': 1}, 'text': header_text}},

        # Inserir Brasão (Aumentado para 120 PT para impacto visual oficial)
        {'insertInlineImage': {
            'location': {'index': 1},
            'uri': brasao_url,
            'objectSize': {'height': {'magnitude': 120, 'unit': 'PT'}, 'width': {'magnitude': 120, 'unit': 'PT'}}
        }},

        # Formatar Cabeçalho: Centralizado e Espaçamento Simples
        {'updateParagraphStyle': {
            'range': {'startIndex': 1, 'endIndex': len_header + 1},
            'paragraphStyle': {'alignment': 'CENTER', 'lineSpacing': 100},
            'fields': 'alignment,lineSpacing'
        }},

        # Inserir e Formatar Título: Negrito, Centralizado
        {'insertText': {'location': {'index': len_header + 2}, 'text': titulo_central}},
        {'updateTextStyle': {
            'range': {'startIndex': len_header + 2, 'endIndex': len_header + 2 + len_titulo},
            'textStyle': {'bold': True},
            'fields': 'bold'
        }},
        {'updateParagraphStyle': {
            'range': {'startIndex': len_header + 2, 'endIndex': len_header + 2 + len_titulo},
            'paragraphStyle': {'alignment': 'CENTER'},
            'fields': 'alignment'
        }},

        # Inserir Conteúdo da IA
        {'insertText': {'location': {'index': len_header + len_titulo + 2}, 'text': f"\n{conteudo_limpo}"}},

        # Arial 12 Global
        {'updateTextStyle': {
            'range': {'startIndex': 1, 'endIndex': total_doc_len},
            'textStyle': {'weightedFontFamily': {'fontFamily': 'Arial'}, 'fontSize': {'magnitude': 12, 'unit': 'PT'}},
            'fields': 'weightedFontFamily,fontSize'
        }},

        # Formatar Corpo: Justificado e Espaçamento 1.5
        {'updateParagraphStyle': {
            'range': {'startIndex': len_header + len_titulo + 2, 'endIndex': total_doc_len},
            'paragraphStyle': {'alignment': 'JUSTIFIED', 'lineSpacing': 150},
            'fields': 'alignment,lineSpacing'
        }}
    ]

    docs_service.documents().batchUpdate(documentId=doc_id, body={'requests': requests}).execute()
    return doc_id


# --- 5. EXECUÇÃO ---

def executar_fluxo(drive_serv, docs_serv, manual_ref, folder_id):
    pastas = drive_serv.files().list(
        q=f"'{folder_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false").execute().get(
        'files', [])

    for pasta in pastas:
        if pasta['name'] == "BRASÃO DA REPÚBLICA": continue
        print(f"\n--- 📁 ANALISANDO: {pasta['name']} ---")

        arquivos_drive = drive_serv.files().list(q=f"'{pasta['id']}' in parents and trashed = false").execute().get(
            'files', [])

        if any("Parecer_Tecnico_" in a['name'] for a in arquivos_drive):
            print("⏭️  Parecer já existente. Pulando...");
            continue

        lote_ouro = []
        for arq in arquivos_drive:
            if arq['name'].lower().endswith(('.pdf', '.docx')):
                request = drive_serv.files().get_media(fileId=arq['id'])
                file_io = io.BytesIO()
                downloader = MediaIoBaseDownload(file_io, request)
                done = False
                while not done: _, done = downloader.next_chunk()
                bytes_arq = file_io.getvalue()
                eh_ouro, tipo = classificar_documento(arq['name'], bytes_arq)
                if eh_ouro: lote_ouro.append((arq['name'], bytes_arq))

        if lote_ouro:
            print(f"🧠 Redigindo parecer focado...")
            res_texto = processar_lote_completo(manual_ref, pasta['name'], lote_ouro)
            if res_texto:
                nome_doc_drive = f"Parecer_Tecnico_{pasta['name'].replace(' ', '_')}"
                criar_parecer_google_docs(drive_serv, docs_serv, pasta['id'], nome_doc_drive, res_texto)
                print("✨ Parecer finalizado com brasão em 120 PT.")


if __name__ == "__main__":
    ID_REPOSITORIO = "1sKcyMXIgiXsecEklW3bu3VMv_W1JO4ph"
    try:
        dr_s, dc_s = autenticar_servicos()
        manual = next((f for f in genai.list_files() if f.display_name == "Manual_DIRAD_vFinal"), None)
        if not manual:
            manual = genai.upload_file(path="manual_padronizacao.pdf", display_name="Manual_DIRAD_vFinal")
            while manual.state.name == "PROCESSING": time.sleep(2); manual = genai.get_file(manual.name)

        executar_fluxo(dr_s, dc_s, manual, ID_REPOSITORIO)
        print("\n✅ Auditoria finalizada.")
    except Exception as e:
        print(f"⚠️ Erro Geral: {e}")
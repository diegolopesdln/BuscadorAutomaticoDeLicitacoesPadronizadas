import os
import io
import time
import warnings
import PyPDF2
import unicodedata
from dotenv import load_dotenv

# Silencia avisos de bibliotecas antigas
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


# --- FUNÇÃO AUXILIAR PARA TEXTOS ---
def remover_acentos(txt):
    """Remove acentos para facilitar a busca de palavras-chave"""
    return ''.join(c for c in unicodedata.normalize('NFD', txt) if unicodedata.category(c) != 'Mn')


# --- 2. TRIAGEM LOCAL DE ARQUIVOS (TIER 1 e TIER 2) ---

# --- 2. TRIAGEM LOCAL DE ARQUIVOS (TIER 1 e TIER 2) ---

def classificar_documento(nome_arq, dados_bytes):
    """
    Tier 1: Analisa o Nome do Arquivo.
    Tier 2: Analisa o Conteúdo do PDF (se o nome for ambíguo).
    """
    # Normaliza o nome do arquivo (minúsculo e sem acento)
    nome_norm = remover_acentos(nome_arq.lower())

    # --- TIER 1.5: FAST-FAIL (Rejeição Imediata de Lixo Conhecido) ---
    # REMOVIDO: 'tco'
    lixo_conhecido = [
        'relacao', 'grupo', 'planilha', 'cotacao', 'pesquisa', 'justificativa',
        'empenho', 'sigilo', 'vistoria', 'tributario', 'encargos',
        'minuta', 'portaria', 'ata', 'contrato', 'declaracao', 'declara', 'oficio',
        'modelo', 'proposta', 'memoria', 'conhecimento'
    ]
    if any(lixo in nome_norm for lixo in lixo_conhecido):
        return False, None

    # --- TIER 1: FAST-PASS (Aprovação Imediata pelo Nome) ---
    if 'etp' in nome_norm or 'estudo tecnico' in nome_norm or 'preliminar' in nome_norm:
        if not any(x in nome_norm for x in ['memoria', 'apendice']):
            return True, "ETP"

    # ADICIONADO: 'pr ' (Pregão) e 'pe ' (Pregão Eletrônico)
    if 'edital' in nome_norm or 'pr ' in nome_norm or 'pe ' in nome_norm:
        return True, "EDITAL"

    if 'imr' in nome_norm or 'medicao' in nome_norm:
        return True, "IMR"

    if 'termo de referencia' in nome_norm or ' tr.' in nome_norm or '- tr' in nome_norm or '_tr' in nome_norm or nome_norm.startswith(
            'tr'):
        return True, "TR"

    # Se for DOCX e não passou no Fast-Pass do nome, descarta
    if not nome_norm.endswith('.pdf'):
        return False, None

    # --- TIER 2: DEEP INSPECTION (Leitura das 5 primeiras páginas do PDF) ---
    try:
        leitor = PyPDF2.PdfReader(io.BytesIO(dados_bytes))
        texto_inicial = ""

        num_paginas = min(5, len(leitor.pages))
        for i in range(num_paginas):
            pagina = leitor.pages[i]
            texto_extraido = pagina.extract_text()
            if texto_extraido:
                texto_inicial += remover_acentos(texto_extraido.upper()) + "\n"

        # Heurística pelo conteúdo do texto
        if "ESTUDO TECNICO PRELIMINAR" in texto_inicial or " ETP " in texto_inicial:
            return True, "ETP (Via Conteúdo)"
        if "TERMO DE REFERENCIA" in texto_inicial or "PROJETO BASICO" in texto_inicial:
            return True, "TR (Via Conteúdo)"
        if "EDITAL" in texto_inicial and (
                "PREGAO" in texto_inicial or "CONCORRENCIA" in texto_inicial or "LICITACAO" in texto_inicial):
            return True, "EDITAL (Via Conteúdo)"
        if "INSTRUMENTO DE MEDICAO" in texto_inicial or " IMR " in texto_inicial:
            return True, "IMR (Via Conteúdo)"

        return False, None

    except Exception as e:
        return False, None

# --- 3. LÓGICA DE AUDITORIA ---

def analisar_com_retry(model, conteudo, max_tentativas=5):
    """Tenta analisar e, se bater na cota, espera o tempo necessário."""
    for i in range(max_tentativas):
        try:
            response = model.generate_content(conteudo)
            return response.text
        except Exception as e:
            if "429" in str(e):
                print(f"⚠️ Cota atingida. Aguardando 65s para tentar novamente...")
                time.sleep(65)
            else:
                print(f"❌ Erro na IA: {e}")
                raise e
    return None


def processar_lote_completo(manual_ref, nome_pasta, lista_arquivos):
    """Faz upload dos arquivos filtrados para o Gemini e solicita auditoria cruzada."""
    model = genai.GenerativeModel(
        model_name=NOME_MODELO,
        system_instruction=(
            "Você é o Auditor-Geral da DIRAD/SDAP. Sua missão é realizar uma auditoria cruzada estrita.\n"
            "Você receberá apenas os documentos essenciais (Edital, TR, ETP e, se houver, IMR).\n"
            "1. Compare os dados entre eles: O objeto é o mesmo em todos? As quantidades batem? As justificativas estão alinhadas?\n"
            "2. Verifique a conformidade de cada um frente ao 'Manual de Padronização' fornecido.\n"
            "Retorne um relatório estruturado: Grau de Acurácia (0-100%), Conflitos entre Documentos, Falhas frente ao Manual e Texto para Ofício."
        )
    )

    arquivos_gemini = [manual_ref]
    temp_remote_files = []

    try:
        print(f"🚀 Enviando {len(lista_arquivos)} arquivos de ouro para a IA...")
        for i, (nome_arq, dados_arq) in enumerate(lista_arquivos):
            nome_seguro = f"tmp_{i}_{os.path.basename(nome_arq)}"

            with open(nome_seguro, "wb") as f:
                f.write(dados_arq)

            g_file = genai.upload_file(path=nome_seguro, display_name=nome_seguro)

            while g_file.state.name == "PROCESSING":
                time.sleep(2)
                g_file = genai.get_file(g_file.name)

            arquivos_gemini.append(g_file)
            temp_remote_files.append(g_file)
            os.remove(nome_seguro)

        prompt = f"Analise o processo de licitação: {nome_pasta}. Realize o cruzamento de dados entre os arquivos fornecidos."
        resultado = analisar_com_retry(model, [prompt] + arquivos_gemini)

        # Limpeza
        for gf in temp_remote_files:
            try:
                genai.delete_file(gf.name)
            except:
                pass

        return resultado
    except Exception as e:
        erro_msg = str(e)
        print(f"❌ Falha no processamento do lote: {erro_msg}")

        # Limpeza de emergência caso quebre no meio do upload
        for gf in temp_remote_files:
            try:
                genai.delete_file(gf.name)
            except:
                pass

        return f"⚠️ AUDITORIA FALHOU PARA ESTE LOTE.\n\nMotivo técnico: {erro_msg}\n\nAção necessária: Verificar manualmente."


# --- 4. VARREDURA E GESTÃO ---

def processar_repositorio(service, manual_ref, folder_id):
    query_pastas = f"'{folder_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    pastas = service.files().list(q=query_pastas).execute().get('files', [])

    for pasta in pastas:
        print(f"\n--- 📁 PASTA LIDA: {pasta['name']} ---")

        nome_limpo_rel = "".join(c for c in pasta['name'] if c.isalnum() or c in (' ', '_')).replace(" ", "_")
        caminho_final = f"relatorios_auditoria/Parecer_{nome_limpo_rel}.txt"

        if os.path.exists(caminho_final):
            print(f"⏭️  Pulando a pasta '{pasta['name']}' (Relatório já existe).")
            continue

        query_arquivos = f"'{pasta['id']}' in parents and trashed = false"
        arquivos = service.files().list(q=query_arquivos).execute().get('files', [])

        arquivos_lote = []

        for arq in arquivos:
            nome_arq = arq['name']

            if nome_arq.lower().endswith(('.pdf', '.docx')) and not nome_arq.startswith('.'):

                # Faz o download para a memória
                request = service.files().get_media(fileId=arq['id'])
                file_io = io.BytesIO()
                downloader = MediaIoBaseDownload(file_io, request)

                done = False
                while not done:
                    _, done = downloader.next_chunk()

                bytes_arquivo = file_io.getvalue()

                # --- TRIAGEM LOCAL (V2.0 com Fast-Pass e Fast-Fail) ---
                eh_valido, tipo_doc = classificar_documento(nome_arq, bytes_arquivo)

                if eh_valido:
                    print(f"    ✅ Ouro detectado: {nome_arq} -> Classificação: [{tipo_doc}]")
                    arquivos_lote.append((nome_arq, bytes_arquivo))
                else:
                    print(f"    🗑️ Lixo descartado: {nome_arq}")

        if arquivos_lote:
            print(f"🧠 Lote limpo com {len(arquivos_lote)} documento(s)! Iniciando LLM...")
            res = processar_lote_completo(manual_ref, pasta['name'], arquivos_lote)

            if res:
                if not os.path.exists("relatorios_auditoria"):
                    os.makedirs("relatorios_auditoria")
                with open(caminho_final, "w", encoding="utf-8") as f:
                    f.write(res)
                print(f"💾 Relatório salvo: {caminho_final}")
        else:
            print(f"⚠️ Nenhum documento de ouro encontrado na pasta '{pasta['name']}'.")


if __name__ == "__main__":
    ID_REPOSITORIO = "1sKcyMXIgiXsecEklW3bu3VMv_W1JO4ph"
    try:
        drive_service = autenticar_drive()

        manual_nome = "Manual_DIRAD_Final"
        manual_gemini = next((f for f in genai.list_files() if f.display_name == manual_nome), None)

        if not manual_gemini:
            print("📤 Enviando Manual de Referência...")
            manual_gemini = genai.upload_file(path="manual_padronizacao.pdf", display_name=manual_nome)
            while manual_gemini.state.name == "PROCESSING":
                time.sleep(2)
                manual_gemini = genai.get_file(manual_gemini.name)

        processar_repositorio(drive_service, manual_gemini, ID_REPOSITORIO)
        print("\n✅ Auditoria finalizada.")

    except Exception as e:
        print(f"⚠️ Erro Geral: {e}")
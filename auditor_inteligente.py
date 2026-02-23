import os, io, re, time, warnings, unicodedata
from dotenv import load_dotenv

warnings.filterwarnings("ignore", category=FutureWarning)
import google.generativeai as genai
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

# --- CONFIGURAÇÕES DE AMBIENTE ---
load_dotenv()
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
SCOPES = ['https://www.googleapis.com/auth/drive', 'https://www.googleapis.com/auth/documents']
NOME_MODELO = "gemini-2.5-flash"

# --- CONFIGURAÇÃO DO MANUAL LOCAL ---
# Certifique-se de que o arquivo PDF esteja na mesma pasta deste script
NOME_MANUAL_LOCAL = "Manual_de_Padronizacao_DIRAD.pdf"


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


def obter_manual_local_gemini():
    """Lê o manual da pasta local e faz o upload para o Gemini"""
    try:
        caminho_manual = os.path.join(os.path.dirname(__file__), NOME_MANUAL_LOCAL)
        if not os.path.exists(caminho_manual):
            print(f"❌ Erro: O arquivo {NOME_MANUAL_LOCAL} não foi encontrado na pasta.")
            return None

        print(f"📖 Carregando Manual de Referência Local: {NOME_MANUAL_LOCAL}...")
        g_file = genai.upload_file(path=caminho_manual)

        while g_file.state.name == "PROCESSING":
            time.sleep(1.5)
            g_file = genai.get_file(g_file.name)

        print("✅ Manual carregado com sucesso no Gemini.")
        return g_file
    except Exception as e:
        print(f"⚠️ Erro ao carregar manual local: {e}")
        return None


def remover_acentos(txt):
    return ''.join(c for c in unicodedata.normalize('NFD', txt) if unicodedata.category(c) != 'Mn')


def limpar_markdown(texto):
    texto = texto.replace('**', '').replace('*', '').replace('__', '')
    texto = re.sub(r'^#+\s*', '', texto, flags=re.MULTILINE)
    return texto


def classificar_documento(nome_arq, dados_bytes):
    n_raw = nome_arq.lower()
    n_norm = remover_acentos(n_raw).replace('╡', 'i').replace('╥', 'e')

    # 🚫 FILTRO SNIPER: Bloqueio de lixo administrativo/numérico
    lixo_fatal = ['memor', 'calcul', 'planilh', 'orcament', 'encargo', 'tribut', 'art', 'cronogram', 'mapa', 'demanda',
                  'declarac', 'regime', 'comparat', 'modelo', 'minuta', 'proposta', 'ata']
    if any(x in n_norm for x in lixo_fatal):
        return False, None

    # ✨ DOCUMENTOS DE OURO (Regex para capturar erros de encoding)
    if re.search(r'termo de refer.ncia', n_raw) or re.search(r'\btr\b', n_norm) or '- tr' in n_norm: return True, "TR"
    if re.search(r'estudo t.cnico', n_raw) or 'etp' in n_norm: return True, "ETP"
    if 'imr' in n_norm or 'medicao de resultado' in n_norm: return True, "IMR"
    if 'edital' in n_norm or 'pe ' in n_norm or 'pr ' in n_norm: return True, "EDITAL"

    return False, None


def processar_lote_completo(manual_ref, nome_pasta, lista_arquivos, ausentes):
    instrucao = "Você é o Auditor-Geral da DIRAD/SDAP. Redija um Parecer Técnico formal e analítico, baseando-se no Manual de Padronização fornecido."
    model = genai.GenerativeModel(model_name=NOME_MODELO, system_instruction=instrucao)
    arquivos_gemini = [manual_ref]
    temp_remote_files = []

    try:
        for i, (nome_arq, dados_arq) in enumerate(lista_arquivos):
            path = f"tmp_{i}.pdf"
            with open(path, "wb") as f:
                f.write(dados_arq)
            g_file = genai.upload_file(path=path)
            while g_file.state.name == "PROCESSING": time.sleep(1.5); g_file = genai.get_file(g_file.name)
            arquivos_gemini.append(g_file)
            temp_remote_files.append(g_file)
            os.remove(path)

        prompt = f"Realize a auditoria da licitação {nome_pasta}. Verifique a conformidade dos itens e cite se faltam documentos: {', '.join(ausentes)}."
        response = model.generate_content([prompt] + arquivos_gemini)

        for gf in temp_remote_files:
            try:
                genai.delete_file(gf.name)
            except:
                pass
        return response.text
    except Exception as e:
        if "400" in str(e) or "limit" in str(e).lower():
            print(f"   ⚠️ Lote excede 1000 páginas. Removendo arquivo pesado e re-tentando...")
            return processar_lote_completo(manual_ref, nome_pasta, lista_arquivos[:-1],
                                           ausentes + ["Arquivo omitido por limite de tamanho"])
        return None


def criar_parecer_google_docs(drive_serv, docs_serv, folder_id, titulo_doc, conteudo_ia):
    conteudo_limpo = limpar_markdown(conteudo_ia)
    body = {'name': titulo_doc, 'mimeType': 'application/vnd.google-apps.document', 'parents': [folder_id]}
    doc = drive_serv.files().create(body=body, fields='id').execute()
    doc_id = doc.get('id')

    h = "\nMINISTÉRIO DA DEFESA\nCOMANDO DA AERONÁUTICA\nDIRETORIA DE ADMINISTRAÇÃO DA AERONÁUTICA\nSUBDIRETORIA DE APOIO ADMINISTRATIVO\n\n"
    t = "PARECER DE CONFORMIDADE TÉCNICA\n\n"
    brasao_url = "https://drive.google.com/thumbnail?authuser=0&sz=w320&id=16F9uAp2v5oGyPSUgNrA3wRnO3Pj2SXPQ"

    reqs = [
        {'insertText': {'location': {'index': 1}, 'text': h}},
        {'insertInlineImage': {'location': {'index': 1}, 'uri': brasao_url,
                               'objectSize': {'height': {'magnitude': 85, 'unit': 'PT'},
                                              'width': {'magnitude': 85, 'unit': 'PT'}}}},
        {'insertText': {'location': {'index': len(h) + 2}, 'text': t}},
        {'insertText': {'location': {'index': len(h) + len(t) + 2}, 'text': f"\n{conteudo_limpo}"}}
    ]
    docs_serv.documents().batchUpdate(documentId=doc_id, body={'requests': reqs}).execute()

    doc_meta = docs_serv.documents().get(documentId=doc_id).execute()
    fim = doc_meta.get('body').get('content')[-1].get('endIndex') - 1

    fmt = [
        {'updateParagraphStyle': {'range': {'startIndex': 1, 'endIndex': len(h) + 1},
                                  'paragraphStyle': {'alignment': 'CENTER', 'lineSpacing': 100},
                                  'fields': 'alignment,lineSpacing'}},
        {'updateTextStyle': {'range': {'startIndex': len(h) + 2, 'endIndex': len(h) + len(t) + 2},
                             'textStyle': {'bold': True}, 'fields': 'bold'}},
        {'updateParagraphStyle': {'range': {'startIndex': len(h) + 2, 'endIndex': len(h) + len(t) + 2},
                                  'paragraphStyle': {'alignment': 'CENTER'}, 'fields': 'alignment'}},
        {'updateTextStyle': {'range': {'startIndex': 1, 'endIndex': fim},
                             'textStyle': {'weightedFontFamily': {'fontFamily': 'Arial'},
                                           'fontSize': {'magnitude': 11, 'unit': 'PT'}},
                             'fields': 'weightedFontFamily,fontSize'}},
        {'updateParagraphStyle': {'range': {'startIndex': len(h) + len(t) + 2, 'endIndex': fim},
                                  'paragraphStyle': {'alignment': 'JUSTIFIED', 'lineSpacing': 150},
                                  'fields': 'alignment,lineSpacing'}}
    ]
    docs_serv.documents().batchUpdate(documentId=doc_id, body={'requests': fmt}).execute()


def auditar_pastas_especificas(drive_serv, docs_serv, manual_ref, lista_ids):
    pastas_vistas = set()
    for fid in lista_ids:
        if fid in pastas_vistas: continue
        pastas_vistas.add(fid)

        pasta = drive_serv.files().get(fileId=fid, fields='name').execute()
        print(f"\n--- 🧠 ANALISANDO: {pasta['name']} ---")
        arquivos = drive_serv.files().list(q=f"'{fid}' in parents and trashed = false",
                                           fields='files(id, name)').execute().get('files', [])

        lote_ouro = []
        checklist = {"TR": False, "ETP": False, "EDITAL": False, "IMR": False}
        ids_processados = set()

        print(f"{'FICHEIRO':<50} | STATUS")
        for arq in arquivos:
            if arq['id'] in ids_processados: continue
            if arq['name'].lower().endswith(('.pdf', '.docx')):
                data = drive_serv.files().get_media(fileId=arq['id']).execute()
                ouro, tipo = classificar_documento(arq['name'], data)
                if ouro:
                    lote_ouro.append((arq['name'], data))
                    checklist[tipo] = True
                    print(f"{arq['name'][:48]:<50} | ✅ VALIDO ({tipo})")
                else:
                    print(f"{arq['name'][:48]:<50} | ❌ DESCARTADO")
            ids_processados.add(arq['id'])

        ausentes = [d for d, achou in checklist.items() if not achou]
        if lote_ouro:
            print(f"🧠 Gerando Parecer...");
            res = processar_lote_completo(manual_ref, pasta['name'], lote_ouro, ausentes)
            if res:
                criar_parecer_google_docs(drive_serv, docs_serv, fid, f"Parecer_{pasta['name']}", res)
                print("✨ Sucesso.")
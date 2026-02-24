import os, io, re, time, warnings, unicodedata
from dotenv import load_dotenv

import base64
from email.message import EmailMessage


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
SCOPES = ['https://www.googleapis.com/auth/drive', 'https://www.googleapis.com/auth/documents', 'https://www.googleapis.com/auth/gmail.send']
NOME_MODELO = "gemini-2.5-flash"

# --- CONFIGURAÇÃO DO MANUAL LOCAL ---
NOME_MANUAL_LOCAL = "Manual_de_Padronizacao_DIRAD.pdf"

# --- SYSTEM PROMPT (ENGINE DE ANÁLISE V4.0) ---
SYSTEM_PROMPT = """
Aja como um Especialista em Administração Pública e Governança do Comando da Aeronáutica (COMAER). Sua tarefa é redigir um Relatório de Análise de Conformidade Administrativa (Nota Técnica) de um processo licitatório, utilizando como fonte primária de fundamentação o capítulo correspondente do Manual PADRONIZAR (Capítulo 6) e, subsidiariamente, os ditames da Lei nº 14.133/2021.
Restrição Terminológica e de Competência (Mandatória): No texto do relatório, é estritamente proibido utilizar os termos "auditor", "auditoria", "fiscalização" ou "parecer jurídico". Utilize termos como "análise administrativa", "verificação de conformidade", "alinhamento à padronização" ou "nota técnica". Deixe claro que a análise é de cunho administrativo-operacional, não substituindo a análise jurídica da AGU/CJU.
Isolamento de Objeto: Identifique o objeto da licitação e utilize apenas o capítulo do Manual que o contempla. Não misture regras de objetos distintos (ex: se o objeto for limpeza, ignore regras de manutenção predial).
Validação de Modelos (AGU/SISADM) e Anexos: Verifique se os documentos da licitação (ETP, TR, Edital e Mapas) seguem a estrutura de colunas, campos e critérios dos modelos padronizados definidos no manual 
Gatilho de Recomendação Documental: Se o manual citar um link ou modelo específico (como modelos da AGU) e a OM tiver utilizado um formato próprio ou desatualizado, você deve apontar essa divergência na análise e registrar a necessidade de substituição imediata nas recomendações, visando a segurança jurídica.
Análise do IMR e Acordo de Nível de Serviço: Compare obrigatoriamente o Instrumento de Medição de Resultado (IMR) da licitação com as métricas, indicadores padronizados e penalidades/glosas previstos no capítulo pertinente.
Dados para Processamento (Inputs):

Referência Técnica: [Texto do capítulo pertinente do Manual PADRONIZAR]
Dados da Licitação: [OM, Nº UASG, Objeto, Data de Publicação, Data da Fase de Lances]
Documentos Extraídos: [Texto extraído do ETP, TR e Edital]

ESTRUTURA DO RELATÓRIO (OUTPUT):
INICIE A RESPOSTA DIRETAMENTE NO ITEM 1. NÃO ESCREVA TÍTULOS, CABEÇALHOS OU SAUDAÇÕES INICIAIS.

1. IDENTIFICAÇÃO DO PROCESSO

Organização Militar (OM): [Nome da OM]
UASG: [Número]
Objeto: [Descrição do objeto]
Cronograma: Publicado em [Data] | Fase de lances em [Data]
Referência Normativa: [Citar o Capítulo/Subitem do Manual PADRONIZAR utilizado e correlação com a Lei 14.133/21]

2. ALERTA DE INCONSISTÊNCIA CRÍTICA (Se houver)
[Espaço reservado para destacar IMEDIATAMENTE se o objeto não condiz com o capítulo do manual utilizado].

3. ANÁLISE DE CONFORMIDADE DOCUMENTAL 

Aderência aos Modelos: Analise se os documentos seguem os modelos padronizados (AGU/SISADM). Verifique se as estruturas de planilhas e matrizes de risco condizem com os critérios do manual.

4. ANÁLISE DE CONFORMIDADE ADMINISTRATIVA
Redija uma análise sucinta de até 4 linhas por tópico, para cada tópico abaixo, desde que existam orientações específicas no capítulo do manual. Caso o tópico não conste, ignore-o.

Estratégia de Contratação: (Regime de execução, parcelamento/agrupamento e justificativa).
Critérios de Julgamento: (Modalidade, modo de disputa e critério de seleção).
Qualificação Técnica e Econômica: (Aderência às parcelas de maior relevância).
Instrumento de Medição de Resultado (IMR): (Comparar indicadores, níveis mínimos de serviço e glosas).
Descrição do Objeto e Especificações Técnicas: (Clareza e vedação a marcas sem justificativa).
Sustentabilidade: (Critérios e práticas de sustentabilidade exigidos para o objeto).
Gestão e Fiscalização: (Previsão de segregação de funções entre fiscais técnico, administrativo e gestor).

5. RECOMENDAÇÕES PARA ADEQUAÇÃO (PLANO DE AÇÃO)
Liste as ações corretivas necessárias para que a OM alinhe o processo ao Programa PADRONIZAR e à legislação vigente. Caso não haja divergências, registre a plena conformidade administrativa encontrada, atestando a aptidão para prosseguimento.
"""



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
    return build('drive', 'v3', credentials=creds), build('docs', 'v1', credentials=creds), build('gmail', 'v1', credentials=creds)


def enviar_notificacao_email(gmail_serv, destinatario, assunto, corpo):
    try:
        # 1. Montagem do Objeto de E-mail
        msg = EmailMessage()
        msg.set_content(corpo)  # Define o texto do e-mail
        msg['To'] = destinatario  # E-mail de destino (ex: seu e-mail do FAB)
        msg['From'] = 'me'  # Indica que o remetente é o dono do token.json
        msg['Subject'] = assunto  # Assunto que aparecerá na caixa de entrada

        # 2. O "Pulo do Gato": Codificação Base64
        # A API do Gmail não aceita o objeto 'msg' diretamente.
        # Precisamos transformar o e-mail em bytes (.as_bytes())
        # e depois em uma string Base64 segura para URL.
        raw_msg = base64.urlsafe_b64encode(msg.as_bytes()).decode()

        # 3. Disparo via API
        # O método .send() envia o pacote codificado para os servidores do Google
        gmail_serv.users().messages().send(userId='me', body={'raw': raw_msg}).execute()

        print(f"📧 E-mail de status enviado para {destinatario}")

    except Exception as e:
        print(f"⚠️ Falha ao enviar e-mail: {e}")

def obter_manual_local_gemini():
    try:
        caminho = os.path.join(os.path.dirname(__file__), NOME_MANUAL_LOCAL)
        if not os.path.exists(caminho):
            print(f"❌ Arquivo {NOME_MANUAL_LOCAL} não encontrado.")
            return None
        print(f"📖 Carregando Manual: {NOME_MANUAL_LOCAL}...")
        g_file = genai.upload_file(path=caminho)
        while g_file.state.name == "PROCESSING":
            time.sleep(1.5)
            g_file = genai.get_file(g_file.name)
        return g_file
    except Exception as e:
        print(f"⚠️ Erro no upload do manual: {e}")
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

    # Filtro de descarte de minutas/modelos e lixo administrativo
    lixo_fatal = ['memor', 'calcul', 'planilh', 'orcament', 'encargo', 'tribut', 'art', 'cronogram', 'mapa', 'demanda',
                  'declarac', 'regime', 'comparat', 'modelo', 'minuta', 'proposta', 'ata ']
    if any(x in n_norm for x in lixo_fatal):
        return False, None

    if re.search(r'termo de refer.ncia', n_raw) or re.search(r'\btr\b', n_norm) or '- tr' in n_norm: return True, "TR"
    if re.search(r'estudo t.cnico', n_raw) or 'etp' in n_norm: return True, "ETP"
    if 'imr' in n_norm or 'medicao de resultado' in n_norm: return True, "IMR"
    if 'edital' in n_norm or 'pe ' in n_norm or 'pr ' in n_norm: return True, "EDITAL"
    return False, None


def processar_lote_completo(manual_ref, nome_pasta, lista_arquivos, ausentes):
    model = genai.GenerativeModel(model_name=NOME_MODELO, system_instruction=SYSTEM_PROMPT)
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

        # Prompt de execução enviando o contexto da pasta para a IA
        prompt_exec = f"Analise o processo: {nome_pasta}. Documentos ausentes identificados: {', '.join(ausentes)}."
        response = model.generate_content([prompt_exec] + arquivos_gemini)

        for gf in temp_remote_files:
            try:
                genai.delete_file(gf.name)
            except:
                pass
        return response.text
    except Exception as e:
        if "400" in str(e):
            return processar_lote_completo(manual_ref, nome_pasta, lista_arquivos[:-1],
                                           ausentes + ["Dados reduzidos por limite de volume"])
        return None


def criar_parecer_google_docs(drive_serv, docs_serv, folder_id, titulo_doc, conteudo_ia):
    conteudo_limpo = limpar_markdown(conteudo_ia)
    body = {'name': titulo_doc, 'mimeType': 'application/vnd.google-apps.document', 'parents': [folder_id]}
    doc = drive_serv.files().create(body=body, fields='id').execute()
    doc_id = doc.get('id')

    # --- ESTRUTURA FIXA DE CABEÇALHO ---
    H1 = "MINISTÉRIO DA DEFESA"
    H2 = "COMANDO DA AERONÁUTICA"
    H3 = "DIRETORIA DE ADMINISTRAÇÃO DA AERONÁUTICA"
    H4 = "SUBDIRETORIA DE APOIO ADMINISTRATIVO"
    TITULO_FIXO = "RELATÓRIO DE CONFORMIDADE"

    # Quebras de linha: \n no início para o Brasão, \n entre órgãos, \n\n\n para os 2 Enters de espaço
    cabecalho_texto = f"\n{H1}\n{H2}\n{H3}\n{H4}\n\n\n"
    titulo_texto = f"{TITULO_FIXO}\n\n"
    corpo_texto = f"{conteudo_limpo}"

    brasao_url = "https://drive.google.com/thumbnail?authuser=0&sz=w320&id=16F9uAp2v5oGyPSUgNrA3wRnO3Pj2SXPQ"

    # Inserção do Texto Total
    texto_final = cabecalho_texto + titulo_texto + corpo_texto
    reqs_content = [
        {'insertText': {'location': {'index': 1}, 'text': texto_final}},
        {'insertInlineImage': {'location': {'index': 1}, 'uri': brasao_url,
                               'objectSize': {'height': {'magnitude': 65, 'unit': 'PT'},
                                              'width': {'magnitude': 65, 'unit': 'PT'}}}}
    ]
    docs_serv.documents().batchUpdate(documentId=doc_id, body={'requests': reqs_content}).execute()

    # --- ESTILIZAÇÃO E FORMATAÇÃO ---
    doc_meta = docs_serv.documents().get(documentId=doc_id).execute()
    fim_doc = doc_meta.get('body').get('content')[-1].get('endIndex') - 1

    # Cálculos de Range para Estilo
    len_cabecalho = len(cabecalho_texto) + 1  # +1 pela imagem
    idx_titulo_start = len_cabecalho + 1
    idx_titulo_end = idx_titulo_start + len(TITULO_FIXO)

    reqs_style = [
        # Margens
        {'updateDocumentStyle': {'documentStyle': {'marginTop': {'magnitude': 70, 'unit': 'PT'},
                                                   'marginBottom': {'magnitude': 70, 'unit': 'PT'},
                                                   'marginLeft': {'magnitude': 85, 'unit': 'PT'},
                                                   'marginRight': {'magnitude': 85, 'unit': 'PT'}},
                                 'fields': 'marginTop,marginBottom,marginLeft,marginRight'}},
        # Cabeçalho: Centralizado
        {'updateParagraphStyle': {'range': {'startIndex': 1, 'endIndex': len_cabecalho},
                                  'paragraphStyle': {'alignment': 'CENTER', 'lineSpacing': 100},
                                  'fields': 'alignment,lineSpacing'}},
        # Título: Negrito + Centralizado
        {'updateTextStyle': {'range': {'startIndex': idx_titulo_start, 'endIndex': idx_titulo_end},
                             'textStyle': {'bold': True}, 'fields': 'bold'}},
        {'updateParagraphStyle': {'range': {'startIndex': idx_titulo_start, 'endIndex': idx_titulo_end},
                                  'paragraphStyle': {'alignment': 'CENTER'}, 'fields': 'alignment'}},
        # Texto Geral: Arial 11 + Justificado (Do pós-título até o fim)
        {'updateTextStyle': {'range': {'startIndex': 1, 'endIndex': fim_doc},
                             'textStyle': {'weightedFontFamily': {'fontFamily': 'Arial'},
                                           'fontSize': {'magnitude': 11, 'unit': 'PT'}},
                             'fields': 'weightedFontFamily,fontSize'}},
        {'updateParagraphStyle': {'range': {'startIndex': idx_titulo_end + 1, 'endIndex': fim_doc},
                                  'paragraphStyle': {'alignment': 'JUSTIFIED', 'lineSpacing': 150},
                                  'fields': 'alignment,lineSpacing'}}
    ]
    docs_serv.documents().batchUpdate(documentId=doc_id, body={'requests': reqs_style}).execute()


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
        checklist = {"TR": False, "ETP": False, "EDITAL": False}
        for arq in arquivos:
            data = drive_serv.files().get_media(fileId=arq['id']).execute()
            valido, tipo = classificar_documento(arq['name'], data)
            if valido:
                lote_ouro.append((arq['name'], data))
                if tipo in checklist: checklist[tipo] = True
                print(f"{arq['name'][:48]:<50} | ✅ VALIDO ({tipo})")
            else:
                print(f"{arq['name'][:48]:<50} | ❌ DESCARTADO")

        ausentes = [k for k, v in checklist.items() if not v]
        if lote_ouro:
            print(f"🧠 Gerando Nota Técnica...");
            res = processar_lote_completo(manual_ref, pasta['name'], lote_ouro, ausentes)
            if res:
                criar_parecer_google_docs(drive_serv, docs_serv, fid, f"Nota_Tecnica_{pasta['name']}", res)
                print("✨ Sucesso.")
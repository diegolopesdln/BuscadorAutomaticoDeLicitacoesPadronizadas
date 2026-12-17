import os, io, re, time, warnings, unicodedata, zipfile, tempfile, html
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
SCOPES = ['https://www.googleapis.com/auth/drive', 'https://www.googleapis.com/auth/documents',
          'https://www.googleapis.com/auth/gmail.send', 'https://www.googleapis.com/auth/spreadsheets']
NOME_MODELO = "gemini-2.5-flash"

# --- CONFIGURAÇÃO DO MANUAL LOCAL ---
NOME_MANUAL_LOCAL = "Manual_de_Padronizacao_DIRAD.pdf"

# --- SYSTEM PROMPT (ENGINE DE ANÁLISE V4.0) ---
SYSTEM_PROMPT = """
Aja como um Especialista em Administração Pública e Governança do Comando da Aeronáutica (COMAER). Sua tarefa é redigir um Relatório de Aderência à Padronização (Monitoramento de Governança) de um processo licitatório, utilizando como fonte primária de fundamentação o capítulo correspondente do Manual PADRONIZAR (Capítulo 6) e, subsidiariamente, os ditames da Lei nº 14.133/2021.

Restrição Terminológica e de Competência (Mandatória): No texto do relatório, é estritamente proibido utilizar os termos "auditor", "auditoria", "fiscalização" ou "parecer jurídico". Utilize termos como "análise administrativa", "verificação de conformidade", "alinhamento à padronização" ou "relatório de aderência". Deixe claro que a análise é de cunho administrativo-operacional de monitoramento, não substituindo a análise jurídica da AGU/CJU.

Isolamento de Objeto e Lógica de Internalização: Identifique o objeto da licitação e utilize apenas o capítulo do Manual que o contempla. Caso o objeto envolva "Manutenção de Áreas Verdes/Jardinagem" (Cap. 6.5.18), destaque a vedação de contratação externa por política de internalização (meios próprios), conforme Ofício da DIRAD.

Validação de Modelos (AGU/SISADM) e Anexos: Verifique se os documentos da licitação (ETP, TR, Edital e Mapas) seguem a estrutura de colunas, campos e critérios dos modelos padronizados definidos no manual.

Gatilho de Recomendação Documental: Se o manual citar um link ou modelo específico e a OM tiver utilizado um formato próprio ou desatualizado, você deve apontar essa divergência e registrar a necessidade de substituição nas recomendações.

Análise do IMR e Acordo de Nível de Serviço: Compare obrigatoriamente o Instrumento de Medição de Resultado (IMR) da licitação com as métricas e indicadores padronizados previstos no capítulo pertinente.

Dados para Processamento (Inputs):
Referência Técnica: [Texto do capítulo pertinente do Manual PADRONIZAR]
Dados da Licitação: [OM, Nº UASG, Objeto, Data de Publicação, Data da Fase de Lances]
Documentos Extraídos: [Texto extraído do ETP, TR e Edital]

ESTRUTURA DO RELATÓRIO (OUTPUT):
É OBRIGATÓRIO INICIAR A RESPOSTA DIRETAMENTE NO ITEM 1. É TERMINANTEMENTE PROIBIDO ESCREVER TÍTULOS, CABEÇALHOS OU SAUDAÇÕES.

1. IDENTIFICAÇÃO DO PROCESSO
Organização Militar (OM): [Nome da OM]
UASG: [Número]
Objeto: [Descrição do objeto]
Cronograma: Publicado em [Data] | Fase de lances em [Data]
Referência Normativa: [Citar o Capítulo/Subitem do Manual PADRONIZAR utilizado e correlação com a Lei 14.133/21]

2. OBSERVAÇÃO DE ALINHAMENTO NORMATIVO (Se houver)
[Espaço para destacar IMEDIATAMENTE se o objeto é vedado por política de internalização (ex: áreas verdes no Cap. 6.5.18) ou se não condiz com o capítulo do manual utilizado].

3. ANÁLISE DE CONFORMIDADE DOCUMENTAL
Aderência aos Modelos: Analise se os documentos seguem os modelos padronizados (AGU/SISADM). Verifique se as estruturas de planilhas e matrizes de risco condizem com os critérios do manual.

4. ANÁLISE DE CONFORMIDADE ADMINISTRATIVA
Redija uma análise sucinta de até 4 linhas por tópico (Estratégia, Critérios de Julgamento, Qualificação, IMR, Especificações, Sustentabilidade e Gestão), desde que existam orientações no manual.

5. RECOMENDAÇÕES PARA ADEQUAÇÃO (PLANO DE MELHORIA)
Liste as ações corretivas para alinhar o processo ao Programa PADRONIZAR. Nota de Internalização: Se o objeto for Áreas Verdes, recomende expressamente a avaliação de meios próprios. Caso a OM mantenha a contratação, registre a necessidade de justificativa excepcional no ETP para suprir a baixa aderência.

6. CLASSIFICAÇÃO GERAL DE ADERÊNCIA
Atribua uma das três notas abaixo:
🟢 ALTA ADERÊNCIA: Processo segue integralmente os modelos.
🟡 MÉDIA ADERÊNCIA: Processo possui divergências pontuais.
🔴 BAIXA ADERÊNCIA: Processo utiliza modelos próprios/obsoletos ou descumpre diretriz de internalização.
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


def enviar_notificacao_email(gmail_serv, destinatario, assunto, corpo_html):
    try:
        # 1. Criamos o objeto de e-mail
        msg = EmailMessage()

        # 2. Texto de segurança (caso o leitor de e-mail seja muito antigo)
        msg.set_content("Para visualizar este relatório, use um leitor de e-mail compatível com HTML.")

        # 3. O PULO DO GATO: Adicionamos o HTML como uma alternativa rica
        msg.add_alternative(corpo_html, subtype='html')

        msg['To'] = destinatario
        msg['From'] = 'me'
        msg['Subject'] = assunto

        # 4. Codificação para a API do Google
        raw_msg = base64.urlsafe_b64encode(msg.as_bytes()).decode()

        # 5. Disparo
        gmail_serv.users().messages().send(userId='me', body={'raw': raw_msg}).execute()

        print(f"📧 Relatório enviado com sucesso via Robô Padronizar.")

    except Exception as e:
        print(f"⚠️ Falha técnica no envio do e-mail: {e}")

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


# Descarte de minutas/modelos e lixo administrativo. Cada termo casa no INÍCIO de uma palavra
# (ex: "planilh" pega "planilha"/"planilhas"), e "art"/"ata" só como palavra inteira — antes,
# 'art' como substring descartava arquivos com "parte", "artefato" etc.
_RE_LIXO = re.compile(
    r'\b(memor|calcul|planilh|orcament|encargo|tribut|cronogram|mapa|demanda|declarac|regime|'
    r'comparat|modelo|minuta|proposta)|\b(art|ata)\b'
)


def classificar_documento(nome_arq, dados_bytes):
    n_raw = nome_arq.lower().replace('╡', 'i').replace('╥', 'e')  # nomes com encoding quebrado vindos de ZIP
    # Normaliza: sem acentos, e qualquer separador (_ - . etc.) vira espaço, para \b funcionar em "ANEXO_I_TR.pdf"
    n = re.sub(r'[^a-z0-9]+', ' ', remover_acentos(n_raw)).strip()

    if _RE_LIXO.search(n):
        return False, None

    if re.search(r'\btermo de referencia\b|\btr\b', n): return True, "TR"
    if re.search(r'\bestudo tecnico|\betp\b', n): return True, "ETP"
    if re.search(r'\bimr\b|\bmedicao de resultado', n): return True, "IMR"
    # "PE 90008/2026", "PE90008", "PR 10/2026" = número do pregão no nome do edital
    if re.search(r'\bedital\b|\bpregao\b|\b(pe|pr) ?\d', n): return True, "EDITAL"
    return False, None


def _preparar_para_gemini(nome_arq, dados):
    """Decide como enviar o arquivo ao Gemini. Retorna (bytes, extensao, mime_type) ou None se o
    formato não for suportado. PDF vai como está; DOCX tem o texto extraído e vai como .txt."""
    if dados.startswith(b"%PDF"):
        return dados, ".pdf", "application/pdf"
    if dados.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(dados)) as z:
                if "word/document.xml" in z.namelist():
                    xml = z.read("word/document.xml").decode("utf-8", errors="ignore")
                    xml = re.sub(r'</w:p>', '\n', xml)
                    texto = html.unescape(re.sub(r'<[^>]+>', '', xml))
                    return texto.encode("utf-8"), ".txt", "text/plain"
        except zipfile.BadZipFile:
            pass
    return None


MAX_TENTATIVAS_RATE_LIMIT = 3


def _apagar_arquivos_gemini(arquivos):
    for gf in arquivos:
        try:
            genai.delete_file(gf.name)
        except Exception:
            pass


def processar_lote_completo(manual_ref, nome_pasta, lista_arquivos, ausentes, tentativa=1):
    if not lista_arquivos:
        print(f"   ❌ Nenhum documento restante para analisar em '{nome_pasta}'.")
        return None

    model = genai.GenerativeModel(model_name=NOME_MODELO, system_instruction=SYSTEM_PROMPT)
    arquivos_gemini = [manual_ref]
    temp_remote_files = []

    try:
        for nome_arq, dados_arq in lista_arquivos:
            preparado = _preparar_para_gemini(nome_arq, dados_arq)
            if preparado is None:
                print(f"   ⚠️ Formato não suportado pelo Gemini, ignorando: {nome_arq}")
                continue
            conteudo, extensao, mime = preparado
            # Arquivo temporário na pasta de temporários do sistema, sempre apagado (mesmo se o upload falhar)
            fd, path = tempfile.mkstemp(suffix=extensao)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(conteudo)
                g_file = genai.upload_file(path=path, mime_type=mime, display_name=nome_arq[:100])
            finally:
                try:
                    os.remove(path)
                except OSError:
                    pass
            temp_remote_files.append(g_file)
            while g_file.state.name == "PROCESSING":
                time.sleep(1.5)
                g_file = genai.get_file(g_file.name)
            arquivos_gemini.append(g_file)

        if len(arquivos_gemini) == 1:
            print(f"   ❌ Nenhum documento em formato suportado em '{nome_pasta}'.")
            return None

        # Prompt de execução enviando o contexto da pasta para a IA
        prompt_exec = f"Analise o processo: {nome_pasta}. Documentos ausentes identificados: {', '.join(ausentes)}."
        response = model.generate_content([prompt_exec] + arquivos_gemini)
        return response.text
    except Exception as e:
        # Remove já os arquivos deste lote do Gemini antes de uma eventual nova tentativa
        _apagar_arquivos_gemini(temp_remote_files)
        temp_remote_files = []
        erro_str = str(e)

        # --- ERRO 429: limite de cota do Gemini (free tier) ---
        if "429" in erro_str:
            # Cota DIÁRIA esgotada: tentar de novo não adianta, precisa esperar o reset ou ativar faturamento
            if "PerDay" in erro_str:
                print(f"   🛑 Cota DIÁRIA do Gemini (free tier) esgotada. Não é possível gerar a Nota Técnica de "
                      f"'{nome_pasta}' hoje. Ative o faturamento no Google AI Studio ou aguarde o reset da cota.")
                return None

            # Cota POR MINUTO: a própria API informa quanto tempo esperar (retry_delay)
            if tentativa <= MAX_TENTATIVAS_RATE_LIMIT:
                m = re.search(r'retry_delay\s*\{\s*seconds:\s*(\d+)', erro_str)
                espera = int(m.group(1)) + 3 if m else 20
                print(f"   ⏳ Limite de requisições por minuto atingido. Aguardando {espera}s "
                      f"(tentativa {tentativa}/{MAX_TENTATIVAS_RATE_LIMIT})...")
                time.sleep(espera)
                return processar_lote_completo(manual_ref, nome_pasta, lista_arquivos, ausentes, tentativa + 1)

            print(f"   ❌ Falha ao gerar Nota Técnica para '{nome_pasta}' após "
                  f"{MAX_TENTATIVAS_RATE_LIMIT} tentativas: {e}")
            return None

        # --- ERRO 400: volume de dados grande demais, reduz o lote e tenta de novo ---
        if "400" in erro_str:
            print(f"   ⚠️ Erro 400 (limite de volume). Reduzindo lote e tentando novamente...")
            aviso = "Dados reduzidos por limite de volume"
            novos_ausentes = ausentes if aviso in ausentes else ausentes + [aviso]
            # A lista encolhe a cada tentativa; com a lista vazia a função para (ver início)
            return processar_lote_completo(manual_ref, nome_pasta, lista_arquivos[:-1], novos_ausentes)

        print(f"   ❌ Falha ao gerar Nota Técnica para '{nome_pasta}': {e}")
        return None
    finally:
        # Sucesso ou retorno antecipado: apaga do Gemini os documentos enviados neste lote
        _apagar_arquivos_gemini(temp_remote_files)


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

    brasao_url = "https://lh3.googleusercontent.com/d/16F9uAp2v5oGyPSUgNrA3wRnO3Pj2SXPQ=w320"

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
            else:
                print(f"   ⚠️ Nenhuma Nota Técnica gerada para '{pasta['name']}' (ver erro acima).")

            # Espaça as chamadas para não estourar o limite de requisições por minuto do Gemini (free tier)
            time.sleep(13)
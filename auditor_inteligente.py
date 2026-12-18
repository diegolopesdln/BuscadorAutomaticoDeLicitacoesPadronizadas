import os, io, re, json, time, warnings, unicodedata, tempfile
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

import analise_padronizacao as ap



# --- CONFIGURAÇÕES DE AMBIENTE ---
load_dotenv()
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
SCOPES = ['https://www.googleapis.com/auth/drive', 'https://www.googleapis.com/auth/documents',
          'https://www.googleapis.com/auth/gmail.send', 'https://www.googleapis.com/auth/spreadsheets']
NOME_MODELO = "gemini-2.5-flash"

# --- CONFIGURAÇÃO DO MANUAL LOCAL ---
NOME_MANUAL_LOCAL = "Manual_de_Padronizacao_DIRAD.pdf"

# --- SYSTEM PROMPT (ENGINE DE ANÁLISE V5.0 - com evidências conferíveis) ---
# A IA devolve JSON; o texto final da Nota é montado em analise_padronizacao.montar_texto_nota,
# depois que o código confere se cada trecho citado existe de fato no Manual e nos documentos.
SYSTEM_PROMPT = """
Aja como um Especialista em Administração Pública e Governança do Comando da Aeronáutica (COMAER). Sua tarefa é verificar a aderência de um processo licitatório ao capítulo do Manual PADRONIZAR fornecido e, subsidiariamente, à Lei nº 14.133/2021.

Restrição Terminológica (Mandatória): é proibido usar os termos "auditor", "auditoria", "fiscalização" ou "parecer jurídico". Use "análise administrativa", "verificação de conformidade", "alinhamento à padronização". A análise é administrativo-operacional e não substitui a análise jurídica da AGU/CJU.

FONTES PERMITIDAS (REGRA CENTRAL CONTRA INFORMAÇÕES INVENTADAS):
- Use EXCLUSIVAMENTE o texto do capítulo do Manual entre <MANUAL> e </MANUAL> e os documentos do processo entre <DOCUMENTOS> e </DOCUMENTOS>. Não use conhecimento próprio sobre o Manual, sobre modelos da AGU ou sobre o processo.
- Cada página vem marcada como [MANUAL - pág. N] ou [TR - pág. N], [ETP - pág. N] etc. Use esses números de página.
- Todo item com status CONFORME ou NAO_CONFORME DEVE trazer:
  * "trecho_manual": cópia LITERAL (de 8 a 40 palavras) do texto do Manual que fundamenta o item;
  * "trecho_documento": cópia LITERAL (de 8 a 40 palavras) do documento do processo que comprova a situação.
  Não parafraseie, não resuma e não corrija os trechos: copie exatamente como estão. Os trechos serão conferidos automaticamente e itens com trechos inexistentes serão descartados.
- Exceção: quando a não conformidade for a AUSÊNCIA de algo exigido pelo Manual em um documento recebido, deixe "trecho_documento" vazio e explique na "analise" o que foi procurado e não encontrado.
- Se não houver evidência suficiente, use status NAO_VERIFICAVEL. É PREFERÍVEL registrar NAO_VERIFICAVEL a supor ou deduzir.
- Documentos listados como AUSENTES não foram recebidos: itens que dependem deles são NAO_VERIFICAVEL.
- CONFORME só quando o trecho do documento demonstra o atendimento ao que o trecho do Manual exige. Se o documento adotar solução diferente da prevista no Manual (ex.: critério, modelo, prazo ou parâmetro diferente), o status é NAO_CONFORME.
- COBERTURA OBRIGATÓRIA: inclua NO MÍNIMO UM item para CADA um dos 8 tópicos abaixo. Quando o capítulo não trouxer orientação sobre o tópico, ou não houver evidência, registre o tópico com status NAO_VERIFICAVEL e explique em "analise". Use mais de um item no mesmo tópico quando houver achados distintos.

Tópicos obrigatórios (campo "topico", escreva exatamente assim): "Aderência aos Modelos", "Estratégia", "Critérios de Julgamento", "Qualificação", "IMR", "Especificações", "Sustentabilidade", "Gestão".
- "Aderência aos Modelos": se os documentos (ETP, TR, Edital, mapas, matriz de riscos) seguem a estrutura dos modelos padronizados do capítulo. Se o Manual indicar modelo específico e a OM usar formato próprio ou desatualizado, registre NAO_CONFORME e recomende a substituição.
- "IMR": compare o Instrumento de Medição de Resultado com os indicadores previstos no capítulo.
- Internalização: se o objeto envolver áreas verdes/jardinagem, registre em "alinhamento_normativo" a vedação por política de internalização (somente se o texto do Manual fornecido trouxer essa orientação) e recomende avaliar meios próprios.

FORMATO DE SAÍDA: responda SOMENTE com um objeto JSON válido, sem texto antes ou depois, neste formato:
{
  "identificacao": {"om": "", "uasg": "", "objeto": "", "data_publicacao": "", "data_lances": ""},
  "alinhamento_normativo": "texto curto ou vazio",
  "itens": [
    {
      "topico": "IMR",
      "status": "CONFORME | NAO_CONFORME | NAO_VERIFICAVEL",
      "item_manual": "número do item do Manual, ex: 6.5.13 (vazio se não houver)",
      "trecho_manual": "cópia literal",
      "pagina_manual": 0,
      "documento": "TR | ETP | EDITAL | IMR | rótulo exato informado",
      "trecho_documento": "cópia literal ou vazio",
      "pagina_documento": 0,
      "analise": "até 4 linhas"
    }
  ],
  "recomendacoes": ["ação corretiva vinculada a um item NAO_CONFORME"],
  "classificacao": "ALTA | MEDIA | BAIXA"
}
Campos de identificação não encontrados nos documentos devem ficar vazios (não invente datas, números ou nomes).
Classificação: ALTA = segue integralmente os modelos; MEDIA = divergências pontuais; BAIXA = modelos próprios/obsoletos ou descumpre diretriz de internalização.
"""

PROMPT_SEGUNDA_CHECAGEM = """
Você revisa, de forma independente, itens que outra análise classificou como CONFORME ao Manual PADRONIZAR.
Para cada item há o trecho do Manual e o trecho do documento citados, e o texto completo da página de onde cada
um foi tirado. Use as páginas como contexto e responda se o documento demonstra que o processo atende ao que o
trecho do Manual exige. Diferenças só de nomenclatura (ex.: o mesmo modelo ou órgão citado por nomes diferentes)
não são descumprimento: marque NAO_ATENDE apenas quando houver contradição real.
- "ATENDE": o documento faz o que o Manual exige.
- "NAO_ATENDE": o documento adota algo diferente ou contrário ao que o Manual exige.
- "INSUFICIENTE": o trecho do documento não basta para concluir (ex.: só menciona o assunto).

Responda SOMENTE com JSON: {{"itens": [{{"id": <número>, "veredito": "ATENDE | NAO_ATENDE | INSUFICIENTE", "motivo": "<uma frase>"}}]}}

Itens:
{itens}
"""

PROMPT_TRIAGEM = """
Você faz a triagem de um processo licitatório: decide qual capítulo do Manual PADRONIZAR se aplica ao objeto.
Capítulos disponíveis:
{capitulos}

Responda SOMENTE com JSON: {{"capitulo": "<código do capítulo ou nenhum>", "justificativa": "<uma frase>"}}
Se o capítulo trata do objeto, enquadre nele MESMO QUE o capítulo vede ou restrinja essa contratação (a vedação será apontada na análise).\nUse "nenhum" quando o objeto não for claramente o escopo de um dos capítulos (ex.: limpeza de coifas, impressão,
energia elétrica, aquisição de materiais). Não force o enquadramento.

Objeto informado no PNCP: {objeto}

Trecho inicial dos documentos do processo:
{trecho}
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

def carregar_manual():
    """Lê o Manual localmente e separa por capítulo (ver analise_padronizacao.CAPITULOS_MANUAL).
    Não envia nada ao Gemini: só o capítulo aplicável é enviado, na hora da análise."""
    try:
        caminho = os.path.join(os.path.dirname(os.path.abspath(__file__)), NOME_MANUAL_LOCAL)
        if not os.path.exists(caminho):
            print(f"❌ Arquivo {NOME_MANUAL_LOCAL} não encontrado.")
            return None
        print(f"📖 Carregando Manual: {NOME_MANUAL_LOCAL}...")
        return ap.carregar_manual(caminho)
    except Exception as e:
        print(f"⚠️ Erro ao ler o manual: {type(e).__name__}: {e}")
        return None


# Nome antigo, mantido para compatibilidade com chamadas existentes
obter_manual_local_gemini = carregar_manual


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

    # "Anexo XIII do TR - Estudo Técnico Preliminar" é ETP, não TR: a menção ao TR que o anexo
    # acompanha é removida, e o anexo é classificado pelo próprio nome (anexos sem tipo são descartados).
    n = re.sub(r'\b(do|ao|da|de) (tr|termo de referencia)\b', ' ', n)

    # IMR antes de TR: anexos como "Anexo III do TR - IMR" são IMR, não TR
    if re.search(r'\bimr\b|\bmedicao de resultado', n): return True, "IMR"
    if re.search(r'\btermo de referencia\b|\btr\b', n): return True, "TR"
    if re.search(r'\bestudo tecnico|\betp\b', n): return True, "ETP"
    # "PE 90008/2026", "PE90008", "PR 10/2026", "PR TCO 90009" = número do pregão no nome do edital
    if re.search(r'\bedital\b|\bpregao\b|\b(pe|pr)( [a-z]{2,6})? ?\d', n): return True, "EDITAL"
    return False, None


MAX_TENTATIVAS_RATE_LIMIT = 3
CONFIG_GERACAO = {"temperature": 0, "response_mime_type": "application/json"}


class ErroVolume(Exception):
    """Gemini recusou a requisição por volume de dados (HTTP 400)."""


def _apagar_arquivos_gemini(arquivos):
    for gf in arquivos:
        try:
            genai.delete_file(gf.name)
        except Exception:
            pass


def _chamar_gemini(conteudo, system_instruction, nome_pasta):
    """Chama o Gemini tratando cota (429). Devolve o texto, None em falha definitiva, ou levanta
    ErroVolume no HTTP 400 para o chamador reduzir o lote."""
    model = genai.GenerativeModel(model_name=NOME_MODELO, system_instruction=system_instruction,
                                  generation_config=CONFIG_GERACAO)
    for tentativa in range(1, MAX_TENTATIVAS_RATE_LIMIT + 2):
        try:
            return model.generate_content(conteudo).text
        except Exception as e:
            erro_str = str(e)
            if "429" in erro_str:
                # Cota DIÁRIA esgotada: tentar de novo não adianta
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
                    continue
                print(f"   ❌ Falha no Gemini para '{nome_pasta}' após {MAX_TENTATIVAS_RATE_LIMIT} tentativas: {e}")
                return None
            if "400" in erro_str:
                raise ErroVolume(erro_str)
            print(f"   ❌ Falha no Gemini para '{nome_pasta}': {e}")
            return None
    return None


def _triagem_capitulo(objeto, docs, nome_pasta):
    """Pergunta à IA qual capítulo do Manual se aplica (ou "nenhum").
    Devolve (codigo_capitulo | "nenhum" | None em falha, justificativa)."""
    preferidos = [d for d in docs if d["tipo"] in ("TR", "ETP")] or docs
    trecho = "\n".join(d["texto_marcado"][:3000] for d in preferidos[:2])
    prompt = PROMPT_TRIAGEM.format(capitulos=ap.descricao_capitulos(), objeto=objeto or nome_pasta,
                                   trecho=trecho or "(sem texto extraível)")
    try:
        resposta = _chamar_gemini(prompt, None, nome_pasta)
    except ErroVolume:
        resposta = None
    if resposta is None:
        return None, ""
    try:
        dados = ap.extrair_json(resposta)
    except (ValueError, json.JSONDecodeError) as e:
        print(f"   ⚠️ Triagem com resposta inválida: {e}")
        return None, ""
    cod = str(dados.get("capitulo", "")).strip().lower()
    if cod not in ap.CAPITULOS_MANUAL and cod != "nenhum":
        print(f"   ⚠️ Triagem devolveu capítulo desconhecido: {cod!r}")
        return None, ""
    return cod, dados.get("justificativa", "")


def _montar_conteudo(nome_pasta, capitulo_cod, capitulo, docs, ausentes, arquivos_remotos):
    """Monta a lista de partes enviada ao Gemini. Documentos digitalizados (sem texto) vão como
    arquivo; os demais vão como texto com páginas marcadas."""
    lista_docs = "\n".join(
        f"- {d['rotulo']} ({d['tipo']}): {d['nome']}" + (" [digitalizado, enviado como arquivo]" if d['sem_texto'] else "")
        for d in docs)
    partes = [
        f"Processo: {nome_pasta}\n"
        f"Capítulo aplicável: {capitulo_cod} - {capitulo['titulo']}\n"
        f"Documentos recebidos (use estes rótulos no campo 'documento'):\n{lista_docs}\n"
        f"Documentos AUSENTES: {', '.join(ausentes) if ausentes else 'nenhum'}\n\n"
        f"<MANUAL>\n{capitulo['texto']}\n</MANUAL>\n\n<DOCUMENTOS>"
    ]
    for d in docs:
        if d["sem_texto"]:
            fd, caminho = tempfile.mkstemp(suffix=".pdf")
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(d["dados"])
                g_file = genai.upload_file(path=caminho, mime_type="application/pdf", display_name=d["nome"][:100])
            finally:
                try:
                    os.remove(caminho)
                except OSError:
                    pass
            arquivos_remotos.append(g_file)
            while g_file.state.name == "PROCESSING":
                time.sleep(1.5)
                g_file = genai.get_file(g_file.name)
            partes.append(f"\n[{d['rotulo']}] documento digitalizado (arquivo anexo a seguir):")
            partes.append(g_file)
        else:
            partes.append("\n" + d["texto_marcado"])
    partes.append("\n</DOCUMENTOS>")
    return partes


PROMPT_CORRECAO = """
Na análise anterior deste processo, os itens abaixo foram DESCARTADOS porque os trechos citados não existem
literalmente no Manual ou nos documentos (veja o motivo de cada um). Procure novamente nos textos entre <MANUAL>
e <DOCUMENTOS> e, para cada item:
- se encontrar a evidência, devolva o item com "trecho_manual" e "trecho_documento" COPIADOS LITERALMENTE
  (8 a 40 palavras, sem resumir nem corrigir) e as páginas dos marcadores;
- se não encontrar, devolva o item com status NAO_VERIFICAVEL e explique em "analise".
Devolva EXATAMENTE um item para cada item descartado, com o mesmo "id" e o mesmo "topico". Não refaça a análise
nem acrescente outros itens.
Responda SOMENTE com JSON: {"itens": [ {"id": <id do item descartado>, ...demais campos no formato de item da análise...} ]}

Itens descartados:
"""


def _corrigir_descartados(resultado, stats, docs, capitulo_cod, capitulo, ausentes, nome_pasta):
    """Pede à IA, uma vez, que corrija os trechos dos achados descartados. Os itens corrigidos passam
    de novo pela conferência; os que passarem voltam para a Nota. Devolve quantos foram recuperados."""
    descartados = resultado.get("itens_descartados") or []
    if not descartados:
        return 0
    lista = "\n".join(json.dumps({"id": n, "topico": d.get("topico"), "status": d.get("status"), "analise": d.get("analise"),
                                  "trecho_manual": d.get("trecho_manual"), "documento": d.get("documento"),
                                  "trecho_documento": d.get("trecho_documento"),
                                  "motivo_descarte": d.get("motivo_descarte")}, ensure_ascii=False)
                       for n, d in enumerate(descartados, start=1))
    arquivos_remotos = []
    try:
        conteudo = _montar_conteudo(nome_pasta, capitulo_cod, capitulo, docs, ausentes, arquivos_remotos)
        resposta = _chamar_gemini(conteudo + [PROMPT_CORRECAO + lista], SYSTEM_PROMPT, nome_pasta)
        corrigidos = ap.extrair_json(resposta).get("itens", []) if resposta else []
    except (ErroVolume, ValueError, json.JSONDecodeError) as e:
        print(f"   ⚠️ Pedido de correção dos trechos falhou: {e}")
        return 0
    finally:
        _apagar_arquivos_gemini(arquivos_remotos)
    # Aceita só um item por descartado (pelo id); ignora itens extras que a IA tenha acrescentado
    por_id = {}
    for c in corrigidos:
        try:
            n = int(c.get("id"))
        except (TypeError, ValueError):
            continue
        if 1 <= n <= len(descartados) and n not in por_id:
            c["topico"] = descartados[n - 1].get("topico")
            por_id[n] = c
    if not por_id:
        return 0

    novo = {"itens": list(por_id.values())}
    ap.conferir_evidencias(novo, docs, capitulo)
    recuperados = [i for i in novo["itens"] if i["status"] != "NAO_VERIFICAVEL"]
    resultado["itens"] += novo["itens"]  # os que viraram "não verificável" também entram, com a explicação
    # Continuam descartados: os que a IA não devolveu e os que falharam de novo na conferência
    resultado["itens_descartados"] = [d for n, d in enumerate(descartados, start=1) if n not in por_id] \
        + novo["itens_descartados"]
    stats["recuperados"] = len(recuperados)
    stats["confirmados"] = len(resultado["itens"])
    stats["descartados"] = len(resultado["itens_descartados"])
    return len(recuperados)


def _segunda_checagem(resultado, nome_pasta, docs=None, capitulo=None):
    """Revisa, numa chamada independente, os itens marcados CONFORME: se o trecho do documento não
    demonstrar o que o trecho do Manual exige, o item passa a "REVISAR". Devolve quantos mudaram."""
    conformes = [i for i in resultado.get("itens", []) if i.get("status") == "CONFORME"
                 and (i.get("trecho_manual") or "").strip() and (i.get("trecho_documento") or "").strip()]
    if not conformes:
        return 0
    por_rotulo = {d["rotulo"]: d for d in (docs or [])}

    def bloco(n, i):
        texto = f'Item {n} ({i.get("topico")}):\nTrecho do Manual: "{i["trecho_manual"]}"\n' \
                f'Trecho do documento ({i.get("documento")}): "{i["trecho_documento"]}"'
        pag_man = ap.texto_pagina(capitulo, i.get("pagina_manual")) if capitulo else ""
        doc = por_rotulo.get(i.get("documento"))
        pag_doc = ap.texto_pagina(doc, i.get("pagina_documento")) if doc else ""
        if pag_man:
            texto += f'\nPágina completa do Manual (pág. {i.get("pagina_manual")}): {pag_man}'
        if pag_doc:
            texto += f'\nPágina completa do documento (pág. {i.get("pagina_documento")}): {pag_doc}'
        return texto

    lista = "\n\n".join(bloco(n, i) for n, i in enumerate(conformes, start=1))
    try:
        resposta = _chamar_gemini(PROMPT_SEGUNDA_CHECAGEM.format(itens=lista), None, nome_pasta)
        dados = ap.extrair_json(resposta) if resposta else None
    except (ErroVolume, ValueError, json.JSONDecodeError) as e:
        print(f"   ⚠️ Segunda checagem indisponível: {e}")
        dados = None
    if not dados:
        # Sem segunda checagem, a conformidade não foi confirmada: sinaliza em vez de omitir
        for i in conformes:
            i["observacao_conferencia"] = (i.get("observacao_conferencia") or "") + \
                " Segunda checagem não realizada."
        return 0
    mudaram = 0
    for v in dados.get("itens", []):
        try:
            item = conformes[int(v.get("id")) - 1]
        except (TypeError, ValueError, IndexError):
            continue
        veredito = str(v.get("veredito", "")).upper().replace("Ã", "A")
        if veredito != "ATENDE":
            item["status"] = "REVISAR"
            rotulo = "não atende" if veredito.startswith("NAO") else "evidência insuficiente"
            item["observacao_conferencia"] = (f"Segunda checagem ({rotulo}): {v.get('motivo', '').strip()} "
                                              + (item.get("observacao_conferencia") or "")).strip()
            mudaram += 1
    return mudaram


def processar_lote_completo(manual, nome_pasta, lista_arquivos, ausentes, objeto=None):
    """lista_arquivos: [(nome, bytes, tipo)]. Devolve o texto final da Nota Técnica ou None."""
    docs = ap.preparar_documentos(lista_arquivos)
    if not docs:
        print(f"   ❌ Nenhum documento em formato suportado em '{nome_pasta}'.")
        return None

    # 1) Triagem: qual capítulo se aplica (ou nenhum)
    capitulo_cod, justificativa = _triagem_capitulo(objeto, docs, nome_pasta)
    if capitulo_cod is None:
        print(f"   ❌ Não foi possível definir o capítulo aplicável para '{nome_pasta}'.")
        return None
    if capitulo_cod == "nenhum":
        print(f"   ⚪ Objeto não contemplado pelo Manual: {justificativa}")
        return ap.montar_texto_nao_aplicavel(objeto or nome_pasta, justificativa)
    capitulo = manual["capitulos"][capitulo_cod]
    print(f"   📘 Capítulo aplicável: {capitulo_cod} - {capitulo['titulo']}")

    # 2) Análise com evidências (reduz o lote se o volume estourar)
    docs_envio, cortados, resposta = list(docs), False, None
    while docs_envio:
        arquivos_remotos = []
        try:
            conteudo = _montar_conteudo(nome_pasta, capitulo_cod, capitulo, docs_envio, ausentes, arquivos_remotos)
            resposta = _chamar_gemini(conteudo, SYSTEM_PROMPT, nome_pasta)
            break
        except ErroVolume:
            print(f"   ⚠️ Erro 400 (limite de volume). Retirando '{docs_envio[-1]['nome']}' e tentando novamente...")
            docs_envio, cortados = docs_envio[:-1], True
        finally:
            _apagar_arquivos_gemini(arquivos_remotos)
    if resposta is None:
        if not docs_envio:
            print(f"   ❌ Nenhum documento restante para analisar em '{nome_pasta}'.")
        return None

    try:
        resultado = ap.extrair_json(resposta)
    except (ValueError, json.JSONDecodeError) as e:
        print(f"   ❌ Resposta da IA não é um JSON válido para '{nome_pasta}': {e}")
        return None

    # 3) Conferência automática das evidências
    stats = ap.conferir_evidencias(resultado, docs_envio, capitulo)
    print(f"   🔍 Conferência: {stats['confirmados']}/{stats['total']} achados confirmados, "
          f"{stats['descartados']} descartados por falta de evidência, {stats['corrigidos']} referências corrigidas.")

    # 4) Uma tentativa de corrigir os trechos dos achados descartados
    if stats["descartados"]:
        recuperados = _corrigir_descartados(resultado, stats, docs_envio, capitulo_cod, capitulo, ausentes, nome_pasta)
        print(f"   🩹 Correção dos trechos: {recuperados} achado(s) recuperado(s), "
              f"{stats['descartados']} continuam descartados.")

    # 4b) Regras fixas que não dependem da IA (ex.: vedação de áreas verdes, item 6.5.18)
    regras = ap.aplicar_regras_fixas(resultado, docs_envio, capitulo_cod, capitulo)
    stats["regras_fixas"] = len(regras)
    for item in regras:
        onde = (f"{item['documento']}, pág. {item.get('pagina_documento')}" if item.get("documento")
                else "ausência no ETP/TR")
        print(f"   📏 Regra fixa {item['item_manual']}: item \"{item['status']}\" incluído ({onde}).")

    # 5) Segunda checagem independente dos itens "conformes", com a página inteira como contexto
    mudaram = _segunda_checagem(resultado, nome_pasta, docs_envio, capitulo)
    if mudaram:
        print(f"   🔁 Segunda checagem: {mudaram} item(ns) conforme(s) passaram a \"Revisar\".")

    # 6) Todos os tópicos obrigatórios aparecem na Nota (os não abordados como "não verificável")
    ap.completar_topicos(resultado)
    texto = ap.montar_texto_nota(resultado, capitulo_cod, capitulo, ausentes, stats, documentos_cortados=cortados)

    # 7) Anexo: checklist por regra (por enquanto só para o capítulo 6.5)
    anexo = _anexo_checklist(manual, docs_envio, capitulo_cod, nome_pasta)
    return texto + ("\n\n" + anexo if anexo else "")


def _anexo_checklist(manual, docs, capitulo_cod, nome_pasta):
    """Gera o anexo "Checklist por regra" (checklist_rag.py). Falha no anexo não impede a Nota.
    Custa cerca de 8 chamadas ao Gemini por processo; desligue com ANEXO_CHECKLIST=0 no .env."""
    if capitulo_cod != "6.5" or os.getenv("ANEXO_CHECKLIST", "1").strip() in ("0", "false", "nao", "não"):
        return None
    try:
        import checklist_rag  # importado aqui: checklist_rag também importa este módulo
        itens, _ = checklist_rag.checklist(manual, docs, nome_pasta)
    except Exception as e:
        print(f"   ⚠️ Anexo do checklist não gerado para '{nome_pasta}': {e}")
        return ("ANEXO - CHECKLIST POR REGRA DO MANUAL (CAPÍTULO 6.5)\n"
                "Não foi possível gerar o checklist por regra nesta execução.")
    nao_conformes = sum(1 for i in itens if i["status"] == "NAO_CONFORME")
    print(f"   📋 Anexo: {len(itens)} regras conferidas, {nao_conformes} não conforme(s).")
    return ap.montar_anexo_checklist(itens, capitulo_cod)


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


def auditar_pastas_especificas(drive_serv, docs_serv, manual_ref, lista_ids, objetos=None):
    """'objetos' (opcional): {id_pasta: objeto da licitação no PNCP}, usado na triagem do capítulo."""
    objetos = objetos or {}
    pastas_vistas = set()
    for fid in lista_ids:
        if fid in pastas_vistas: continue
        pastas_vistas.add(fid)
        pasta = drive_serv.files().get(fileId=fid, fields='name').execute()
        print(f"\n--- 🧠 ANALISANDO: {pasta['name']} ---")
        arquivos = drive_serv.files().list(q=f"'{fid}' in parents and trashed = false",
                                           fields='files(id, name, mimeType)').execute().get('files', [])

        lote_ouro = []
        checklist = {"TR": False, "ETP": False, "EDITAL": False}
        for arq in arquivos:
            if arq.get('mimeType', '').startswith('application/vnd.google-apps'):
                continue  # documentos nativos do Google (ex: Nota Técnica anterior) não são anexos do processo
            data = drive_serv.files().get_media(fileId=arq['id']).execute()
            valido, tipo = classificar_documento(arq['name'], data)
            if valido:
                lote_ouro.append((arq['name'], data, tipo))
                if tipo in checklist: checklist[tipo] = True
                print(f"{arq['name'][:48]:<50} | ✅ VALIDO ({tipo})")
            else:
                print(f"{arq['name'][:48]:<50} | ❌ DESCARTADO")

        ausentes = [k for k, v in checklist.items() if not v]
        if lote_ouro:
            print(f"🧠 Gerando Nota Técnica...")
            res = processar_lote_completo(manual_ref, pasta['name'], lote_ouro, ausentes, objeto=objetos.get(fid))
            if res:
                criar_parecer_google_docs(drive_serv, docs_serv, fid, f"Nota_Tecnica_{pasta['name']}", res)
                print("✨ Sucesso.")
            else:
                print(f"   ⚠️ Nenhuma Nota Técnica gerada para '{pasta['name']}' (ver erro acima).")

            # Espaça as chamadas para não estourar o limite de requisições por minuto do Gemini (free tier)
            time.sleep(13)

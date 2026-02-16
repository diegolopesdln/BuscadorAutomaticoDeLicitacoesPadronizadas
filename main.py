import requests
from datetime import datetime, timedelta
import unicodedata
import time
import os

# --- CONFIGURAÇÕES DE MONITORAMENTO ---
URL_CONSULTA = "https://pncp.gov.br/api/consulta/v1/contratacoes/publicacao"
URL_BASE_ARQUIVOS = "https://pncp.gov.br/api/pncp/v1/orgaos"  #

NOMES_UASG = {
    "120001": "GABAER", "120625": "GAP-DF", "120006": "GAP-BR", "120630": "GAP-MN",
    "120024": "BAPV", "120641": "BAPV", "120023": "BASV", "120637": "BABV",
    "120628": "GAP-BE", "120013": "CLA", "120632": "GAP-RF", "120624": "BAAN",
    "120638": "BACG", "120014": "BAFZ", "120025": "EPCAR", "120636": "GAP-LS",
    "120064": "EEAR", "120060": "AFA", "120633": "GAP-SP", "120016": "GAP-SJ",
    "120073": "BAFL", "120645": "GAP-GL", "120623": "GAP-AF", "120039": "GAP-RJ"
}

OBJETOS_ALVO = ["limpeza", "conservação", "refrigeração", "ar condicionado", "climatização", "impressão",
                "manutenção predial"]
TERMOS_EXCLUSAO = ["material de limpeza", "generos alimenticios", "expediente", "aquisição de materiais", "aquisição de material", "serviços gráficos", "impressão gráfica"]
CNPJ_DIRAD = "00394429000100"  #
DIAS_ATRAS = 30

# Tabela de Domínio 5.12 - Tipos de Documento
DOC_TYPES = {1: "AVISO", 2: "EDITAL", 4: "TR", 7: "ETP", 12: "CONTRATO"}


def normalizar(txt):
    return unicodedata.normalize('NFKD', txt).encode('ASCII', 'ignore').decode('ASCII').lower() if txt else ""


def verificar_match(descricao):
    desc = normalizar(descricao)
    if any(normalizar(ex) in desc for ex in TERMOS_EXCLUSAO): return False
    return any(normalizar(obj) in desc for obj in OBJETOS_ALVO)


def baixar_e_identificar(cnpj, ano, seq, unidade_nome, num_compra):
    pasta = os.path.join("Editais_DIRAD", f"{unidade_nome}_{num_compra}_{ano}".replace("/", "-"))
    if not os.path.exists(pasta): os.makedirs(pasta)

    url_lista = f"{URL_BASE_ARQUIVOS}/{cnpj}/compras/{ano}/{seq}/arquivos"  #
    headers = {'User-Agent': 'Mozilla/5.0'}

    try:
        res = requests.get(url_lista, headers=headers, timeout=15)
        if res.status_code == 200:
            arquivos = res.json()
            sucessos = 0
            for arq in arquivos:
                doc_id = arq.get('sequencialDocumento')
                t_id = arq.get('tipoDocumentoId')
                prefixo = DOC_TYPES.get(t_id, "OUTRO")

                url_dl = f"{url_lista}/{doc_id}"  #
                doc_res = requests.get(url_dl, headers=headers, timeout=30)

                if doc_res.status_code == 200:
                    content = doc_res.content
                    ext = ".pdf" if content.startswith(b"%PDF") else ".zip" if content.startswith(
                        b"PK\x03\x04") else ".bin"

                    nome_original = arq.get('nomeArquivo') or f"documento_{doc_id}"
                    nome_final = f"{prefixo}_{nome_original}"
                    if not nome_final.lower().endswith(ext): nome_final += ext

                    with open(os.path.join(pasta, nome_final), 'wb') as f:
                        f.write(content)
                    sucessos += 1
            return f"✅ {sucessos} arquivos salvos"
    except:
        pass
    return "⚠️ Erro ao acessar arquivos"


def main():
    print("=" * 80)
    print(f"{'MONITOR DE LICITAÇÕES DIRAD - PNCP':^80}")
    print("=" * 80)

    fim = datetime.now().strftime("%Y%m%d")
    ini = (datetime.now() - timedelta(days=DIAS_ATRAS)).strftime("%Y%m%d")
    total_match = 0

    for uasg in NOMES_UASG.keys():
        params = {
            "dataInicial": ini, "dataFinal": fim,
            "codigoModalidadeContratacao": 6,  # Pregão Eletrônico
            "codigoUnidadeAdministrativa": uasg,
            "cnpj": CNPJ_DIRAD, "pagina": 1
        }

        try:
            r = requests.get(URL_CONSULTA, params=params, timeout=15)
            if r.status_code == 200:
                dados = r.json().get("data", [])
                for item in dados:
                    objeto = item.get("objetoCompra", "")
                    if verificar_match(objeto):
                        total_match += 1
                        cnpj_unidade = item.get("orgaoEntidade", {}).get("cnpj") or CNPJ_DIRAD  #
                        ano = item.get("anoCompra")  #
                        seq = item.get("sequencialCompra")
                        num_compra = item.get("numeroCompra")
                        unidade_nome = NOMES_UASG[uasg]
                        valor = item.get("valorTotalEstimado", 0)

                        # --- RETORNO VISUAL DETALHADO ---
                        print(f"\n📌 [MATCH #{total_match}]")
                        print(f"   🏛️ UNIDADE: {unidade_nome} (UASG: {uasg})")
                        print(f"   📄 LICITAÇÃO: {num_compra}/{ano}")
                        print(f"   💰 VALOR ESTIMADO: R$ {valor:,.2f}" if valor else "   💰 VALOR: Não informado")
                        print(f"   🛠️ OBJETO: {objeto[:200]}...")  # Trunca para não poluir

                        # Processa o download
                        status_dl = baixar_e_identificar(cnpj_unidade, ano, seq, unidade_nome, num_compra)
                        print(f"   📂 DOWNLOAD: {status_dl}")
                        print("-" * 80)
            time.sleep(0.1)
        except:
            continue

    print(f"\nBusca finalizada. Total de processos relevantes encontrados: {total_match}")


if __name__ == "__main__":
    main()
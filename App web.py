"""
app_web.py
------------
Versão WEB do aplicativo de relatório de licitações COMAER/PNCP.

Roda um pequeno servidor no seu PC. Você acessa a interface pelo NAVEGADOR
de qualquer dispositivo na MESMA REDE WI-FI (tablet, celular, outro PC) —
não precisa instalar nada no tablet, só abrir o navegador.

Pré-requisito: este arquivo deve ficar NA MESMA PASTA que:
    - relatorio_anual.py   (o motor que faz as buscas e monta a planilha)
    - buscador_pncp.py     (de onde vêm NOMES_UASG e MODALIDADES_CONTRATACAO)

Instalação (uma vez só):
    pip install flask

Como rodar:
    python app_web.py

Depois disso, o terminal vai mostrar algo como:
    * Running on http://0.0.0.0:5000

No PRÓPRIO PC, acesse:
    http://localhost:5000

No TABLET (mesma rede Wi-Fi do PC), acesse:
    http://<IP_DO_SEU_PC>:5000

Para descobrir o IP do PC no Windows, rode no PowerShell (em outra janela,
com o servidor já rodando):
    ipconfig
Procure por "Endereço IPv4" da sua conexão Wi-Fi (ex: 192.168.0.10).
"""

import os
import sys
import threading
from datetime import datetime

from flask import Flask, render_template_string, request, jsonify, send_file, redirect, url_for

import relatorio_anual as core

app = Flask(__name__)

# Estado global do "trabalho" em andamento (é um app de uso único/local, não
# precisa de banco de dados nem de suporte a múltiplos usuários simultâneos).
estado = {
    "rodando": False,
    "log": [],
    "resultado": None,   # caminho do arquivo gerado, se sucesso
    "erro": None,
}
trava_estado = threading.Lock()


# ----------------------------------------------------------------------
# Preparação das opções de UASG e modalidade (mesmo padrão do app desktop)
# ----------------------------------------------------------------------
def montar_opcoes():
    uasgs_dirad = core.obter_uasgs_dirad()  # {codigo: nome}
    if len(uasgs_dirad) < 12:
        faltando = [
            token for token in core.UNIDADES_DIRAD
            if not any(token.upper() in nome.upper() for nome in uasgs_dirad.values())
        ]
        print(f"⚠️  Atenção: só encontrei {len(uasgs_dirad)} de 12 UASGs da DIRAD em NOMES_UASG. "
              f"Não encontradas: {', '.join(faltando)}")

    opcoes_uasg = [{"valor": "", "texto": "Todas as 12 UASGs da DIRAD"}]
    for codigo, nome in uasgs_dirad.items():
        opcoes_uasg.append({"valor": codigo, "texto": f"{nome} ({codigo})"})

    opcoes_modalidade = [{"valor": "", "texto": "Todas as modalidades"}]
    for codigo, nome in core.MODALIDADES_CONTRATACAO.items():
        opcoes_modalidade.append({"valor": codigo, "texto": f"{nome} ({codigo})"})

    return uasgs_dirad, opcoes_uasg, opcoes_modalidade


UASGS_DIRAD, OPCOES_UASG, OPCOES_MODALIDADE = montar_opcoes()


# ----------------------------------------------------------------------
# Redirecionamento de print() do motor para o log em memória (visto no navegador)
#
# IMPORTANTE: sys.stdout é global ao processo, não por thread. Se a gente
# simplesmente trocasse sys.stdout no início da geração e devolvesse no
# final, qualquer print() de OUTRA thread nesse meio-tempo (ex: do próprio
# Flask/Werkzeug tratando outra requisição) seria capturado por engano no
# log da geração. Por isso, o redirecionador abaixo só intercepta escritas
# vindas da thread de geração em andamento; tudo o resto passa direto para
# a saída padrão original do processo.
# ----------------------------------------------------------------------
_stdout_original = sys.stdout


class _StdoutHibrido:
    """Redireciona para o log em memória APENAS as escritas feitas pela
    thread de geração ativa (identificada por threading.get_ident()).
    Escritas de qualquer outra thread (ex: o servidor Flask) passam direto
    para a saída padrão original do processo."""

    def __init__(self):
        self._alvos = {}  # {thread_ident: (lista_log, trava)}
        self._alvos_trava = threading.Lock()
        self._buffers = {}  # buffer parcial de linha por thread

    def registrar(self, thread_ident, lista_log, trava_lista):
        with self._alvos_trava:
            self._alvos[thread_ident] = (lista_log, trava_lista)
            self._buffers[thread_ident] = ""

    def desregistrar(self, thread_ident):
        with self._alvos_trava:
            self._alvos.pop(thread_ident, None)
            self._buffers.pop(thread_ident, None)

    def write(self, texto):
        ident = threading.get_ident()
        with self._alvos_trava:
            alvo = self._alvos.get(ident)
        if alvo is None:
            _stdout_original.write(texto)
            return
        lista_log, trava_lista = alvo
        self._buffers[ident] = self._buffers.get(ident, "") + texto
        while "\n" in self._buffers[ident]:
            linha, self._buffers[ident] = self._buffers[ident].split("\n", 1)
            if linha.strip():
                with trava_lista:
                    lista_log.append(linha)

    def flush(self):
        _stdout_original.flush()


sys.stdout = _StdoutHibrido()


def _executar_geracao(uasgs_filtro, data_inicio, data_fim, modalidades_filtro, com_itens=False, com_resultados=False):
    thread_ident = threading.get_ident()
    sys.stdout.registrar(thread_ident, estado["log"], trava_estado)
    try:
        caminho = core.gerar_relatorio_anual(
            uasgs_filtro=uasgs_filtro,
            data_inicio_custom=data_inicio,
            data_fim_custom=data_fim,
            modalidades_filtro=modalidades_filtro,
            com_itens=com_itens,
            com_resultados_item=com_resultados,
        )
        with trava_estado:
            estado["resultado"] = caminho
    except Exception as e:
        with trava_estado:
            estado["erro"] = str(e)
        print(f"❌ Erro inesperado durante a geração: {e}")
    finally:
        sys.stdout.desregistrar(thread_ident)
        with trava_estado:
            estado["rodando"] = False


# ----------------------------------------------------------------------
# Rotas
# ----------------------------------------------------------------------
PAGINA_PRINCIPAL = """
<!DOCTYPE html>
<html lang="pt-br">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Relatório Anual - COMAER/PNCP</title>
<style>
  body { font-family: Arial, sans-serif; background: #f2f4f7; margin: 0; padding: 16px; }
  .cartao { background: #fff; border-radius: 12px; padding: 20px; max-width: 640px; margin: 0 auto;
            box-shadow: 0 2px 8px rgba(0,0,0,0.08); }
  h1 { font-size: 1.3em; color: #003366; margin-top: 0; }
  label { display: block; margin-top: 14px; font-weight: bold; color: #333; }
  select, input[type=date] { width: 100%; padding: 10px; font-size: 1em; margin-top: 4px;
            border: 1px solid #ccc; border-radius: 8px; box-sizing: border-box; }
  .opcao-checkbox { display: flex; align-items: center; margin-top: 14px; gap: 8px; }
  .opcao-checkbox input[type=checkbox] { width: 20px; height: 20px; flex-shrink: 0; }
  .opcao-checkbox label { margin-top: 0; font-weight: normal; }
  .opcao-checkbox.desabilitada label { color: #999; }
  button { width: 100%; padding: 14px; margin-top: 20px; font-size: 1.1em; font-weight: bold;
           background: #003366; color: #fff; border: none; border-radius: 8px; cursor: pointer; }
  button:disabled { background: #999; }
  #log { background: #111; color: #0f0; font-family: monospace; font-size: 0.85em; padding: 12px;
         border-radius: 8px; height: 260px; overflow-y: auto; margin-top: 16px; white-space: pre-wrap; display: none; }
  #resultado { margin-top: 16px; padding: 14px; border-radius: 8px; display: none; }
  #resultado.sucesso { background: #d4edda; color: #155724; }
  #resultado.erro { background: #f8d7da; color: #721c24; }
  #resultado a { color: inherit; font-weight: bold; }
  .spinner { display: inline-block; width: 14px; height: 14px; border: 2px solid #fff;
             border-top-color: transparent; border-radius: 50%; animation: girar 0.8s linear infinite;
             vertical-align: middle; margin-right: 6px; }
  @keyframes girar { to { transform: rotate(360deg); } }
</style>
</head>
<body>
<div class="cartao">
  <h1>📊 Relatório Anual de Licitações — COMAER/PNCP</h1>

  <form id="form-gerar">
    <label for="uasg">UASG</label>
    <select id="uasg" name="uasg">
      {% for o in opcoes_uasg %}
        <option value="{{ o.valor }}">{{ o.texto }}</option>
      {% endfor %}
    </select>

    <label for="modalidade">Modalidade</label>
    <select id="modalidade" name="modalidade">
      {% for o in opcoes_modalidade %}
        <option value="{{ o.valor }}">{{ o.texto }}</option>
      {% endfor %}
    </select>

    <label for="data_inicio">Data inicial</label>
    <input type="date" id="data_inicio" name="data_inicio" value="{{ data_inicio_padrao }}">

    <label for="data_fim">Data final</label>
    <input type="date" id="data_fim" name="data_fim" value="{{ data_fim_padrao }}">

    <div class="opcao-checkbox">
      <input type="checkbox" id="com_itens" name="com_itens">
      <label for="com_itens">Buscar itens de cada licitação (mais lento)</label>
    </div>
    <div class="opcao-checkbox desabilitada" id="linha-com-resultados">
      <input type="checkbox" id="com_resultados" name="com_resultados" disabled>
      <label for="com_resultados">Buscar fornecedor vencedor de cada item (ainda mais lento)</label>
    </div>

    <button type="submit" id="botao-gerar">Gerar Relatório</button>
  </form>

  <div id="log"></div>
  <div id="resultado"></div>
</div>

<script>
const form = document.getElementById('form-gerar');
const botao = document.getElementById('botao-gerar');
const logDiv = document.getElementById('log');
const resultadoDiv = document.getElementById('resultado');
const checkComItens = document.getElementById('com_itens');
const checkComResultados = document.getElementById('com_resultados');
const linhaComResultados = document.getElementById('linha-com-resultados');
let intervalId = null;

checkComItens.addEventListener('change', () => {
    checkComResultados.disabled = !checkComItens.checked;
    linhaComResultados.classList.toggle('desabilitada', !checkComItens.checked);
    if (!checkComItens.checked) checkComResultados.checked = false;
});

form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    botao.disabled = true;
    botao.innerHTML = '<span class="spinner"></span> Gerando...';
    logDiv.style.display = 'block';
    logDiv.textContent = '';
    resultadoDiv.style.display = 'none';

    const dados = new URLSearchParams(new FormData(form));
    const resp = await fetch('/gerar', { method: 'POST', body: dados });
    const json = await resp.json();
    if (!json.ok) {
        mostrarErro(json.mensagem);
        return;
    }
    intervalId = setInterval(consultarStatus, 1000);
});

async function consultarStatus() {
    const resp = await fetch('/status');
    const json = await resp.json();
    logDiv.textContent = json.log.join('\\n');
    logDiv.scrollTop = logDiv.scrollHeight;

    if (!json.rodando) {
        clearInterval(intervalId);
        botao.disabled = false;
        botao.textContent = 'Gerar Relatório';
        if (json.erro) {
            mostrarErro(json.erro);
        } else if (json.resultado) {
            mostrarSucesso(json.resultado);
        } else {
            mostrarInfo('Busca concluída, mas nenhuma licitação foi encontrada no período/UASG informados.');
        }
    }
}

function mostrarSucesso(caminho) {
    resultadoDiv.className = 'sucesso';
    resultadoDiv.style.display = 'block';
    const nomeArquivo = caminho.split(/[\\\\/]/).pop();
    resultadoDiv.innerHTML = '✅ Planilha gerada: <b>' + nomeArquivo + '</b><br>' +
        '<a href="/baixar" download>⬇️ Baixar planilha</a>';
}

function mostrarErro(msg) {
    resultadoDiv.className = 'erro';
    resultadoDiv.style.display = 'block';
    resultadoDiv.textContent = '❌ ' + msg;
    botao.disabled = false;
    botao.textContent = 'Gerar Relatório';
}

function mostrarInfo(msg) {
    resultadoDiv.className = 'sucesso';
    resultadoDiv.style.display = 'block';
    resultadoDiv.textContent = 'ℹ️ ' + msg;
}
</script>
</body>
</html>
"""


@app.route("/")
def pagina_inicial():
    hoje = core.obter_data_final()
    inicio_ano = datetime(hoje.year, 1, 1)
    return render_template_string(
        PAGINA_PRINCIPAL,
        opcoes_uasg=OPCOES_UASG,
        opcoes_modalidade=OPCOES_MODALIDADE,
        data_inicio_padrao=inicio_ano.strftime("%Y-%m-%d"),
        data_fim_padrao=hoje.strftime("%Y-%m-%d"),
    )


@app.route("/gerar", methods=["POST"])
def gerar():
    with trava_estado:
        if estado["rodando"]:
            return jsonify(ok=False, mensagem="Já existe uma geração em andamento. Aguarde terminar.")

    uasg_selecionada = request.form.get("uasg", "")
    modalidade_selecionada = request.form.get("modalidade", "")
    texto_inicio = request.form.get("data_inicio", "")
    texto_fim = request.form.get("data_fim", "")
    com_itens = request.form.get("com_itens") == "on"
    com_resultados = com_itens and request.form.get("com_resultados") == "on"

    try:
        data_inicio = datetime.strptime(texto_inicio, "%Y-%m-%d")
        data_fim = datetime.strptime(texto_fim, "%Y-%m-%d")
    except ValueError:
        return jsonify(ok=False, mensagem="Datas inválidas. Use o seletor de data do navegador.")

    if data_inicio > data_fim:
        return jsonify(ok=False, mensagem="A data inicial não pode ser posterior à data final.")

    uasgs_filtro = [uasg_selecionada] if uasg_selecionada else list(UASGS_DIRAD.keys())
    modalidades_filtro = [modalidade_selecionada] if modalidade_selecionada else None

    with trava_estado:
        estado["rodando"] = True
        estado["log"] = []
        estado["resultado"] = None
        estado["erro"] = None

    thread = threading.Thread(
        target=_executar_geracao,
        args=(uasgs_filtro, data_inicio, data_fim, modalidades_filtro, com_itens, com_resultados),
        daemon=True,
    )
    thread.start()

    return jsonify(ok=True)


@app.route("/status")
def status():
    with trava_estado:
        return jsonify(
            rodando=estado["rodando"],
            log=list(estado["log"]),
            resultado=estado["resultado"],
            erro=estado["erro"],
        )


@app.route("/baixar")
def baixar():
    with trava_estado:
        caminho = estado["resultado"]
    if not caminho or not os.path.exists(caminho):
        return "Nenhum arquivo disponível para download.", 404
    return send_file(caminho, as_attachment=True, download_name=os.path.basename(caminho))


if __name__ == "__main__":
    print("=" * 70)
    print("Servidor iniciando...")
    print("No PRÓPRIO PC, acesse:      http://localhost:5000")
    print("No TABLET (mesma Wi-Fi):    http://<IP_DO_SEU_PC>:5000")
    print("(rode 'ipconfig' em outra janela do PowerShell para achar o IP)")
    print("=" * 70)
    app.run(host="0.0.0.0", port=5000, debug=False)
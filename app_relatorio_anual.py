"""
app_relatorio_anual.py
------------------------
Aplicativo de desktop (interface gráfica, Tkinter) para gerar a planilha de
licitações do COMAER/PNCP sem precisar usar a linha de comando.

Pré-requisito: este arquivo deve ficar NA MESMA PASTA que:
    - relatorio_anual.py   (o motor que faz as buscas e monta a planilha)
    - buscador_pncp.py     (de onde vêm NOMES_UASG e MODALIDADES_CONTRATACAO)

Como rodar:
    python app_relatorio_anual.py

Não precisa passar nenhum argumento - tudo é preenchido na janela que abre.
"""

import os
import sys
import threading
import queue
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from datetime import datetime, timedelta

# Importa o motor (deve estar na mesma pasta)
try:
    import relatorio_anual as core
except ImportError as e:
    print("❌ Não foi possível importar 'relatorio_anual.py'.")
    print("   Verifique se este arquivo está na MESMA PASTA que relatorio_anual.py e buscador_pncp.py.")
    print(f"   Erro original: {e}")
    sys.exit(1)


class AppRelatorioAnual(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Relatório Anual de Licitações - COMAER/PNCP")
        self.geometry("720x560")
        self.minsize(640, 480)

        self.fila_log = queue.Queue()
        self.gerando = False

        self._montar_uasgs_dirad()
        self._montar_interface()
        self._processar_fila_log()

    # ------------------------------------------------------------------
    # Preparação de dados
    # ------------------------------------------------------------------
    def _montar_uasgs_dirad(self):
        """Monta a lista de opções da UASG a partir das 12 unidades da DIRAD."""
        self.uasgs_dirad = core.obter_uasgs_dirad()  # {codigo: nome}
        if len(self.uasgs_dirad) < 12:
            faltando = [
                token for token in core.UNIDADES_DIRAD
                if not any(token.upper() in nome.upper() for nome in self.uasgs_dirad.values())
            ]
            print(f"⚠️  Atenção: só encontrei {len(self.uasgs_dirad)} de 12 UASGs da DIRAD em NOMES_UASG. "
                  f"Não encontradas: {', '.join(faltando)}")

        # Opções do combobox: "Todas as 12 UASGs da DIRAD" + uma por unidade
        self.opcoes_uasg = ["Todas as 12 UASGs da DIRAD"] + [
            f"{nome} ({codigo})" for codigo, nome in self.uasgs_dirad.items()
        ]
        # Mapa reverso: texto exibido -> código da UASG (None para a opção "Todas")
        self.mapa_opcao_para_codigo = {"Todas as 12 UASGs da DIRAD": None}
        for codigo, nome in self.uasgs_dirad.items():
            self.mapa_opcao_para_codigo[f"{nome} ({codigo})"] = codigo

    # ------------------------------------------------------------------
    # Interface
    # ------------------------------------------------------------------
    def _montar_interface(self):
        padding = {"padx": 12, "pady": 6}

        frame_form = ttk.Frame(self)
        frame_form.pack(fill="x", **padding)

        # --- UASG ---
        ttk.Label(frame_form, text="UASG:").grid(row=0, column=0, sticky="w", pady=4)
        self.combo_uasg = ttk.Combobox(
            frame_form, values=self.opcoes_uasg, state="readonly", width=45
        )
        self.combo_uasg.current(0)  # padrão: todas as 12
        self.combo_uasg.grid(row=0, column=1, sticky="we", pady=4, padx=(8, 0))

        # --- Modalidade ---
        ttk.Label(frame_form, text="Modalidade:").grid(row=1, column=0, sticky="w", pady=4)
        self.opcoes_modalidade = ["Todas as modalidades"] + [
            f"{nome} ({codigo})" for codigo, nome in core.MODALIDADES_CONTRATACAO.items()
        ]
        self.mapa_modalidade_para_codigo = {"Todas as modalidades": None}
        for codigo, nome in core.MODALIDADES_CONTRATACAO.items():
            self.mapa_modalidade_para_codigo[f"{nome} ({codigo})"] = codigo

        self.combo_modalidade = ttk.Combobox(
            frame_form, values=self.opcoes_modalidade, state="readonly", width=45
        )
        self.combo_modalidade.current(0)  # padrão: todas as modalidades
        self.combo_modalidade.grid(row=1, column=1, sticky="we", pady=4, padx=(8, 0))

        # --- Datas ---
        hoje = core.obter_data_final()
        inicio_ano = datetime(hoje.year, 1, 1)

        ttk.Label(frame_form, text="Data inicial (DD/MM/AAAA):").grid(row=2, column=0, sticky="w", pady=4)
        self.entry_inicio = ttk.Entry(frame_form, width=20)
        self.entry_inicio.insert(0, inicio_ano.strftime("%d/%m/%Y"))
        self.entry_inicio.grid(row=2, column=1, sticky="w", pady=4, padx=(8, 0))

        ttk.Label(frame_form, text="Data final (DD/MM/AAAA):").grid(row=3, column=0, sticky="w", pady=4)
        self.entry_fim = ttk.Entry(frame_form, width=20)
        self.entry_fim.insert(0, hoje.strftime("%d/%m/%Y"))
        self.entry_fim.grid(row=3, column=1, sticky="w", pady=4, padx=(8, 0))

        frame_form.columnconfigure(1, weight=1)

        # --- Opções de itens (checkboxes) ---
        frame_opcoes = ttk.Frame(self)
        frame_opcoes.pack(fill="x", padx=12, pady=(4, 0))

        self.var_com_itens = tk.BooleanVar(value=False)
        self.check_com_itens = ttk.Checkbutton(
            frame_opcoes, text="Buscar itens de cada licitação (mais lento)",
            variable=self.var_com_itens, command=self._ao_alternar_com_itens,
        )
        self.check_com_itens.pack(anchor="w")

        self.var_com_resultados = tk.BooleanVar(value=False)
        self.check_com_resultados = ttk.Checkbutton(
            frame_opcoes, text="Buscar fornecedor vencedor de cada item (ainda mais lento)",
            variable=self.var_com_resultados, state="disabled",
        )
        self.check_com_resultados.pack(anchor="w")

        # --- Botão ---
        self.botao_gerar = ttk.Button(self, text="Gerar Relatório", command=self._ao_clicar_gerar)
        self.botao_gerar.pack(pady=(4, 8))

        # --- Barra de progresso (indeterminada, só mostra que está rodando) ---
        self.barra_progresso = ttk.Progressbar(self, mode="indeterminate")
        self.barra_progresso.pack(fill="x", padx=12, pady=(0, 8))

        # --- Log de saída ---
        ttk.Label(self, text="Progresso:").pack(anchor="w", padx=12)
        self.texto_log = scrolledtext.ScrolledText(self, height=18, state="disabled", wrap="word")
        self.texto_log.pack(fill="both", expand=True, padx=12, pady=(0, 12))

    # ------------------------------------------------------------------
    # Ações
    # ------------------------------------------------------------------
    def _ao_alternar_com_itens(self):
        """O checkbox de 'resultados' só faz sentido se 'itens' estiver ativo."""
        if self.var_com_itens.get():
            self.check_com_resultados.config(state="normal")
        else:
            self.var_com_resultados.set(False)
            self.check_com_resultados.config(state="disabled")

    def _ao_clicar_gerar(self):
        if self.gerando:
            return  # já está rodando, ignora clique duplicado

        opcao_selecionada = self.combo_uasg.get()
        codigo_uasg = self.mapa_opcao_para_codigo.get(opcao_selecionada)
        uasgs_filtro = [codigo_uasg] if codigo_uasg else list(self.uasgs_dirad.keys())

        opcao_modalidade = self.combo_modalidade.get()
        codigo_modalidade = self.mapa_modalidade_para_codigo.get(opcao_modalidade)
        modalidades_filtro = [codigo_modalidade] if codigo_modalidade else None

        texto_inicio = self.entry_inicio.get().strip()
        texto_fim = self.entry_fim.get().strip()

        try:
            data_inicio = core.parse_data_br(texto_inicio)
            data_fim = core.parse_data_br(texto_fim)
        except ValueError as e:
            messagebox.showerror("Data inválida", str(e))
            return

        if data_inicio > data_fim:
            messagebox.showerror(
                "Período inválido",
                f"A data inicial ({texto_inicio}) é posterior à data final ({texto_fim}).",
            )
            return

        # Limpa o log e desabilita o botão enquanto roda
        self._limpar_log()
        self._definir_estado_rodando(True)

        thread = threading.Thread(
            target=self._executar_geracao,
            args=(uasgs_filtro, data_inicio, data_fim, modalidades_filtro,
                  self.var_com_itens.get(), self.var_com_resultados.get()),
            daemon=True,
        )
        thread.start()

    def _executar_geracao(self, uasgs_filtro, data_inicio, data_fim, modalidades_filtro=None,
                           com_itens=False, com_resultados=False):
        """Roda em background (thread separada) para não travar a janela."""
        caminho_gerado = None
        erro = None

        # Redireciona os prints do motor para a fila, que a thread principal
        # da interface consome e exibe na caixa de log.
        stdout_original = sys.stdout
        sys.stdout = _RedirecionadorParaFila(self.fila_log)
        try:
            caminho_gerado = core.gerar_relatorio_anual(
                uasgs_filtro=uasgs_filtro,
                data_inicio_custom=data_inicio,
                data_fim_custom=data_fim,
                modalidades_filtro=modalidades_filtro,
                com_itens=com_itens,
                com_resultados_item=com_resultados,
            )
        except Exception as e:
            erro = str(e)
            print(f"❌ Erro inesperado durante a geração: {erro}")
        finally:
            sys.stdout = stdout_original

        # Avisa a thread principal que terminou (via fila, processado no loop do Tk)
        self.fila_log.put(("__FIM__", caminho_gerado, erro))

    def _definir_estado_rodando(self, rodando):
        self.gerando = rodando
        self.botao_gerar.config(state="disabled" if rodando else "normal")
        if rodando:
            self.barra_progresso.start(12)
        else:
            self.barra_progresso.stop()

    def _limpar_log(self):
        self.texto_log.config(state="normal")
        self.texto_log.delete("1.0", tk.END)
        self.texto_log.config(state="disabled")

    def _escrever_log(self, mensagem):
        self.texto_log.config(state="normal")
        self.texto_log.insert(tk.END, mensagem + "\n")
        self.texto_log.see(tk.END)
        self.texto_log.config(state="disabled")

    def _processar_fila_log(self):
        """Consome mensagens da fila (populada pela thread de background) e
        atualiza a interface. Roda periodicamente no loop principal do Tk."""
        try:
            while True:
                item = self.fila_log.get_nowait()
                if isinstance(item, tuple) and item and item[0] == "__FIM__":
                    _, caminho_gerado, erro = item
                    self._ao_terminar_geracao(caminho_gerado, erro)
                else:
                    self._escrever_log(str(item))
        except queue.Empty:
            pass
        finally:
            self.after(150, self._processar_fila_log)

    def _ao_terminar_geracao(self, caminho_gerado, erro):
        self._definir_estado_rodando(False)
        if erro:
            messagebox.showerror("Erro", f"Ocorreu um erro durante a geração:\n{erro}")
        elif caminho_gerado:
            resposta = messagebox.askyesno(
                "Concluído",
                f"Planilha gerada com sucesso em:\n{caminho_gerado}\n\nDeseja abrir a pasta agora?",
            )
            if resposta:
                self._abrir_pasta(caminho_gerado)
        else:
            messagebox.showinfo(
                "Concluído",
                "A busca terminou, mas nenhuma licitação foi encontrada no período/UASG informados.",
            )

    def _abrir_pasta(self, caminho_arquivo):
        pasta = os.path.dirname(caminho_arquivo)
        try:
            if sys.platform.startswith("win"):
                os.startfile(pasta)  # noqa: S606 (específico do Windows, uso intencional)
            elif sys.platform == "darwin":
                os.system(f'open "{pasta}"')
            else:
                os.system(f'xdg-open "{pasta}"')
        except Exception as e:
            messagebox.showwarning("Aviso", f"Não foi possível abrir a pasta automaticamente:\n{e}")


class _RedirecionadorParaFila:
    """Objeto tipo-arquivo que recebe os prints do motor e os empilha numa
    fila, para serem exibidos na caixa de log da interface gráfica."""

    def __init__(self, fila):
        self.fila = fila
        self._buffer = ""

    def write(self, texto):
        self._buffer += texto
        while "\n" in self._buffer:
            linha, self._buffer = self._buffer.split("\n", 1)
            if linha.strip():
                self.fila.put(linha)

    def flush(self):
        pass


if __name__ == "__main__":
    app = AppRelatorioAnual()
    app.mainloop()
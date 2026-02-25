import time
import buscador_pncp
import auditor_inteligente
from datetime import datetime

def executar_missao_completa():
    start_time = time.time()
    print(f"🚀 [ROBÔ PADRONIZAR] Iniciando operação em {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}")

    try:
        # 1. Autenticação de Sistemas
        print("🔐 Autenticando serviços Google...")
        dr_s, dc_s, gm_s = auditor_inteligente.autenticar_servicos()

        # 2. Varredura e Captura no PNCP
        novas_licitacoes = buscador_pncp.executar_busca_diaria()

        if novas_licitacoes:
            print(f"📂 {len(novas_licitacoes)} novos processos capturados. Iniciando análise...")

            # 3. Preparação do "Cérebro"
            manual_ref = auditor_inteligente.obter_manual_local_gemini()

            if manual_ref:
                # 4. Auditoria Técnica
                ids_para_auditar = [lic['id'] for lic in novas_licitacoes]
                auditor_inteligente.auditar_pastas_especificas(dr_s, dc_s, manual_ref, ids_para_auditar)
            else:
                print("⚠️ Falha ao carregar o Manual. Prosseguindo apenas com o relatório de captura.")

        # 5. Relatório Executivo HTML
        duration = (time.time() - start_time) / 60
        linhas_tabela = ""

        if novas_licitacoes:
            for lic in novas_licitacoes:
                # Geramos o link direto para a pasta no Drive
                link_drive = f"https://drive.google.com/drive/folders/{lic['id']}"

                # CORREÇÃO: Inserindo o link dinâmico no botão da última coluna
                linhas_tabela += f"""
                <tr>
                    <td style="border: 1px solid #ddd; padding: 12px; font-weight: bold; color: #003366;">{lic['unidade']}</td>
                    <td style="border: 1px solid #ddd; padding: 12px; text-align: center;">{lic['numero']}</td>
                    <td style="border: 1px solid #ddd; padding: 12px; font-size: 12px; text-align: justify; color: #555;">{lic['objeto']}</td>
                    <td style="border: 1px solid #ddd; padding: 12px; text-align: center;">
                        <a href="{link_drive}" style="background-color: #28a745; color: white; padding: 6px 12px; text-decoration: none; border-radius: 4px; font-size: 11px; font-weight: bold; display: inline-block;">
                            ABRIR PASTA
                        </a>
                    </td>
                </tr>
                """
        else:
            linhas_tabela = "<tr><td colspan='4' style='padding: 20px; text-align: center; color: #888;'>Nenhum novo registro identificado nas últimas 24h.</td></tr>"

        corpo_html = f"""
        <html>
        <body style="font-family: Arial, sans-serif; background-color: #f4f4f4; padding: 20px;">
            <div style="max-width: 850px; margin: auto; background: #fff; border-radius: 8px; overflow: hidden; border: 1px solid #ddd;">
                <div style="background-color: #003366; color: white; padding: 30px; text-align: center;">
                    <h1 style="margin: 0; letter-spacing: 2px;">ROBÔ PADRONIZAR</h1>
                </div>
                <div style="padding: 30px;">
                    <p style="color: #333;">Prezado Gestor, segue o reporte de conformidade referente à varredura realizada no <b>Portal Nacional de Contratações Públicas (PNCP)</b>:</p>

                    <table style="width: 100%; border-collapse: collapse; margin-top: 20px;">
                        <thead>
                            <tr style="background-color: #003366; color: white;">
                                <th style="padding: 12px; border: 1px solid #ddd;">Unidade</th>
                                <th style="padding: 12px; border: 1px solid #ddd;">Licitação</th>
                                <th style="padding: 12px; border: 1px solid #ddd;">Objeto (Dados PNCP)</th>
                                <th style="padding: 12px; border: 1px solid #ddd;">Acesso</th>
                            </tr>
                        </thead>
                        <tbody>
                            {linhas_tabela}
                        </tbody>
                    </table>

                    <div style="margin-top: 30px; padding: 15px; background-color: #f9f9f9; border-left: 4px solid #003366;">
                        <p style="margin: 0; font-size: 13px; color: #666;">
                            <b>Duração do Processamento:</b> {duration:.2f} min<br>
                         </p>
                    </div>
                </div>
                <div style="background: #f1f1f1; padding: 15px; text-align: center; font-size: 11px; color: #999;">
                    Este é um relatório automático gerado pelo <b>Robô Padronizar</b>.<br>
                    Subdiretoria de Apoio Administrativo - SDAP
                </div>
            </div>
        </body>
        </html>
        """

        auditor_inteligente.enviar_notificacao_email(
            gm_s,
            "diegolopesdln@fab.mil.br, sdap.dirad@fab.mil.br",
            f"📊 Relatório Robô Padronizar - {datetime.now().strftime('%d/%m/%Y')}",
            corpo_html
        )

        print(f"\n✅ [OPERAÇÃO FINALIZADA] Relatório enviado com sucesso.")

    except Exception as e:
        print(f"❌ [ERRO CRÍTICO]: {e}")

if __name__ == "__main__":
    executar_missao_completa()
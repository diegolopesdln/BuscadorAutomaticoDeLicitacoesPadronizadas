import time
import buscador_pncp
import auditor_inteligente
from datetime import datetime


def executar_missao_completa():
    start_time = time.time()
    print(f"🚀 [SISTEMA VIGILANTE] Iniciando operação em {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}")

    # Inicializamos o resumo com uma mensagem padrão de "sem novidades"
    resumo_corpo = "📭 Nenhuma nova licitação relevante encontrada no PNCP hoje."

    try:
        # 1. Autenticação de Sistemas
        print("🔐 Autenticando serviços Google...")
        dr_s, dc_s, gm_s = auditor_inteligente.autenticar_servicos()

        # 2. Varredura e Captura no PNCP
        novas_pastas_ids = buscador_pncp.executar_busca_diaria()

        # Ajuste lógico: Só entra na análise se houver pastas, mas NÃO dá 'return' se estiver vazio
        if novas_pastas_ids:
            print(f"📂 {len(novas_pastas_ids)} novos processos capturados. Iniciando auditoria...")

            # 3. Preparação do "Cérebro"
            manual_ref = auditor_inteligente.obter_manual_local_gemini()

            if manual_ref:
                # 4. Auditoria Técnica
                auditor_inteligente.auditar_pastas_especificas(dr_s, dc_s, manual_ref, novas_pastas_ids)

                resumo_corpo = f"✅ Sucesso! {len(novas_pastas_ids)} novas Notas Técnicas foram geradas e arquivadas no Drive."
            else:
                resumo_corpo = "⚠️ Atenção: Processos foram encontrados, mas o Manual de Padronização falhou no carregamento."

        # 5. Envio do E-mail (Agora fora de qualquer bloco de 'if' ou 'return')
        duration = (time.time() - start_time) / 60

        resumo_missao = f"""
        Relatório de Rodagem - Ferramenta de Busca de Licitações Padronizadas
        Data: {datetime.now().strftime('%d/%m/%Y %H:%M')}

        Status: {resumo_corpo}
        Tempo de execução: {duration:.2f} minutos.

        O sistema permanece em monitoramento constante.
        """

        auditor_inteligente.enviar_notificacao_email(
            gm_s,
            "diegolopesdln@fab.mil.br, sdap.dirad@fab.mil.br",
            "🚀 Status do Scanner Diário - PNCP",
            resumo_missao
        )

        print(f"\n✅ [MISSÃO CONCLUÍDA] Notificação enviada com sucesso.")

    except Exception as e:
        print(f"❌ [ERRO CRÍTICO]: {e}")


if __name__ == "__main__":
    executar_missao_completa()
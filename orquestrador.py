import time
import buscador_pncp
import auditor_inteligente
from datetime import datetime


def executar_missao_completa():
    start_time = time.time()
    print(f"🚀 [SISTEMA VIGILANTE] Iniciando operação em {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}")

    try:
        # 1. Autenticação de Sistemas
        print("🔐 Autenticando serviços Google...")
        dr_s, dc_s = auditor_inteligente.autenticar_servicos()

        # 2. Varredura e Captura no PNCP
        # Esta função já cuida de ignorar o que já foi baixado
        novas_pastas_ids = buscador_pncp.executar_busca_diaria()

        if not novas_pastas_ids:
            print("📭 Nenhuma nova licitação relevante encontrada no PNCP hoje.")
            return

        print(f"📂 {len(novas_pastas_ids)} novos processos capturados e organizados no Drive.")

        # 3. Preparação do "Cérebro" (Carregamento do Manual Local)
        print("🧠 Iniciando análise de conformidade via Gemini IA...")

        # INTERVENÇÃO CIRÚRGICA: Carrega o manual direto da sua pasta local
        manual_ref = auditor_inteligente.obter_manual_local_gemini()

        if not manual_ref:
            print("⚠️ Operação abortada: Manual de Padronização local não encontrado ou falhou no upload.")
            return

        # 4. Auditoria Técnica e Geração de Pareceres
        auditor_inteligente.auditar_pastas_especificas(dr_s, dc_s, manual_ref, novas_pastas_ids)

        # 5. Relatório de Finalização
        duration = (time.time() - start_time) / 60
        print(f"\n✅ [MISSÃO CONCLUÍDA] Operação finalizada com sucesso em {duration:.2f} minutos.")
        print(f"📄 Os pareceres de conformidade já estão disponíveis nas respectivas pastas no Drive.")

    except Exception as e:
        print(f"❌ [ERRO CRÍTICO] A operação foi interrompida: {e}")


if __name__ == "__main__":
    executar_missao_completa()
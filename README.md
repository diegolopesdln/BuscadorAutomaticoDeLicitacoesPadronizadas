🛰️ Monitor de Padronização PNCP - DIRAD/SDAP
Ferramenta de Auditoria e Busca Automatizada de Artefatos de Licitação

Este projeto visa automatizar a captura de artefatos (Editais, TRs, ETPs) publicados no Portal Nacional de Contratações Públicas (PNCP) por organizações militares do Comando da Aeronáutica (COMAER). O foco central é monitorar o cumprimento do Manual de Padronização, garantindo que as aquisições de objetos padronizados estejam em conformidade com as normas vigentes.

🚀 Principais Funcionalidades
Busca em todas UASGs do COMAER: Monitoramento simultâneo de todas Unidades Administrativas Executoras do COMAER .

Filtro Inteligente de Objetos: Identificação automática de licitações cujo o objeto foi padronizado pelo SISADM (ex: Climatização, Limpeza, Manutenção Predial) com exclusão de "ruídos" (materiais de expediente, etc.).

Detecção Automática de Formatos: Inteligência binária para identificar e renomear arquivos PDF e pacotes ZIP, evitando arquivos corrompidos.

Integração com Google Drive: Upload automatizado para o Drive da seção, permitindo o acesso compartilhado da equipe via navegador.

Compliance e Auditoria: Facilita a comparação imediata entre o artefato baixado e os modelos do Manual de Padronização da DIRAD.

🛠️ Tecnologias Utilizadas
Python: Linguagem base para o motor de automação.

Requests: Integração com a API REST do PNCP.

Google Drive API (v3): Sincronização em nuvem via protocolo OAuth2.

Unicodedata: Normalização de strings para filtragem robusta de termos.

📋 Pré-requisitos para a Equipe
Possuir o arquivo credentials.json (gerado no Google Cloud Console da seção).

Configurar o ID da pasta de destino no Google Drive.

Instalar as dependências via terminal:
pip install google-api-python-client google-auth-httplib2 google-auth-oauthlib requests

🔐 Segurança e Privacidade
Este repositório não armazena chaves de acesso ou arquivos de credenciais. Todo o controle de segurança é feito via .gitignore, garantindo que informações sensíveis como credentials.json e token.json permaneçam apenas no ambiente local da seção.

Status do Projeto: 🟢 Em desenvolvimento (Funcional)

Setor Responsável: AP1-3 - SDAP - DIRAD

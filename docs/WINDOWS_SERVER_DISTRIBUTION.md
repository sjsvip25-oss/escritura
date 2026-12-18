# Distribuição Windows — Escritura Inteligente Server

## Objetivo

Entregar um aplicativo Windows que inicia e supervisiona o servidor FastAPI já existente. A interface do produto continua sendo a interface web atual, aberta no navegador padrão em `http://127.0.0.1:8765/`.

Este pacote não incorpora uma segunda interface de escrituração, não substitui o FastAPI e não altera os fluxos contábeis.

## Componentes

- `desktop_server.py`: gerenciador gráfico simples em Tkinter; inicia, acompanha e solicita o encerramento gracioso do backend.
- `run_phase2.py`: continua responsável pelo preflight, backup, lock exclusivo, importação da aplicação, scheduler e servidor Uvicorn. O modo supervisionado apenas adiciona um sinal cooperativo de encerramento.
- `packaging/EscrituraServer.spec`: build PyInstaller em modo onedir, incluindo recursos estáticos e dependências Python.
- `packaging/EscrituraServer.iss`: instalador Inno Setup; instalação e desinstalação não apagam a pasta de dados.
- `.github/workflows/windows-server-build.yml`: build e testes em runner Windows x64.

## Persistência

O gerenciador define `ESCRITURA_DATA` e `ESCRITURA_DOCUMENTS` fora da pasta instalada. Por padrão, os dados novos ficam em:

`%LOCALAPPDATA%\SONE\EscrituraInteligente\dados`

Se detectar uma base legada em uma pasta `dados` ao lado do executável, ela continua sendo utilizada para evitar a criação silenciosa de uma base vazia. Essa detecção não move nem copia dados. Antes de atualizar uma instalação portátil antiga, faça e verifique um backup e confirme o caminho efetivo da base.

Backups continuam no caminho definido pelo mecanismo existente (`%USERPROFILE%\EscrituraInteligenteBackups`, salvo configuração diferente).

## Segurança e limites desta etapa

- O servidor permanece vinculado a `127.0.0.1`; acesso pela rede não é ativado pelo gerenciador.
- O encerramento é cooperativo: o gerenciador solicita parada e aguarda o backend. Não mata o processo à força se ele não confirmar o encerramento.
- O servidor mantém o lock e o preflight oficiais existentes.
- O instalador não remove dados ao desinstalar.
- O build onedir evita a extração monolítica de um executável onefile e facilita o diagnóstico de dependências nativas.

## Limites conhecidos antes de distribuição

1. A automação de build ainda precisa passar no runner Windows e em instalação limpa, sem Python instalado.
2. O OCR depende do executável Tesseract além do pacote Python `pytesseract`. A configuração/redistribuição do binário e dos dados de idioma deve ser validada separadamente; este build não declara o OCR autossuficiente.
3. A versão atual da dependência está documentada como testada em Python 3.13, mas a instalação Windows da distribuição original ainda não estava homologada. O workflow valida essa combinação, mas o resultado precisa ser observado.
4. Ainda é necessário testar instalação, primeira inicialização, migração de uma base existente, backup, encerramento e atualização sobre uma cópia representativa dos dados.
5. Não há nesta etapa ícone de bandeja, inicialização automática com o Windows, acesso LAN, atualização automática ou assinatura digital.

## Critério de aceite para o primeiro instalador

- Instalar em Windows x64 limpo sem Python.
- Iniciar o gerenciador sem abrir terminal.
- Iniciar o backend e abrir o navegador após o servidor ficar pronto.
- Fazer login e executar um fluxo representativo sem alterar regras de negócio.
- Encerrar pelo gerenciador e confirmar liberação do lock.
- Reiniciar e confirmar persistência de banco, documentos e configurações.
- Instalar uma atualização e confirmar que a pasta de dados permanece intacta.
- Desinstalar e confirmar que os dados continuam preservados.

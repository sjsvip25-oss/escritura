# Escritura Inteligente — Focus Scroll revisado

Versão funcional **2.0.0-rc.5**, esquema 20. Consulte o [relatório da revisão técnica](docs/Relatorio_Focus_Scroll.md) para medições, testes, inventário e limites da homologação.

## Iniciar e atualizar

- Encerre o servidor, faça backup verificado dos dados, documentos e chaves externas antes de atualizar. Extraia o pacote em pasta separada; não sobrescreva dados de produção.
- Windows: execute `INICIAR_WINDOWS.bat`. A primeira instalação necessita das dependências descritas nos arquivos `requirements*.txt` e pode precisar de internet.
- Linux/macOS: em um ambiente Python compatível, instale `requirements.txt` e execute `python run_phase2.py` (veja os guias abaixo).
- Acesso local padrão: http://127.0.0.1:8765. Preserve as credenciais existentes; em instalação nova, siga as instruções do inicializador.
- Antes de utilizar em produção, homologue em uma cópia representativa. O pacote continua sendo candidato à homologação.

## Documentação útil

- [Instalação, atualização e rollback (base R1)](docs/R1_INSTALACAO.md)
- [Evolução contábil e atualização R5](docs/R5_EVOLUCAO_CONTABIL.md)
- [Segurança e autenticação](docs/R2_SEGURANCA.md)
- [Processamento e recuperação](docs/R3_PROCESSAMENTO.md)
- [Produtividade e fechamento](docs/R4_PRODUTIVIDADE.md)
- [Configuração OCR](docs/OCR_RUNTIME_SETUP.md)
- [Desenvolvimento local](docs/PHASE_2_LOCAL_RUNBOOK.md) e [recuperação por IA](docs/PHASE_3_AI_RECOVERY_RUNBOOK.md)
- [Arquitetura e contratos](docs/R1_ARQUITETURA.md)
- [Central de ajuda operacional](Escritura_Inteligente/static/help-r1.html)

## Histórico consolidado

- [Histórico e versões](docs/HISTORICO_E_VERSOES.md) — changelog, notas de releases, instruções antigas e README original.
- [Relatórios e validações](docs/RELATORIOS_E_VALIDACOES.md) — testes, auditorias, inventários e relatórios históricos.
- [Roadmap e planejamento](docs/ROADMAP_E_PLANEJAMENTO.md) — planos de produto e suas revisões.
- [Notas da versão Focus Premium Refinado](docs/HISTORICO_E_VERSOES.md#orig-leia-me-focus-premium-refinado-md).

O manifesto SHA-256 cobre os arquivos desta distribuição, exceto o próprio manifesto.

# Status v0.2.0

- v0.1 preservada no pacote original. v0.2 é fundação funcional experimental, não v1.0.
- Implementado: skill com política inspirada em Ponytail, perfis por instrução, recuperação de linhas, preview existente, busca lexical Git e AST Python sob demanda, leitura de eventos de uso, análise A/B offline, manifesto/marketplace local, instalador standalone e hook observacional opt-in.
- Verificado: testes unitários e integração local com Git e sistema de arquivos, fixtures de eventos e hook simulado. Consulte TEST_RESULTS.txt. Python 3.13/Linux. Sem Codex instalado, sem Windows, sem conta ou execução de modelo. Nenhuma medição de franquia. Nenhum teste de MCP ou carregamento de plugin real.
- Roteamento, Cache Guard, Effort Advisor, Loop Guard e Quality Guard são instruções de skill, não imposições técnicas. Não há compactação real, interceptação, indexação persistente, LSP próprio, MCP próprio, grafo próprio ou troca automática de esforço. Busca lexical linear, não semantic search.
- Próxima etapa v0.2.1: instalação Windows e smoke test de skill/plugin/hook. Verificar Python no PATH, versão Codex, marketplace, ativação e hook trust, codex exec --json, status real. Não ativar hooks para baseline. Validar retenção e privacidade.
- v0.3: benchmark busca nativa vs busca lexical vs Serena em C#/Unity, Python e JS; integrar indexação incremental apenas se necessária. Medir I/O, memória, contexto e qualidade.
- v0.4: roteamento por evidência; comparar RTK/Context Mode/Graphify separadamente, sem empilhar.
- v0.5: experimento de prefixo/cache e recuperação; preferir mecanismos nativos, sem proxy de conta.
- v0.6: recomendação de esforço avaliada em experimento separado; nunca reduzir automaticamente.
- v1.0: somente após evidência real de custo/franquia por tarefa resolvida e revisão de segurança/qualidade, com versões fixadas e rollback.

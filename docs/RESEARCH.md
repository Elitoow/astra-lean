# Pesquisa de continuidade — 14/12/2026

## Fontes oficiais e decisões
- https://help.openai.com/en/articles/20001275-chatgpt-work-and-codex — confirma ~3× uso incluído do 6.3 versus 6.2 Astra em Plus/Pro e Business elegível, Standard; créditos comprados têm mesmo custo por token nos dois modelos. O número de tarefas depende do trabalho. Login ChatGPT usa plano; API key usa API. Não foi confirmada garantia contratual permanente (a declaração de Thibault apareceu em republicações, não na postagem primária).
- https://developers.openai.com/api/docs/models/gpt-6.3-astra — Standard contexto curto: entrada $8, cache lido $0,40, saída $40, por milhão; cache write $10/30 min ou $20/12 h; >272k tokens de entrada aplica tarifas long-context à solicitação inteira: $16/$0,80/$60 e gravações $20/$40. Fast API 2×; não confundir com promoções de uso do plano. Esforços fixos low/medium/high/xhigh/max; persistent é outro modo. A escolha efetiva fica no cliente.
- https://developers.openai.com/plugins/build/plugins — manifesto portátil root plugin.json, pasta skills, marketplace local, hook opcional em hooks/hooks.json com PLUGIN_ROOT e PLUGIN_DATA; confiança explícita. https://learn.chatgpt.com/docs/hooks — PostToolUse tem cobertura limitada por caminho; não assumir substituição de resultado nem interceptação universal. Hook observacional somente. https://learn.chatgpt.com/docs/non-interactive-mode — eventos JSONL e turn.completed. https://learn.chatgpt.com/docs/config-file/config-advanced — métricas nativas; não ligamos exportação. https://developers.openai.com/plugins/concepts/skills — estrutura de skill.
- https://artificialanalysis.ai/models/gpt-6-3-astra — pontuações publicadas low 43, medium 57, high 61, xhigh 62, max 64, persistent 63; índice agregado, não porcentagem de inteligência ou taxa de resolução no projeto. https://llm-frontier.catalystneuro.com/models/gpt-6-3-astra-max/ confirma em fonte secundária $1,95 High e $6,13 Max por tarefa AA. Não importar esses custos como franquia. Tabela Terminal-Bench e demais custos do histórico não integralmente revalidados.
- https://wokey.ai/coding-plan-comparison — atualização 14/12/2026: confirma valores históricos de múltiplos Claude Pro 44×, Max 34×, Ultra 43×, Codex Plus 30×, Pro $200 20×; estimativas de valor API, dependentes da amostra. https://codingplans.app/ (dados exibidos 08/10/2026), https://limithit.com/api-value, https://planlimits.dev/subsidies e https://devforth.io/insights/codex-vs-claude-code/ consultados, sem usar números na lógica. https://www.anthropic.com/pricing consultado; comparação completa de todos os modelos do histórico não necessária para execução e não integralmente validada.

## Repositórios e licenças observadas
Nenhum código de terceiros foi copiado, instalado ou executado. Licenças referem-se ao estado visível do repositório, não a versões fixadas; antes de incorporar código, fixar commit e revisar LICENSE/NOTICE e dependências.

| Projeto | Licença observada | Decisão |
|---|---|---|
| https://github.com/DietrichGebert/ponytail | MIT | Princípios próprios de simplicidade/reuso, sem regras rígidas de tamanho |
| https://github.com/JuliusBrussee/caveman | Apache-2.0 atual, MIT histórico | Concisão apenas de comunicação; sem proxy |
| https://github.com/rtk-ai/rtk | CLI Apache-2.0, engine BUSL-1.1 com concessão para uso na CLI | Usar separadamente se já instalado; não incorporar engine |
| https://github.com/mksglu/context-mode | Elastic License 2.0 | Inspiração recuperação progressiva; uso opcional separado |
| https://github.com/oraios/serena | LICENSE existe; termos exatos não confirmados nesta inspeção | LSP/MCP externo opcional; sem redistribuição |
| https://github.com/headroomlabs-ai/headroom | Apache-2.0 | Proxy não ativado; recuperação local sem reescrever histórico |
| https://github.com/Graphify-Labs/graphify | Apache-2.0 e MIT exibidos; link safishamsi redireciona | Opcional para arquitetura; não duplicar grafo |
| https://github.com/HelloWorld668/codex-token-optimizer | MIT | Referência de combinação, não incorporar |
| https://github.com/T-Celor/token-optimizer | LICENSE existe, termos exatos não confirmados | Referência de roteamento; alegações de economia não adotadas |

## Evidência empírica
- https://kontext.security/blog/token-saving-tools-benchmark — testes com 22 tickets, cinco repetições por configuração e testes de sessões longas; resultados dependem de modelo, ferramenta, custo por categoria e cache. Não reproduzimos os números exatos do estudo de 21/11 no histórico; não usar como calibração Astra 6.3.
- https://github.com/Tura-AI/benchmark/blob/main/doc/blog-token-saving-plugins.md — 140 runs no conjunto maior, mas poucos runs na comparação de plugins. Não é evidência de 140 runs por configuração nem de ganho causal.
- https://github.com/daseinlabs/code-compression-bench — resultados de custo variam por ferramenta, harness e condições. Não extrapolar.
- https://github.com/vagkaratzas/token-saviour — projeto adjacente que roteia ferramentas; benchmark de redução de tokens não mede necessariamente franquia ou tarefa resolvida.

Conclusão: validar separadamente skill, preview, busca, hook e cada integração. Não somar porcentagens; não prometer 70% ou 20–30%. Não converter preço API para franquia sem medida direta.

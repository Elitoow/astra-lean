# Piloto 02 — tarefas de aproximadamente três minutos (protocolo, não executável)

Não iniciar agora. O primeiro piloto foi suspenso no orçamento preventivo de 1 p.p. semanal; BENCH-03 permanece pendente com a v0.6.0 corrigida. Concluir esse par somente após autorização e novo orçamento, ou registrar formalmente o piloto 01 como interrompido. Nunca substituir a v0.6 pela 0.7 em apenas um braço.

## Desenho
- Modelo GPT-6.3 Astra Médio em ambos os braços. A: sem plugins. B: somente Astra Lean 0.7.0, perfil Balanced, rota explicitamente registrada. Fresh chat, cópias byte a byte idênticas, mesmos arquivos, ferramentas, permissões, critérios e instrução de missão. Única diferença intencional: plugin/rota; não comparar Bypass com Selective como se fossem iguais. Congelar versão e hashes. Alternar ordem A/B por tarefa para reduzir viés, registrar cache e agentes concorrentes. Não pedir ao modelo para medir o próprio consumo.
- Preparar fixtures independentes com avaliador externo e resultados de referência antes de qualquer execução. Duração de aproximadamente 2–4 minutos é alvo de desenho, não limite de desempenho nem garantia. Não adicionar trabalho artificial para prolongar a tarefa. Se acabar cedo, registrar e não repetir.
- Iniciar uma única dupla por vez, preferencialmente P02-02 (vantagem operacional plausível). Orçamento inicial proposto 0,5–1 p.p. da franquia semanal, sujeito a autorização explícita. Registrar snapshots antes/depois; se faltarem, estiverem desatualizados ou houver queda no orçamento, não iniciar outro agente. Quota compartilhada/arredondada não atribui causalidade e não é teto rígido. Nenhum benchmark automático, API paga ou concorrência intencional. Não encerrar uma tarefa correta só para melhorar a medição.

## Tarefas a preparar posteriormente
| ID | Missão | Fixture proposta e avaliação | Rota B |
|---|---|---|---|
| P02-01 | Corrigir bug cross-module de telemetria de carro | 5–8 módulos, timestamps irregulares, unidade de velocidade e reset de sessão; testes de regressão, limites, dados inválidos e contratos protegidos | Bypass (controle de overhead) |
| P02-02 | Diagnosticar falha de build Unity simulada | 15–30 mil linhas, avisos repetidos, falhas encadeadas, causa real e falsos positivos; entregar evidências com linhas, causa e correção mínima; avaliador e revisão humana | Log existente (Selective) |
| P02-03 | Implementar funcionalidade de mapa/World Creator | Pequeno pacote de 8–12 módulos, validação de segmento de estrada, persistência e compatibilidade com formato anterior; testes de integração e regressão | Bypass ou Focus, predefinido antes de ver resultados, conforme a fixture |
| P02-04 (opcional) | Investigar falha em teste de integração com saída extensa | Comando local de teste não interativo e não sensível, código de saída real, log original privado e diagnóstico verificado | Capture (Selective) |

Os fixtures e avaliadores acima ainda não foram construídos. Criá-los offline antes da rodada; não usar projeto de produção nem segredos. Validar avaliador em implementação incorreta e válida. Para log, comparar também native search (rg/Select-String) versus preview offline sem inferência para identificar se há vantagem real.

## Medidas e aceitação
- Gate de qualidade por par: testes externos, integridade de arquivos, critérios funcionais e revisão de riscos; se um requisito crítico falhar, não classificar economia como vitória. Contabilizar todos os custos das tentativas, inclusive falhas. Não exigir mesmo número de testes próprios.
- Medir total reportado, entrada nova/cache/cache-write, saída (raciocínio como subconjunto), número de respostas, chamadas, bytes associados às respostas, tempo, perfil/rota, uso efetivo do script e snapshots de quota. Comparar cada par e agregados, sem transformar bytes ou cache hit em economia de franquia. Um par é observação descritiva, não efeito causal comprovado. Se a rota Selective não utilizar a ferramenta, registrar não adesão; não repetir para favorecer o Lean.
- Piloto 01 observado: original 239132 tokens, Lean 267954 (+12,0528%); entrada nova 16627 vs 19542 (+17,5329%); ambos 9/9. Não misturar esses resultados com a nova versão. Guardar dados negativos.

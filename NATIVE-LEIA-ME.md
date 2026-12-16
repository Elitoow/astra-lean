# P09.1 candidate — no installation yet

Preserve the active 0.8.0 and its rollback. Qualify the new companion from its extracted folder first. The following instructions are preserved historical 0.8 documentation; do not execute them as part of P09.1. See `docs/RELEASE_V090.md`.

# Astra Lean 0.8.0 — Zero Waste Engine

## Atualizar a instalação existente no Windows

A v0.4.0 foi instalada no Codex Desktop 26.1209.5187.0, CLI embarcado 0.177.4, com Studio global, Band de conversa e descoberta de sessões validados pelo usuário. Use o mesmo marketplace `astra-lean-personal` e ID `astra-lean@astra-lean-personal`.

1. Extraia a distribuição em pasta nova. Preserve o ZIP e a origem instalada 0.7.0. Faça backup da pasta `~/.agents/plugins/astra-lean`, do marketplace pessoal e de `~/.codex/config.toml` antes de alterar.
2. Esta pasta Alpha limpa não inclui o diretório `tests`: parte da suíte de qualificação depende de fixtures e avaliadores privados que não são distribuídos. Não execute a suíte histórica aqui. Resultados existentes e fontes das fixtures permanecem no relatório/evidências locais da P09.7. Os três cenários UI foram executados localmente; ainda exigem reprodução independente antes de publicação.
3. Use o CLI embarcado já identificado para atualizar apenas o plugin existente. Confira `plugin --help`; preserve marketplace, configurações e credenciais. Atualize a origem pessoal com `plugins/astra-lean` desta distribuição e use o mecanismo oficial de instalação/atualização. Não altere manualmente cache nem binários, não force remoção de arquivos em uso. Confirme uma única entrada 0.8.0 e compare hashes da origem e do cache novo.
4. Reinicie completamente o Codex. Em uma conversa, abra painel superior direito → Nova aba → seção Abrir → menu de opções → Astra Lean Band (o mesmo caminho já usado com sucesso na 0.4.0). Não invoque o agente para abrir.
5. O Band tenta `astra_current` automaticamente, sem listar todas as sessões. Se `threadId` válido vier em `params._meta` da chamada MCP, busca o rollout exato e verifica o `session_meta.payload.id`. Exibe título/ID curto, contadores e atualização de 10 s. Confira com o arquivo real e a conversa aberta. Teste duas conversas com consumos diferentes. Não aceite a versão como automática se o host não enviar o ID.
6. Se o host não enviar o ID, o Band exibe aviso e abre as opções manuais. Clique Buscar sessões e selecione uma. O botão Conversa atual permite nova tentativa. Sem arquivo correspondente, a atualização aguarda o arquivo exato; nunca seleciona outro pela data. Ao vivo pode ser pausado.
7. Abra Studio global pelo Win+R: `codex://plugins/astra-lean@astra-lean-personal/app/astra_studio`. Teste perfil compartilhado, sessão manual independente e valores coerentes. O botão Studio no Band copia esse link (ou disponibiliza para seleção), sem navegar automaticamente.
8. No Studio, selecione 7 dias e clique Analisar / continuar índice. Confira cobertura e pelo menos uma resposta única comparando com uma amostra local autorizada de `token_usage_record`; se não houver registros, a UI deve mostrar indisponível. Teste os períodos Hoje e 30 dias. Não use snapshots cumulativos para validar a soma de respostas individuais.
9. Se houver falha, preserve o monitor web `ABRIR-STUDIO.bat`. Para rollback, restaure a origem 0.7.0 validada e use CLI oficial para reinstalá-la. Não registre uma segunda instância do plugin/MCP/skill.

## Zero Waste — qualificação adicional
- NÃO instale antes de congelar a referência 0.7 e concluir a auditoria/repetição autorizada. Preserve a origem instalada e o controlador Windows corrigido.
- No Band e Studio, com Balanced, escolha Rotina, cole uma missão de teste (sem enviar) e confirme igualdade exata do texto copiado. Escolha Log e confirme a inclusão de `$astra-lean` e somente a orientação de log. Selecione Off e confirme Bypass; repita com Economy e Unrestricted. A mudança de perfil não dispara tarefas.
- O roteador não atua sobre texto digitado diretamente no compositor. Não classifica automaticamente a complexidade, não lê o arquivo da missão, não consulta modelo. Não há promessa de overhead zero: a descoberta do plugin e o carregamento explícito podem ter custo. O perfil em outra aba é atualizado conforme as leituras já existentes.
- Confirme regressão Windows do índice, cobertura real e dados consistentes em leituras consecutivas. A primeira leitura pode reconstruir entradas antigas.
- Piloto 02 CLI concluído; o Piloto 03 é separado. Veja `docs/RELEASE_V080.md`.

## Limites e privacidade
- Integração nativa 0.4.0 e identificação automática 0.4.1 comprovadas por capturas do usuário; a 0.5.0 foi validada visualmente no Studio; a 0.6.0 foi validada visualmente; a 0.8.0 exige smoke test no host real. A documentação/código atual do Codex informa `threadId` reservado para host MCP, mas isso não garante sua presença em cada chamada da versão desktop instalada.
- Não envia `threadId` como argumento do frontend; usa exclusivamente metadado da chamada atual. Sem ID confiável, não faz descoberta automática. Não usa "última sessão" como aproximação. Procura nomes exatos em diretórios datados (limite 4000), valida o ID do cabeçalho, recusa symlinks, caminhos fora da raiz e ambiguidades na resolução inicial; revalida o arquivo em cada leitura. Não consulta mensagens, credenciais ou bancos internos.
- O índice `session_index.jsonl` pode fornecer título estruturado (apenas da conversa exata; limitado aos 2 MiB finais e 120 caracteres imprimíveis; títulos longos são omitidos). Caso não exista, usa nome do projeto e sufixo. O título pode conter dados pessoais inseridos pelo usuário ou gerados pelo host, e é mostrado apenas no painel app-only.
- Snapshots cumulativos locais, limites podem faltar ou estar desatualizados. Não são custo faturado. Não somar cache/raciocínio novamente. Perfil aplicado apenas ao roteador local; a invocação explícita é independente e nenhuma tarefa em curso é modificada.
- Não modifica modelo, esforço, credenciais, hooks, binários nem faz chamadas pagas. Atualização do Band usa MCP local; não solicita inferência. Host controla largura/posição da aba; não há injeção no compositor. Na ausência de host, seleção manual no web.

Fontes: https://github.com/openai/codex/blob/main/codex-rs/app-server/README.md ; https://github.com/openai/codex/blob/main/codex-rs/rollout/src/session_index.rs ; https://github.com/openai/mcp-extensions/blob/main/docs/spec.md ; https://developers.openai.com/plugins/build/plugins

## Validação do índice e rollback de dados locais
- Abra Studio, selecione 30 dias e clique Analisar / continuar índice. Anote arquivos completos, consultados, reutilizados, MiB de rollouts lidos e flags. Repita até obter cobertura estável ou constatar limitação explícita. Não compare totais entre coberturas diferentes como economia.
- Para uma amostra de arquivos inalterados, confirme que a segunda leitura reutiliza dados sem reler os rollouts, e que o agregado é idêntico à análise sem índice quando a cobertura e o período coincidem. O banco SQLite ainda é lido, não há promessa de zero I/O total.
- Arquivos modificados (inclusive append) são reconstruídos; snapshots inalterados parcialmente lidos podem ser retomados. Limites de leitura por chamada e por arquivo continuam aplicados. Um arquivo em constante crescimento pode permanecer parcial. O índice é consultado sob demanda, não existe varredura em background.
- O banco local é `~/.astra-lean/ledger-v1.sqlite3` (ou `ASTRA_LEAN_HOME`). Contém dados estruturados potencialmente sensíveis, mas não conteúdo bruto. Dados de arquivos removidos podem permanecer no banco até exclusão manual, embora não entrem em relatórios sem o arquivo de origem. Para limpar, feche Codex/Studio e remova somente esse banco e seus eventuais arquivos `-journal`, `-wal`, `-shm`. Não remova o perfil ou rollouts. A versão anterior não depende do banco.
- A análise sem índice preserva o sinal de comandos repetidos da 0.5; no modo indexado, esse sinal é indisponível, não zero. Nenhum comando ou hash de comando é persistido.

# Release 0.4.0
Base: pacote original 0.3.1. O ajuste de symlink relatado na máquina Windows foi reimplementado: somente winerror 1314 resulta em skip. Nenhum arquivo da instalação real foi editado nesta entrega.

- Band compacto e Studio completo: entradas MCP thread e global distintas, recursos HTML separados, mesmo perfil e transporte app-only.
- Sem novas dependências. Fallback web original mantido; rota Band adicional.
- Identificadores estáveis, metadados de projeto reduzidos e validação de caminhos.
- Regressão: 36 testes anteriores (contratos atualizados para IDs estáveis e entradas separadas) + 5 novos, 41 PASS em Linux. JS syntax: Node --check passou para ambos.
- Smoke visual Playwright/Chromium: bloqueado por ERR_BLOCKED_BY_ADMINISTRATOR; não validado.
- Windows/Codex: 0.3.1 foi renderizada pelo usuário e listou sessões reais. 0.4.0 é candidata, não instalada/validada aqui. Não há evidência de suporte à posição acima do compositor. Seleção da sessão permanece manual. Monitoramento global e benchmarks continuam etapas futuras.

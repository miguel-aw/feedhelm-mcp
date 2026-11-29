# Mover uma instalação existente para os nomes do feedhelm

Esta ferramenta se chamava `instagram-mcp`. Antes do primeiro lançamento público ela foi renomeada para **feedhelm**, para ficar longe da marca Instagram. Se você instalou uma cópia antiga com os nomes antigos, esta página mostra como mover tudo à mão. Nada aqui é automático: a versão nova não lê as pastas antigas, a entrada antiga do chaveiro nem o ajudante antigo.

Se você nunca instalou a versão antiga, não precisa desta página.

## Nomes antigos e novos

| O quê | Antigo | Novo |
|---|---|---|
| Pacote (wheel) | `instagram_graph_mcp-0.1.0-py3-none-any.whl` | `feedhelm_mcp-0.1.0-py3-none-any.whl` |
| Comando | `instagram-mcp` | `feedhelm` |
| Pasta de configurações | `~/.config/instagram-mcp` | `~/.config/feedhelm` |
| Pasta de dados (logs, auditoria, fila) | `~/.local/state/instagram-mcp` | `~/.local/state/feedhelm` |
| Nomes das configurações no `.env` | `INSTAGRAM_MCP_*` | `FEEDHELM_*` |
| Serviço do chaveiro | `instagram-mcp` | `feedhelm` |
| Ajudante do macOS (LaunchAgent) | `local.instagram-mcp.runner` | `local.feedhelm.runner` |
| Nome do servidor no Claude | `instagram` | `feedhelm` |
| Guia do assistente (skill) | `instagram-connect` | `feedhelm-connect` |

Os nomes de permissão da Meta (`instagram_manage_comments` e outros) e a sua configuração `ig_user_id` não mudaram.

## Passos

Faça nesta ordem. Feche o Claude antes.

1. **Pare o ajudante antigo (só se você instalou).** Rode `instagram-mcp runner uninstall` com a versão antiga ou, se ela já sumiu, no Terminal:
   `launchctl bootout gui/$(id -u)/local.instagram-mcp.runner` e depois apague `~/Library/LaunchAgents/local.instagram-mcp.runner.plist`.
2. **Instale a versão nova** pelo PyPI (ou de um wheel que você mesmo gera), como no [guia de instalação](install.md). Ela traz o comando `feedhelm`.
3. **Mova as pastas.** No Terminal:
   `mv ~/.config/instagram-mcp ~/.config/feedhelm`
   `mv ~/.local/state/instagram-mcp ~/.local/state/feedhelm`
   Se você definiu `XDG_CONFIG_HOME` ou `XDG_STATE_HOME`, mova a pasta `instagram-mcp` que está dentro delas.
4. **Renomeie as configurações.** Abra `~/.config/feedhelm/.env` e troque todo `INSTAGRAM_MCP_` no começo de um nome por `FEEDHELM_`. Não cole segredos em outro lugar enquanto faz isso. O arquivo `config.toml` continua funcionando como está.
5. **Mova os segredos do chaveiro.** A entrada do chaveiro está presa ao nome antigo do serviço, então salve os valores de novo com o nome novo: rode `feedhelm credentials set token` (e `app_secret` e qualquer valor `s3_*` que você usou). Cole cada valor no campo oculto ou use `--from-clipboard`. Depois que `feedhelm verify` funcionar, apague as entradas antigas no app Acesso às Chaves (busque `instagram-mcp`) ou com `security delete-generic-password -s instagram-mcp -a access_token`. Nunca mostre um segredo com `security ... -w`.
6. **Reinstale o ajudante** (só se você usava agendamento): `feedhelm runner install`.
7. **Troque a entrada no Claude.** Remova o servidor antigo `instagram` (`claude mcp remove instagram --scope user`, ou apague o bloco `instagram` no arquivo de configuração do Claude Desktop) e adicione o novo pelo [guia de configuração do Claude](claude-config.md), com o nome `feedhelm`.
8. **Reinstale o guia do assistente**, se você usava: apague `~/.claude/skills/instagram-connect` e rode `feedhelm setup` de novo.
9. **Confira.** Rode `feedhelm doctor` e peça ao Claude: "Verifique minha conexão com o Instagram".

Se algo não funcionar, o `feedhelm doctor` diz o que falta. O registro de auditoria e a fila de agendados antigos são mantidos no passo 3, porque a pasta inteira é movida.

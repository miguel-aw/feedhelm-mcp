# Conectar ao Claude

> **Projeto não oficial. Sem vínculo, aprovação ou patrocínio da Meta Platforms, Inc.**

O servidor fala MCP por stdio, então qualquer app MCP consegue iniciá-lo. Esta página cobre o **Claude Code** e o **Claude Desktop**. Faça antes a configuração guiada (`feedhelm setup`), para o servidor achar suas credenciais.

## Por que os exemplos usam --from

**Por que `--from`?** O comando (`feedhelm`) e o pacote (`feedhelm-mcp`) têm nomes diferentes, então nunca rode o `uvx` sÃ³ com o nome `feedhelm`: ele pede ao PyPI um pacote chamado `feedhelm`, que não é este projeto e poderia ser código de outra pessoa. O nome do pacote deste projeto é `feedhelm-mcp`. Ele está no PyPI, então os exemplos abaixo funcionam como estão. Se você gerar o wheel por conta própria (veja o [guia de instalação](install.md)), troque `feedhelm-mcp` nos exemplos pelo caminho do arquivo em `dist/`, por exemplo `/CAMINHO/ABSOLUTO/PARA/dist/feedhelm_mcp-0.1.1-py3-none-any.whl`.

**Por que `--with keyring`?** O `uvx` roda o servidor num ambiente isolado sem o pacote `keyring`, então o token salvo no chaveiro do sistema ficaria invisível ("Ainda não há uma chave de acesso salva"). Mantenha `--with keyring` no comando (ou use o extra `keyring`).

**Arquivos do seu computador precisam do extra `s3`.** O comando simples acima basta para tudo que usa links públicos. Para publicar uma imagem, um carrossel ou um Reel a partir de um arquivo no seu computador (`publish_image_file`, `publish_carousel_file`, `publish_reel_file`, `publish_story_file`), o servidor também precisa do complemento opcional de upload e do seu próprio bucket de armazenamento (veja `feedhelm credentials`). Use `--from 'feedhelm-mcp[s3]'` no lugar de `--from feedhelm-mcp`, por exemplo `uvx --with keyring --from 'feedhelm-mcp[s3]' feedhelm serve`. Sem ele, o `feedhelm doctor` mostra um aviso sobre o armazenamento de mídia e a ferramenta responde que o complemento está faltando; nada é enviado.

## Ache o seu uvx

Os apps do Claude não usam o PATH do seu terminal, então informe o caminho completo. No macOS ou Linux rode `which uvx`; no Windows, `where uvx`. Abaixo, `/CAMINHO/ABSOLUTO/PARA/uvx` representa essa resposta.

## Claude Code

```bash
claude mcp add --scope user --transport stdio feedhelm -- /CAMINHO/ABSOLUTO/PARA/uvx --with keyring --from feedhelm-mcp feedhelm serve
```

O escopo de usuário mantém a configuração no seu computador, fora de qualquer pasta de projeto que você possa compartilhar.

## Claude Desktop

Abra o arquivo de configuração (crie-o se não existir), adicione o bloco, salve e feche totalmente e reabra o Claude Desktop:

- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- Linux: `~/.config/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "feedhelm": {
      "command": "/CAMINHO/ABSOLUTO/PARA/uvx",
      "args": ["--with", "keyring", "--from", "feedhelm-mcp", "feedhelm", "serve"]
    }
  }
}
```

Se o servidor não aparecer, veja os logs do Claude Desktop (macOS: `~/Library/Logs/Claude/`, Windows: `%APPDATA%\Claude\logs`). A configuração guiada (`feedhelm setup`) pode escrever essa entrada para você, guardando antes uma cópia de segurança do arquivo antigo.

## Mantenha segredos fora desses arquivos

**Nunca coloque sua chave de acesso nem o segredo do app em uma configuração do Claude.** Esses arquivos podem ser lidos por outros programas, e o assistente nunca deve ver sua chave. O servidor lê a chave sozinho, do chaveiro ou do arquivo `.env` privado, salva com `feedhelm credentials set token`. Depois de trocar a chave, feche e abra o app do Claude para o servidor reiniciar.

## Idioma

O Claude Desktop inicia o servidor sem as configurações de idioma do seu terminal. Para ter as mensagens em português do Brasil, defina `language = "pt-BR"` no `config.toml` ou adicione esta entrada, que não é secreta, ao lado de `args`:

```json
{
  "env": { "FEEDHELM_LANGUAGE": "pt-BR" }
}
```

## Próximo passo

Comece pedindo ao seu assistente algo inofensivo, como "mostre minha conta do Instagram". As ferramentas que alteram sua conta ficam desligadas até você ligá-las na configuração.

---

Instagram e Meta são marcas registradas da Meta Platforms, Inc.

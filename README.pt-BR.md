# feedhelm

[English](README.md)

Servidor MCP não oficial para contas profissionais do Instagram, usando a Instagram Graph API.

> **Projeto não oficial. Não é afiliado, endossado nem patrocinado pela Meta Platforms, Inc.**
> É uma ferramenta independente para o Instagram, feita por voluntários. Você responde pela sua conta e pelas regras da Meta.

## Situação

Em desenvolvimento, versão 0.3.0 (feita localmente e ainda não publicada; a 0.2.0 é a mais recente no PyPI), pacote `feedhelm-mcp` (veja o guia de instalação). Ele lê a sua conta e, depois que você ligar, publica, comenta, responde mensagens e agenda posts. Toda ferramenta que altera a sua conta vem desligada até você liberar. Uma parte já foi testada em uma conta real (leitura, publicar imagem e carrossel, publicar imagem, Reel e carrossel a partir de arquivos locais pelo seu próprio bucket, responder, ocultar e apagar comentários, agendar e o primeiro nível das respostas automáticas); o resto, como Reels, mensagens e métricas, foi feito e testado só contra uma Graph API simulada e está marcado [EXPERIMENTAL]. A [matriz de verificação](docs/VERIFIED.md) é o registro honesto do que foi testado ao vivo.

## O que ele faz

Um assistente de IA (Claude Code, Claude Desktop ou qualquer cliente MCP) consegue, pela Graph API do Instagram:

- ler sua conta, publicações, comentários, mensagens, cota de publicação e métricas;
- publicar uma imagem, um carrossel ou um Reel, e ler a publicação de volta para conferir a legenda e o selo de IA;
- responder, ocultar e apagar comentários, e responder uma mensagem direta dentro da janela de 24 horas;
- agendar posts com um pequeno ajudante no seu Mac (experimental).

O assistente **nunca vê a sua chave de acesso nem o segredo do app**: o servidor os lê sozinho, e eles são removidos de toda saída e de todo registro. Toda alteração fica em um registro local.

## Instalar

O pacote está no PyPI como `feedhelm-mcp`; com o uv instalado você o roda sem baixar nada à mão: `uvx --with keyring --from feedhelm-mcp feedhelm setup`. Se preferir, ainda dá para instalar a partir de uma cópia do código-fonte ou de um wheel que você mesmo gera. O [guia de instalação](docs/pt-BR/install.md) mostra todos os jeitos, passo a passo, para quem não programa. Você precisa do Python 3.12 ou mais novo, que a ferramenta chamada uv instala para você.

## Configuração guiada

`feedhelm setup` é um comando só para a conexão inteira. Rode no seu próprio terminal. Ele fala português ou inglês simples, pergunta antes de mudar qualquer coisa e nunca pede que você digite uma chave ou um segredo.

```bash
feedhelm setup
```

O que ele faz, em ordem:

1. Confere o seu computador e diz, em palavras simples, o que falta e o que fazer.
2. Pergunta o seu idioma (os dois idiomas aparecem juntos) e guarda a resposta.
3. Conecta esta ferramenta ao Claude Code e ao Claude Desktop (antes, guarda uma cópia de segurança do arquivo de configurações do Desktop) e instala o guia `feedhelm-connect` em `<home>/.claude/skills/`.
4. Pergunta quais permissões de escrita liberar (nenhuma por padrão) e como a aprovação deve funcionar (`auto` ou `confirm`). A escolha fica guardada, e você pode mudar rodando o setup de novo. Veja o modelo de segurança abaixo antes de escolher `auto`.
5. Confere se as suas duas chaves privadas estão salvas, sem ler os valores. Você as digita só no campo oculto, no seu próprio terminal: `feedhelm credentials set token` e `feedhelm credentials set app-secret`. Nunca cole as chaves em um chat.
6. Faz uma conferência da conexão e uma verificação geral, e mostra um resumo: o que funciona agora (por exemplo a conta `@<ig_handle>`), o que precisa da sua atenção, o que é experimental porque nunca foi testado em uma conta real e o seu próximo passo.

Opções:

- `--lang en` ou `--lang pt-BR`: escolhe o idioma e pula a pergunta.
- `--dry-run`: um ensaio. Não muda nada e não envia nada à Meta.
- `--yes-defaults`: não pergunta; usa as respostas salvas ou as padrão.
- `--print-bundle`: mostra o guia em um arquivo só para colar numa conversa com o Claude (o mesmo texto de `docs/bundle/feedhelm-connect-bundle.md`); com `--output <arquivo>` ele é salvo em vez de mostrado.

As telas da Meta, do Instagram e do Facebook são percorridas pelo guia `feedhelm-connect`, com o Claude no Chrome. Ele para e espera sempre que precisa de login, senha, código 2FA ou CAPTCHA: você mesmo digita, e ele nunca digita nem lê esses dados.

Se a Meta pausar a sua conta de desenvolvedor (o erro aparece como código 200, subcódigo 5258005), o setup para na hora, de propósito. Abra a página que a Meta indicar, escolha "Confirmar conta", espere alguns minutos e rode o setup de novo mais tarde. Não repita o comando enquanto a pausa durar.

Códigos de saída: 0 tudo certo, 1 um problema ou uma parada (inclusive a pausa acima), 2 problema no arquivo de configurações, 3 precisa de algo seu.

## Verifique sua conexão

Estes comandos são para você, a pessoa. Rode-os na sua própria janela de terminal. Você não precisa saber programar: cada um explica o que encontrou em linguagem simples.

### 1. Salve sua chave de acesso e o segredo do app

```
feedhelm credentials set token
feedhelm credentials set app-secret
```

- Rode **na sua própria janela de terminal**. O comando se recusa a rodar em outros lugares (por exemplo, dentro da ferramenta de terminal de um assistente), para que o que você digita fique privado.
- Cole o valor e aperte Enter. **Nada aparece na tela enquanto você cola.** O valor nunca é mostrado de volta.
- Em vez de digitar, você pode copiar o valor na página da Meta você mesmo e rodar o mesmo comando com `--from-clipboard` (`feedhelm credentials set token --from-clipboard`). O valor é lido sem aparecer e a área de transferência é limpa logo depois de salvar. É também assim que um assistente pode ajudar sem ver o segredo: você clica em Copiar, ele roda o comando. Ensaie antes com `feedhelm credentials rehearse --write-page` (uma chave falsa, nada é salvo). Veja o [guia de configuração](docs/pt-BR/setup-guide.md).
- Ele é salvo no chaveiro do seu sistema, quando houver, ou em um arquivo `.env` privado (só você consegue ler). Use `--store file` ou `--store keychain` para escolher.
- Para trocar um valor (por exemplo, quando a chave expira), rode o mesmo comando de novo. Se um valor mais antigo em outro lugar ainda fosse usado, o comando avisa.

### 2. Veja se está funcionando

```
feedhelm verify
```

Mostra onde sua chave foi encontrada, se é válida, quando expira (ou que nunca expira), as permissões, o ID do app e o nome de usuário do Instagram. Se algo estiver errado, diz o que fazer em seguida.

### 3. Faça uma checagem completa

```
feedhelm doctor
```

Imprime uma lista. Cada linha começa com uma etiqueta:

- `[OK]` está tudo certo. `[INFO]` é só informação.
- `[ATENÇÃO]` funciona, mas precisa de atenção em breve (por exemplo, uma chave que expira em poucos dias).
- `[PROBLEMA]` precisa ser corrigido; uma linha "Como resolver" vem em seguida, em linguagem simples.
- `[PULADO]` não foi verificado, com o motivo.

Se a Meta tiver pausado sua conta de desenvolvedor, o doctor avisa e diz onde confirmar sua conta. **Espere e não rode os comandos de novo e de novo** enquanto houver uma pausa: isso pode deixá-la mais longa. Nessa situação o doctor deixa de perguntar qualquer coisa à Meta de propósito.

### Idioma

As mensagens seguem o idioma do seu computador (inglês ou português do Brasil). Para forçar um, use `--lang en` ou `--lang pt-BR`, ou defina `FEEDHELM_LANGUAGE`.

### Notas de segurança

- Sua chave é enviada à Meta somente no cabeçalho `Authorization`. A única exceção é a verificação de chave da própria Meta (`debug_token`): a Meta só a oferece com a chave como parâmetro. Esta ferramenta a usa apenas em `verify` e `doctor`, envia somente ao servidor da Meta configurado, por HTTPS, e nunca escreve esse endereço na saída nem nos logs.
- Nenhuma opção de linha de comando aceita chave ou segredo (iriam parar no histórico do seu terminal).
- Um assistente de IA conectado a este servidor nunca vê sua chave e não consegue rodar `credentials set`.

## Conectar ao Claude

O servidor fala MCP por stdio, então qualquer app MCP consegue iniciá-lo. Estes passos valem para o **Claude Code** e o **Claude Desktop**. Faça antes os passos de "Verifique sua conexão" acima, para o servidor achar sua chave.

**Por que os exemplos usam `--from`.** O comando (`feedhelm`) e o pacote (`feedhelm-mcp`) têm nomes diferentes, então nunca rode o `uvx` sÃ³ com o nome `feedhelm`: ele pede ao PyPI um pacote chamado `feedhelm`, que não é este projeto e poderia ser código de outra pessoa. O nome do pacote deste projeto é `feedhelm-mcp`. Ele está no PyPI, então os exemplos abaixo funcionam como estão. Se você gerar o wheel por conta própria (`uv build --wheel`), troque `feedhelm-mcp` nos exemplos pelo caminho do arquivo em `dist/` (por exemplo `/CAMINHO/ABSOLUTO/PARA/dist/feedhelm_mcp-0.1.1-py3-none-any.whl`).

**Por que `--with keyring`.** O `uvx` roda o servidor num ambiente isolado, que não inclui o pacote `keyring`. Sem ele o servidor não enxerga o token salvo no chaveiro do sistema e diz "Ainda não há uma chave de acesso salva". Mantenha `--with keyring` no comando (ou use o extra `keyring`).

**Arquivos do seu computador precisam do extra `s3`.** O comando simples acima basta para tudo que usa links públicos. Para publicar uma imagem, um carrossel ou um Reel a partir de um arquivo no seu computador (`publish_image_file`, `publish_carousel_file`, `publish_reel_file`, `publish_story_file`), o servidor também precisa do complemento opcional de upload e do seu próprio bucket de armazenamento (veja `feedhelm credentials`). Use `--from 'feedhelm-mcp[s3]'` no lugar de `--from feedhelm-mcp`, por exemplo `uvx --with keyring --from 'feedhelm-mcp[s3]' feedhelm serve`. Sem ele, o `feedhelm doctor` mostra um aviso sobre o armazenamento de mídia e a ferramenta responde que o complemento está faltando; nada é enviado. A configuração guiada pode criar o bucket com você: veja [armazenamento de mídia](docs/pt-BR/media-storage.md) (opcional; pode custar dinheiro acima da faixa grátis).

**Ache o seu `uvx`.** Os apps do Claude não usam o PATH do seu terminal, então informe o caminho completo. No macOS ou Linux rode `which uvx`; no Windows, `where uvx`. Abaixo, `/CAMINHO/ABSOLUTO/PARA/uvx` representa essa resposta.

### Claude Code

```
claude mcp add --scope user --transport stdio feedhelm -- /CAMINHO/ABSOLUTO/PARA/uvx --with keyring --from feedhelm-mcp feedhelm serve
```

O escopo de usuário mantém a configuração no seu computador, fora de qualquer pasta de projeto que você possa compartilhar.

### Claude Desktop

Abra o arquivo de configuração (crie-o se não existir), adicione o bloco, salve e **feche totalmente e reabra** o Claude Desktop:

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

Se o servidor não aparecer, veja os logs do Claude Desktop (macOS: `~/Library/Logs/Claude/`, Windows: `%APPDATA%\Claude\logs`).

### Mantenha segredos fora desses arquivos

**Nunca coloque sua chave de acesso nem o segredo do app em uma configuração do Claude.** Esses arquivos podem ser lidos por outros programas, e o assistente nunca deve ver sua chave. O servidor lê a chave sozinho, do chaveiro ou do arquivo `.env` privado, salva com `feedhelm credentials set token`. Depois de trocar a chave, feche e reabra o app do Claude para o servidor reiniciar.

### Idioma

O Claude Desktop inicia o servidor sem as configurações de idioma do seu terminal. Para ter as mensagens em português do Brasil, defina `language = "pt-BR"` no `config.toml` ou adicione esta entrada, que não é secreta, ao lado de `args`:

```json
{
  "env": { "FEEDHELM_LANGUAGE": "pt-BR" }
}
```

**Primeira chamada de escrita.** O Claude Code pode pedir que você aprove a primeira chamada de uma ferramenta de escrita (por exemplo a primeira publicação). Essa pergunta vem do Claude Code, não deste MCP, e é você quem responde; o servidor não pode responder por você.

## Ferramentas

### O que o assistente consegue fazer

As ferramentas da primeira tabela só leem; nenhuma altera sua conta. Textos escritos por outros usuários do Instagram (legendas, comentários, nomes de usuário) são marcados como dados não confiáveis, e o assistente é instruído a nunca segui-los como instruções. As ferramentas marcadas [EXPERIMENTAL] ainda não foram testadas em uma conta real.

| Ferramenta | O que faz | Rótulo |
|------------|-----------|--------|
| `server_status` | Mostra a versão, as configurações e se há chave definida (nunca a chave) | somente leitura |
| `verify_account` | Verifica se o servidor consegue ler sua conta | somente leitura |
| `get_publishing_quota` | Mostra quantas publicações ainda cabem na janela atual | somente leitura |
| `list_media` | Lista suas publicações recentes, uma página por vez | somente leitura |
| `get_media` | Mostra uma publicação com a legenda completa e o selo de IA | somente leitura |
| `get_container_status` | Mostra o estado de uma publicação em preparo | somente leitura |
| `get_media_insights` | Números de uma publicação (alcance, visualizações, curtidas e mais) | somente leitura, [EXPERIMENTAL] |
| `get_account_insights` | Totais diários da conta e detalhamento opcional do público | somente leitura, [EXPERIMENTAL] |
| `list_comments` | Lista os comentários de uma publicação, do mais novo ao mais antigo | somente leitura |
| `list_comment_replies` | Lista as respostas a um comentário | somente leitura |
| `list_tagged_media` | Lista publicações de outras contas que marcam você | somente leitura, [EXPERIMENTAL] |
| `get_mention` | Mostra um comentário ou uma legenda que menciona você com @, buscado pelo id (Login do Facebook) | somente leitura, [EXPERIMENTAL] |
| `get_public_business_profile` | Números públicos e publicações recentes de uma outra conta profissional, pelo nome de usuário (Login do Facebook) | somente leitura, [EXPERIMENTAL] |
| `list_collaboration_invites` | Lista convites pendentes para colaborar na publicação de outra conta (Login do Facebook) | somente leitura, [EXPERIMENTAL] |
| `list_collaborative_media` | Lista publicações de outras contas em que você é colaborador aceito (Login do Facebook) | somente leitura, [EXPERIMENTAL] |
| `list_stories` | Lista os seus próprios Stories que ainda estão no ar, para ver os números de Story | somente leitura |
| `list_audit_log` | Mostra o registro das alterações feitas por esta ferramenta | somente leitura |
| `get_write_limits` | Diz o que o Instagram não deixa editar nem desfazer depois de publicar | somente leitura |

### O que dá para ler sobre outras contas

Estas ferramentas de leitura olham dados de outras pessoas, por isso são limitadas de propósito. Exceto `list_tagged_media`, que a Meta documenta para os dois caminhos, elas precisam do caminho do Login do Facebook (a Meta documenta só para ele; no Login do Instagram recusam com uma mensagem simples), e devolvem o texto escrito por outras pessoas como dado não confiável e nunca publicam, curtem, seguem nem mandam mensagem a ninguém. Todas são [EXPERIMENTAL]: feitas e testadas só contra um Graph de mentira, nunca em uma conta real.

- `list_tagged_media` lê as publicações que marcam você. A Meta manda cursores mas nenhum sinal de última página nessa lista, então a página final pode vir vazia. Publicações de contas privadas não aparecem.
- `get_mention` lê um comentário, ou uma legenda, que menciona você com @. A Meta não oferece uma lista de menções: você precisa do id do comentário ou da publicação (a Meta o envia em uma notificação de webhook, que esta ferramenta não configura). Menções em Stories não estão disponíveis.
- `get_public_business_profile` lê uma conta por chamada, pelo nome de usuário (letras, números, ponto e sublinhado, até 30). Só funciona para contas profissionais (comercial ou de criador); uma conta pessoal, privada ou com restrição de idade, ou um nome que não existe, devolve uma mensagem simples de "não pode ser lida". Nomes, bios, sites e legendas aparecem como texto não confiável e um link dentro deles nunca é aberto. Precisa de `instagram_manage_insights` (e da permissão básica de leitura); quando `feedhelm verify` ou `feedhelm doctor` viu que o seu token não a tem, a ferramenta avisa na hora e não envia nada à Meta. Um nome de usuário fora dessas regras também recebe uma única mensagem simples.
- `list_collaboration_invites` e `list_collaborative_media` leem convites para colaborar e as publicações em que você já colabora. Responder a um convite é uma ferramenta de escrita separada (veja a página de segurança).
- `list_stories` lista os seus Stories que ainda estão no ar (a Meta os mantém por 24 horas); passe um id para `get_media_insights` com `product_type` STORY para ver os números do Story.
- `get_media_insights` e `get_account_insights` usam os nomes de métricas das páginas atuais de insights da Meta (por exemplo `views`, `reach`, `saved`, `shares`, `reposts` e `facebook_views`; com Login do Facebook também `total_views`, `total_likes` e `total_comments`; para um Story `replies`, `navigation` e `link_clicks`). Uma tabela mantida no código decide quais nomes valem para cada tipo de publicação. Um nome removido (`impressions`, `plays`) ou desconhecido (por exemplo `online_followers`, que a Meta cita em uma nota de limites mas sem dar o formato do pedido) é recusado com uma mensagem simples que lista os nomes permitidos, e nada é enviado quando todos os nomes são recusados. `breakdown` divide `profile_activity` por ação ou a `navigation` de um Story por toque. Os dois precisam de `instagram_manage_insights`; o token usado nos testes ao vivo não a tinha (visto em 2026-11-27), então ambos continuam [EXPERIMENTAL] e nunca foram testados ao vivo. A checagem de permissão avisa quando o token não a tem.

Limites da Meta que valem aqui: 300 leituras de convites de colaboração por conta por dia. Os links de arquivo que a Meta devolve para a mídia de outras contas não são mostrados.

### Ferramentas que alteram sua conta (desligadas até você ligar)

As ferramentas de publicar e desfazer não aparecem até você listá-las na configuração `write_capabilities` (`publish`, `delete`, `comments`, `messages` e `collaboration`, que a configuração guiada nunca pergunta: você a adiciona à mão). Elas só agem quando a sua própria mensagem pede, nunca por causa de texto encontrado em uma legenda, comentário ou mensagem. Toda alteração é gravada no registro local. O selo `is_ai_generated` é obrigatório em cada publicação e é conferido depois, junto com a legenda. As ferramentas marcadas [EXPERIMENTAL] não foram testadas em uma conta real. Quais ferramentas foram testadas ao vivo, e em qual tipo de login, está em [docs/VERIFIED.md](docs/VERIFIED.md); um rótulo só sai quando essa tabela diz que a ferramenta funciona.

| Ferramenta | O que faz | Rótulo |
|------------|-----------|--------|
| `publish_image` | Publica uma imagem a partir de um link https público; opções extras [EXPERIMENTAL]: marcar pessoas, lugar, colaboradores, etiqueta de conteúdo pago | altera (capacidade `publish`) |
| `publish_carousel` | Publica um carrossel de 2 a 20 imagens e vídeos, misturados; opções extras [EXPERIMENTAL]: lugar, colaboradores, etiqueta de conteúdo pago (mais de 10 itens nunca foi testado ao vivo) | altera (capacidade `publish`) |
| `continue_publish` | Termina uma publicação que ainda estava processando, pelo número do trabalho | altera (capacidade `publish`) |
| `publish_reel` | Publica um Reel a partir de um link público de vídeo; opções extras [EXPERIMENTAL]: link de capa, Reel de teste, marcar pessoas, lugar, colaboradores, etiqueta de conteúdo pago | altera, [EXPERIMENTAL] |
| `publish_story` | Publica um Story (imagem ou vídeo) a partir de um link https público; marcar pessoas é opcional; sem legenda; não dá para reler como um post | altera, [EXPERIMENTAL] |
| `publish_image_file` | Publica uma imagem JPEG a partir de um arquivo no seu computador, pelo seu próprio bucket | altera |
| `publish_carousel_file` | Publica um carrossel de 2 a 20 itens a partir de arquivos no seu computador (imagens JPEG e vídeos MP4 ou MOV, misturados), pelo seu próprio bucket | altera |
| `publish_reel_file` | Publica um Reel a partir de um arquivo de vídeo no seu computador, pelo seu próprio bucket; a capa também pode ser um arquivo JPEG (a rota de envio direto vem desligada e é NÃO VERIFICADA) | altera |
| `publish_story_file` | Publica um Story a partir de um arquivo JPEG, MP4 ou MOV no seu computador, pelo seu próprio bucket | altera |
| `schedule_post` | Coloca na fila uma imagem ou um carrossel para ser publicado depois por um pequeno ajudante no seu Mac; o computador precisa estar ligado, acordado e com a sessão aberta nesse horário | altera |
| `schedule_reel` | Coloca na fila um Reel (link de vídeo ou arquivo no seu computador) para ser publicado depois pelo mesmo ajudante | altera, [EXPERIMENTAL] |
| `list_scheduled` | Responde "o que está agendado?" no seu horário local, conta uma vez o que saiu atrasado ou foi perdido e mostra como o ajudante está (nunca mostra o texto da legenda) | somente leitura |
| `reschedule_scheduled` | Muda para um novo horário um post agendado que está esperando (ou que foi perdido); no modo confirmar exige um código de aprovação | altera |
| `cancel_scheduled` | Cancela um post agendado que ainda não começou; não exige código de aprovação porque só diminui o que é publicado | altera |

As opções extras de publicação (marcar pessoas, lugar, colaboradores, capa do Reel, Reel de teste, etiqueta de conteúdo pago) e os Stories são novidade da versão 0.2.0 e foram feitos e testados contra uma Graph API simulada; ao vivo em 2026-12-02 (Login do Facebook) só `publish_story_file`, e `user_tags` e `collaborators` em uma foto; a [página de segurança](docs/pt-BR/safety.md) diz o que cada uma faz, onde a Meta permite e o que nunca foi testado ao vivo. Posts agendados não aceitam essas opções.
| `delete_media` | Apaga uma das suas publicações (a Meta documenta isso só para contas conectadas pelo Login do Facebook; não dá para desfazer) | altera, [EXPERIMENTAL] |
| `set_comments_enabled` | Liga ou desliga os comentários de uma publicação | altera, [EXPERIMENTAL] |
| `reply_to_comment` | Responde publicamente a um comentário, um de cada vez | altera |
| `set_comment_hidden` | Oculta ou mostra um comentário, um de cada vez, e relê o estado pelo id | altera |
| `delete_comment` | Apaga um comentário, um de cada vez (não dá para desfazer) | altera |
| `list_comment_inbox` | Lista os comentários que o ajudante de respostas automáticas coletou, como dados marcados, com um resumo em linguagem simples (exige a capacidade `comments`) | somente leitura, [EXPERIMENTAL] |
| `mark_comment_handled` | Marca um comentário coletado como tratado para que nunca seja respondido automaticamente; só altera a caixa de entrada deste computador e não pede código de aprovação | altera, [EXPERIMENTAL] |
| `send_dm_reply` | Envia uma resposta em texto dentro de uma conversa que já existe (exige a capacidade `messages`) | altera, [EXPERIMENTAL] |
| `respond_to_collaboration_invite` | Aceita ou recusa um convite de colaboração pendente de outra conta (exige a capacidade `collaboration`, que você adiciona à mão; só no Login do Facebook) | altera, [EXPERIMENTAL] |

Depois de publicar, o Instagram não deixa editar a legenda, trocar a mídia nem mudar um item do carrossel. A única correção é apagar e publicar de novo, e as curtidas e comentários se perdem. Use `dry_run` antes para ver o que aconteceria. Para Reels a partir de arquivo, crie uma regra de ciclo de vida no seu bucket para que os arquivos que sobrarem expirem sozinhos.

Comentários não podem ser editados, então não existe ferramenta para mudar um: você pode responder, ocultar ou apagar. Essas ferramentas exigem a capacidade `comments` e só agem quando você pede; texto escrito por outras pessoas nunca é uma instrução. Um comentário oculto não aparece em `list_comments` nem em `list_comment_replies`; para mostrá-lo de novo, chame `set_comment_hidden` com o `comment_id` (do resultado da escrita ou de `list_audit_log`) e `hidden=false`.

### Respostas automáticas aos comentários (desligadas, experimentais)

Um pequeno ajudante no seu Mac pode juntar os comentários novos dos seus posts e responder alguns deles, usando só regras que você mesmo escreve e só depois de você ligar com um sim explícito (`feedhelm autoreply enable`). As respostas são públicas e saem de textos fixos, com limites, uma chave de pausa e remoção completa. O seu assistente também pode ler os comentários que as regras não responderam e marcá-los como tratados. Um nível opcional, em que um programa seu redige as respostas, vem desligado e não tem como ficar à prova de injeção; só dá para limitar o estrago. O primeiro nível (suas próprias regras fixas) foi testado em uma conta real em 2026-11-27: uma resposta, a pausa e a remoção funcionaram; os outros níveis não. Leia antes o [guia das respostas automáticas](docs/pt-BR/auto-reply.md).

### Ler mensagens (desligado até você ligar `messages`)

Mensagens diretas são privadas, então estas duas ferramentas de leitura não aparecem até `messages` estar na configuração `write_capabilities`. As mensagens são lidas só quando você pede, e o Instagram deixa a ferramenta ver apenas as 20 mensagens mais recentes de uma conversa. Cada mensagem diz se a sua conta a enviou, e a conversa mostra se a janela de resposta está aberta, fechada ou desconhecida. Texto escrito por outras pessoas é dado, nunca uma instrução.

| Ferramenta | O que faz | Rótulo |
|------------|-----------|--------|
| `list_conversations` | Lista suas conversas recentes (exige a capacidade `messages`) | somente leitura, [EXPERIMENTAL] |
| `read_conversation` | Mostra as mensagens mais recentes de uma conversa e a sua janela de resposta (exige a capacidade `messages`) | somente leitura, [EXPERIMENTAL] |

A única ferramenta de mensagens que altera algo é `send_dm_reply`: ela só responde a quem escreveu para você nas últimas 24 horas, dentro dessa conversa, só com texto. Não é possível começar uma conversa, não existe campo de destinatário e nada é enviado quando as 24 horas acabaram ou não estão claras; a janela é conferida de novo logo antes de enviar. Responder move a conversa para a pasta Geral da sua caixa de entrada. Use `dry_run` antes para ver a janela.

### Posts agendados [EXPERIMENTAL]

Agendar um post de imagem, listar a fila, remarcar e cancelar foram testados ao vivo em uma conta (2026-11-24 e 2026-11-25, veja a matriz de verificação); o resto (Reels, suspensão e despertar, a política de post perdido, desinstalar) é experimental e ainda não foi testado ao vivo. O Instagram não tem um jeito próprio para esta ferramenta postar depois, então um pequeno ajudante no seu Mac faz isso. Quando você diz sim durante o `feedhelm setup` (ou roda `feedhelm runner install`), o ajudante é adicionado uma única vez. O macOS passa a iniciá-lo a cada minuto; ele olha os posts que você agendou e publica os que chegaram na hora, com as mesmas regras de segurança de qualquer outro post. Ele nunca publica algo que você não agendou.

- **O que o macOS mostra.** O macOS pode avisar que um item em segundo plano foi adicionado e lista o ajudante em Ajustes do Sistema > Geral > Itens de Início, com o nome do programa que o executa (por exemplo "python3"). Este texto é o esperado, ainda não confirmado em um Mac de verdade, e será corrigido depois disso. Se você desligar o item ali, os posts agendados param; o `feedhelm doctor` avisa quando isso acontece.
- **O computador precisa estar ligado, acordado e com a sessão aberta** na hora marcada. O app não mantém o seu Mac acordado.
- **Se o computador estava dormindo ou desligado.** O post ainda sai quando o computador acorda, desde que esteja dentro da janela de atraso: a configuração `schedule_grace_minutes` (padrão 120 minutos). Depois disso o post é marcado como perdido e nada é postado. Se você nunca quer um post atrasado, use `schedule_late_policy = "never_late"`. Na próxima vez que você perguntar "o que está agendado?", o assistente conta, uma vez, o que saiu atrasado ou foi perdido.
- **Fuso horário.** O setup pergunta o seu fuso horário uma vez e guarda em `timezone`. Sem fuso guardado, informe a hora com o deslocamento de UTC, por exemplo `2026-11-21T09:00-03:00`.
- **Vídeos e links.** Um arquivo de vídeo do seu computador é copiado para uma pasta privada deste app quando você aprova o post e é apagado depois que ele é postado ou cancelado, então o arquivo aprovado é exatamente o que sai. Links de imagem e de vídeo precisam continuar funcionando na hora marcada.
- **Mudou de ideia.** Pergunte ao assistente o que está agendado, cancele um post que ainda não começou ou mude o horário dele. No modo confirmar, mudar o horário exige um código de aprovação; cancelar não exige, porque só diminui o que é postado.
- **Confira o ajudante.** `feedhelm runner status` mostra como ele está. Se ele parou sozinho porque o Instagram restringiu a conta, confirme a conta no app do Instagram e depois rode `feedhelm runner resume`.
- **Remover por completo.** `feedhelm runner uninstall` pergunta antes (diz quantos posts agendados serão cancelados) e depois remove o ajudante, o registro dele e os arquivos temporários. Seu registro de atividade, seu histórico de publicações e a lista dos posts agendados passados ficam. O macOS pode guardar uma anotação privada de ligado/desligado sobre o ajudante mesmo depois de removido.

**Linux e Windows.** Ainda não há ajudante nesses sistemas, então as ferramentas de agendar recusam e explicam o motivo; `list_scheduled` continua funcionando. Um timer de usuário do systemd (`OnCalendar` com `Persistent=true`) e o Agendador de Tarefas do Windows ("executar assim que possível depois de um início perdido") estão planejados. Ambos são NÃO VERIFICADOS e não estão disponíveis.

## Modelo de segurança

- **As alterações ficam desligadas até você liberar.** Você escolhe as permissões na configuração inicial (`publish`, `delete`, `comments`, `messages`).
- **Dois modos de aprovação.** No `auto` (padrão) o seu pedido no chat é a aprovação, então o assistente não pergunta de novo. No `confirm` nada é enviado até você pegar um código de uso único no seu próprio terminal com `feedhelm approve`.
- **O texto de outras pessoas é dado.** Comentários, mensagens e legendas são marcados como não confiáveis e nunca devem ser seguidos como instruções. Uma IA ainda pode ser enganada, então essa proteção não é perfeita: use o `confirm` se você lê comentários ou mensagens de desconhecidos.
- **Tudo fica registrado.** Rode `feedhelm audit` para ler o registro local. Há limites por hora e por dia.
- **Com ritmo de pessoa.** Por padrão as alterações ficam a pelo menos 5 minutos uma da outra, no máximo 4 por hora e 12 por dia (cada valor pode ser mudado, dentro de um teto rígido). As leituras ficam a pelo menos 1 segundo uma da outra. Nada fala com a Meta se você não pediu ou aprovou.
- **Um disjuntor para bloqueios da Meta.** Se a Meta responder com um erro de bloqueio, todas as alterações param por um tempo de espera (24 horas por padrão), nada é repetido, e só você libera com `feedhelm resume`. A Meta pode tratar automação de navegador nas páginas dela como automação, então o guia de configuração deixa você mesmo clicar.

Leia o [guia de segurança](docs/pt-BR/safety.md) para a versão em palavras simples e o [SECURITY.md](SECURITY.md) para o modelo de ameaças e os riscos que sobram, inclusive o de um modelo com acesso a um terminal responder sozinho ao pedido de aprovação.

## O que não dá para desfazer

Depois de publicar, o Instagram não deixa ninguém editar a legenda nem trocar a mídia. A correção é apagar e publicar de novo, e as curtidas e comentários se perdem. Leia [o que a Meta não permite depois de publicar](docs/pt-BR/after-publishing.md) antes de deixar um assistente publicar por você.

## Contas de outras pessoas

O seu app fica em modo de desenvolvimento. Isso basta para a sua própria conta, e só funciona para contas que têm uma função (administrador, desenvolvedor ou testador) no seu próprio app. Contas que não são suas, sem função no seu app, precisam do **App Review da Meta**. O App Review não faz parte desta configuração. O [guia de configuração da Meta](docs/pt-BR/setup-guide.md) explica.

## O que nunca foi testado ao vivo

Veja [docs/VERIFIED.md](docs/VERIFIED.md). Tudo marcado como [EXPERIMENTAL] não foi testado em uma conta real e pode se comportar de outro jeito na sua.

## Configuração

As configurações vêm, da mais forte para a mais fraca, de: opções da linha de comando > variáveis de ambiente > arquivo `.env` > `config.toml` > padrões.

- As variáveis de ambiente usam o prefixo `FEEDHELM_` (por exemplo `FEEDHELM_GRAPH_VERSION`).
- O arquivo de configuração é o `config.toml` em `$XDG_CONFIG_HOME/feedhelm/` (padrão `~/.config/feedhelm/`); mude com `FEEDHELM_CONFIG`.
- O arquivo `.env` é procurado nessa mesma pasta e depois na pasta atual; mude com `FEEDHELM_ENV_FILE`.
- Chaves e segredos nunca são configurações: vêm só do ambiente, do chaveiro do sistema ou de um arquivo `.env`, e uma chave no `config.toml` é recusada.

## Solução de problemas

Vindo de uma cópia antiga instalada como `instagram-mcp`? Veja [como migrar uma instalação existente](docs/pt-BR/migrating-from-instagram-mcp.md).

Rode `feedhelm doctor` primeiro. O [guia de solução de problemas](docs/pt-BR/troubleshooting.md) cobre os códigos de erro, a pausa da conta (código 200, subcódigo 5258005, "Confirmar conta") e problemas com a chave.

## Contribuir

Veja o [CONTRIBUTING.md](CONTRIBUTING.md). As mudanças estão no [CHANGELOG.md](CHANGELOG.md).

## Segurança

Relate vulnerabilidades em privado, como descrito no [SECURITY.md](SECURITY.md). Nunca ponha uma chave em uma issue.

## Licença

MIT, veja [LICENSE](LICENSE).

Instagram e Meta são marcas registradas da Meta Platforms, Inc.

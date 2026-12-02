# Solução de problemas

> **Projeto não oficial. Sem vínculo, aprovação ou patrocínio da Meta Platforms, Inc.**

Quando algo falha, a ferramenta mostra uma mensagem curta em linguagem simples e o que fazer. Esta página explica os mesmos problemas com mais detalhe, para você achar o seu pelo código.

## Primeiros passos

Antes de tudo, rode estes dois comandos na sua própria janela de terminal. São seguros: só leem.

```bash
feedhelm verify
feedhelm doctor
```

O `feedhelm verify` confere a sua chave e a sua conta. O `feedhelm doctor` é uma checagem completa e explica cada problema que encontra em palavras simples, com a solução.

## Conta bloqueada: Confirmar conta

Se aparecer o código `200` com o subcódigo `5258005`, a Meta pausou a sua conta de desenvolvedor porque viu uma rajada de atividade incomum, muitas vezes enquanto um app, uma Página ou uma chave estava sendo criada. Não é um banimento, e costuma passar.

1. **Pare tudo.** Não repita o comando e não crie mais nada (apps, Páginas, chaves) enquanto a pausa durar. Insistir piora.
2. Abra a página que a Meta indicar: `developers.facebook.com/r/user/error`.
3. Escolha **Confirmar conta** (Confirm account) e siga os passos que aparecerem (em geral um código por e-mail, um teste de que você é uma pessoa e um código por SMS). Esses passos são seus.
4. Espere alguns minutos.
5. Depois vá devagar: uma coisa de cada vez, com pausas entre os passos que criam algo.

Esse comportamento foi relatado no uso real e não está na documentação pública da Meta, então as telas e os passos podem variar um pouco. Se variarem, confie no que a Meta mostrar.

## Problemas com a chave

- **Chave expirada ou cancelada** (código `190`): crie uma chave nova e salve com `feedhelm credentials set token`. A chave de usuário do sistema (System User) não expira; a de curta duração expira.
- **Números e apagar post precisam de outro jeito de obter o token.** O botão "Gerar token" do painel dá um conjunto fixo de permissões e não inclui permissões adicionadas ao app depois, então `instagram_manage_insights` e `instagram_manage_contents` não chegam por ali. Um token de usuário do sistema é o caminho provável, e para isso o app precisa pertencer ao seu portfólio de negócios. Isso ainda não foi verificado.
- **"Gerar token" dá um conjunto FIXO de permissões:** observado ao vivo (2026-11-27): o token trazia ads_management, ads_read, instagram_basic, instagram_manage_comments, instagram_content_publish, instagram_manage_messages e public_profile, mas não `instagram_manage_insights` nem `instagram_manage_contents`. Gerar de novo não inclui permissões adicionadas ao app depois. Como escolher as permissões é NÃO VERIFICADO (um token de usuário do sistema no portfólio de negócios que É DONO do app; o app precisa pertencer a esse portfólio e adicionar um app a um portfólio é difícil de desfazer, então pergunte à pessoa antes). Apagar o post no app do Instagram é o plano B manual.
- **"Gerar token" não incluiu uma permissão nova:** visto ao vivo em 2026-11-21: quatro regerações depois de adicionar `instagram_manage_insights` não a incluíram. Não fique regerando (rajadas podem disparar a pausa `200` / `5258005`). Um usuário do sistema no portfólio dono do app pode deixar você escolher permissões (NÃO VERIFICADO). Para criar um usuário do sistema, o app precisa pertencer ao mesmo portfólio de negócios.
- **Uma chave ou segredo apareceu em um chat ou em uma captura de tela:** trate como queimado. Crie uma chave nova ou redefina o segredo do app e salve o novo com `feedhelm credentials set token --from-clipboard` ou no campo oculto.
- **A conexão do navegador caiu ou uma página aparece acinzentada:** o guia continua com passos manuais simples. Espere a página terminar de carregar antes de clicar.
- **Lista vazia em `/me`:** no caminho de login do Instagram isso é normal, não é erro. A ferramenta confere a sua conta pelo id de usuário do Instagram.
- **"Invalid field" sobre `account_type`:** também esperado nesse caminho. O campo não existe lá.
- **Depois de trocar a chave:** feche e abra o app do Claude para o servidor reiniciar.

## Particularidades da publicação

- **A legenda pode sumir.** Uma publicação pode dar certo enquanto a Meta descarta a legenda sem avisar (o container então mostra um `config_issue`, por exemplo `CAPTION_NOT_ATTACHED`). A ferramenta lê o resultado depois de publicar e avisa você; se a legenda faltar, não dá para editá-la depois. Veja [o que a Meta não permite depois de publicar](after-publishing.md).
- **Ainda não está pronto:** um vídeo leva um minuto ou mais para processar. Confira o status de novo antes de publicar.
- **Nunca publique duas vezes na mão:** se você não tem certeza de que o post saiu, olhe o seu perfil primeiro. A ferramenta não tenta publicar de novo sozinha, para evitar duplicatas.

## Do jeito certo com a Meta

Se toda alteração é recusada com uma mensagem dizendo que as alterações estão paradas de propósito, o disjuntor está ligado: a Meta respondeu com um erro de bloqueio, então a ferramenta parou tudo por um tempo de espera (24 horas por padrão). Ela nunca tenta de novo sozinha. Ler continua funcionando, mas a conta pode estar restrita.

1. **Não faça nada por enquanto.** Não tente de novo, não crie app, portfólio nem conta de anúncios, e não gere token várias vezes seguidas.
2. Abra o **Status da conta** no app do Instagram e leia.
3. Se quiser pedir revisão, escreva o pedido você mesmo, com sinceridade. Nunca deixe um assistente clicar em "Solicitar revisão" nem escrever por você.
4. Passado o tempo de espera, e se a conta parecer bem, rode `feedhelm resume` no seu próprio terminal. Antes do fim do tempo também é preciso `--early`; esperar é mais seguro.
5. Depois vá devagar: uma alteração por vez. Os ritmos padrão estão explicados em [Segurança e aprovação](safety.md).

Uma restrição de anúncios de um portfólio de negócios é separada da conta do Instagram em si, e publicar pela API pode continuar funcionando. Um portfólio restrito também pode impedir a criação de um token com algumas permissões (não verificado). Não use automação de navegador nas páginas da Meta enquanto espera.

## Tabela completa de erros

Todos os erros que a ferramenta reconhece. Um `*` na primeira coluna quer dizer qualquer código. Se o seu erro não está aqui, a ferramenta mostra uma mensagem geral e a linha de detalhes; o `feedhelm doctor` pode ajudar quem for dar suporte.

| Código | O que significa | O que fazer |
|--------|-----------------|-------------|
| `200 / 5258005` | A Meta pausou sua conta de desenvolvedor (atividade incomum). | Pare tudo e siga os passos de Confirmar conta acima. |
| `10` (texto simples: "Your app lacks a required permission") | A Meta recusou a chamada porque o token não traz uma permissão (visto ao vivo: `instagram_manage_contents` para apagar um post). Não é bloqueio e não adianta repetir. | Rode `feedhelm doctor`: ele lista, para cada recurso de escrita ligado, se o token tem a permissão. Adicione a permissão ao app e crie um token novo (veja a nota sobre "Gerar token" abaixo) ou faça à mão no app do Instagram. |
| `10 / 2534022` | A janela de 24 horas para responder a esta pessoa fechou. | Espere ela escrever de novo e então responda. |
| `10 / 2018278` | A janela de 24 horas para responder a esta pessoa fechou. | Espere ela escrever de novo e então responda. |
| `10 / 2018065` | A janela de 24 horas para responder a esta pessoa fechou. | Espere ela escrever de novo e então responda. |
| `551 / 1545041` | Esta pessoa não pode receber mensagens agora. Nada foi enviado. | Tente de novo mais tarde. |
| `200 / 1545041` | Esta pessoa não pode receber mensagens agora. Nada foi enviado. | Tente de novo mais tarde. |
| `200 / 2534041` | As mensagens estão desligadas para apps nesta conta. | No app do Instagram abra Configurações, depois Ferramentas conectadas, e ligue o acesso às mensagens. |
| `10 / 2534077` | O Instagram não conseguiu confirmar a ligação entre sua conta e sua Página do Facebook. | Confira essa ligação e se a verificação em duas etapas está ligada, e tente de novo. |
| `100 / 2534014` | O Instagram não encontrou a pessoa que você quer responder. | Abra a conversa de novo e responda a partir dela. |
| `100 / 2534015` | O Instagram não aceitou o texto da mensagem. | Confira se o texto não está vazio nem grande demais. |
| `100 / 2534037` | Outro app está cuidando desta conversa. | Responda nele ou no app do Instagram. |
| `100 / 2534029` | A Meta bloqueou a ação por causa das regras de conteúdo. | Revise o que você tentou fazer e leia os avisos no app do Instagram. |
| `613 / 2534040` | A Meta pediu para ir mais devagar (pedidos demais). | Espere os minutos que a mensagem indicar e não repita o comando nesse meio tempo. |
| `613 / 2018338` | O Instagram acha que estas mensagens parecem indesejadas. | Pare de enviar mensagens por um tempo. |
| `* / 2018108` | Esta pessoa não pode receber mensagens agora. Nada foi enviado. | Tente de novo mais tarde. |
| `4 / 2207051` | O Instagram achou que esta atividade parece spam. | Pare por enquanto, espere um tempo e veja no app do Instagram se há aviso sobre sua conta. |
| `9 / 2207042` | Você usou o limite de publicações das últimas 24 horas. | Tente de novo mais tarde; `get_publishing_quota` mostra o que sobrou. |
| `25 / 2207050` | O Instagram limitou sua conta. | Abra o app do Instagram, faça o que ele pedir e tente de novo. |
| `100 / 33` | Esse item não foi encontrado, ou esta conta não tem acesso a ele. | Confira o número ou peça a lista de publicações de novo para pegar um atual. |
| `190 / 459` | O Facebook precisa que você confirme algo antes. | Abra o Facebook no navegador, conclua a verificação de segurança pendente e tente de novo. |
| `190 / 464` | O Facebook precisa que você confirme algo antes. | Abra o Facebook no navegador, conclua a verificação de segurança pendente e tente de novo. |
| `* / 2207052` | O Instagram não conseguiu baixar sua mídia. | O link precisa ser público, direto (sem redirecionamento nem login) e de um tipo aceito. |
| `* / 2207027` | O Instagram ainda está processando o arquivo. | Espere um minuto, confira o status de novo e então publique. |
| `* / 2207008` | O rascunho não existe mais no Instagram. | Comece o post de novo desde o início. |
| `* / 2207020` | O rascunho expirou depois de 24 horas. | Comece o post de novo desde o início. |
| `* / 2207026` | O Instagram não aceitou o formato do vídeo. | Use MP4 ou MOV com vídeo H.264 e som AAC; confira duração e tamanho. |
| `* / 2207004` | A imagem é grande demais. | Use um JPEG menor (abaixo de 8 MB). |
| `* / 2207005` | O Instagram só aceita imagens JPEG em publicações. | Converta a imagem para JPEG e tente de novo. |
| `* / 2207009` | O formato da imagem não é aceito. | Use uma proporção entre 4:5 (em pé) e 1,91:1 (deitada). |
| `* / 2207010` | A legenda não foi aceita. | Encurte (no máximo 2.200 caracteres, 30 hashtags e 20 menções). |
| `* / 2207028` | Um carrossel precisa ter entre 2 e 20 itens. | Ajuste a lista e tente de novo. |
| `* / 2207053` | O Instagram não conseguiu terminar de receber a mídia. | Confira se o link funciona e tente de novo em alguns minutos. |
| `* / 2207032` | O Instagram não conseguiu terminar de receber a mídia. | Confira se o link funciona e tente de novo em alguns minutos. |
| `* / 2207001` | O Instagram não conseguiu terminar de receber a mídia. | Confira se o link funciona e tente de novo em alguns minutos. |
| `* / 2207057` | O momento escolhido para a capa está fora do vídeo. | Escolha um tempo dentro da duração do vídeo. |
| `* / 2207073` | O Instagram não permite apagar este tipo de publicação pela API. | Apague no app do Instagram. |
| `190` | Sua chave de acesso salva expirou ou foi cancelada. | Crie uma nova e salve com `feedhelm credentials set token`. |
| `102` | Sua chave de acesso salva expirou ou foi cancelada. | Crie uma nova e salve com `feedhelm credentials set token`. |
| `9004` | O Instagram não conseguiu baixar sua mídia. | O link precisa ser público, direto (sem redirecionamento nem login) e de um tipo aceito. |
| `9007` | O Instagram ainda está processando o arquivo. | Espere um minuto, confira o status de novo e então publique. |
| `352` | O Instagram não aceitou o formato do vídeo. | Use MP4 ou MOV com vídeo H.264 e som AAC; confira duração e tamanho. |
| `36000` | A imagem é grande demais. | Use um JPEG menor (abaixo de 8 MB). |
| `36001` | O Instagram só aceita imagens JPEG em publicações. | Converta a imagem para JPEG e tente de novo. |
| `36003` | O formato da imagem não é aceito. | Use uma proporção entre 4:5 (em pé) e 1,91:1 (deitada). |
| `4` | A Meta pediu para ir mais devagar (pedidos demais). | Espere os minutos que a mensagem indicar e não repita o comando nesse meio tempo. |
| `17` | A Meta pediu para ir mais devagar (pedidos demais). | Espere os minutos que a mensagem indicar e não repita o comando nesse meio tempo. |
| `32` | A Meta pediu para ir mais devagar (pedidos demais). | Espere os minutos que a mensagem indicar e não repita o comando nesse meio tempo. |
| `613` | A Meta pediu para ir mais devagar (pedidos demais). | Espere os minutos que a mensagem indicar e não repita o comando nesse meio tempo. |
| `341` | A Meta pediu para ir mais devagar (pedidos demais). | Espere os minutos que a mensagem indicar e não repita o comando nesse meio tempo. |
| `80002` | A Meta pediu para ir mais devagar (pedidos demais). | Espere os minutos que a mensagem indicar e não repita o comando nesse meio tempo. |
| `80006` | A Meta pediu para ir mais devagar (pedidos demais). | Espere os minutos que a mensagem indicar e não repita o comando nesse meio tempo. |
| `551` | Esta pessoa não pode receber mensagens agora. Nada foi enviado. | Tente de novo mais tarde. |
| `100` | O Instagram não aceitou o pedido. | Confira o número da publicação ou do comentário e tente de novo; se continuar, rode `feedhelm doctor`. |
| `368` | A Meta bloqueou a ação por causa das regras de conteúdo. | Revise o que você tentou fazer e leia os avisos no app do Instagram. |
| `10` | Seu app não tem uma permissão necessária, ou a conta não a concedeu. | Adicione a permissão ao app, crie uma nova chave de acesso e salve de novo. |
| `3` | Seu app não tem uma permissão necessária, ou a conta não a concedeu. | Adicione a permissão ao app, crie uma nova chave de acesso e salve de novo. |
| `200-299` | Seu app não tem uma permissão necessária, ou a conta não a concedeu. | Adicione a permissão ao app, crie uma nova chave de acesso e salve de novo. |
| `1` | Um problema temporário na Meta. | Tente de novo em alguns minutos. |
| `2` | Um problema temporário na Meta. | Tente de novo em alguns minutos. |
| `24` | Um problema temporário na Meta. | Tente de novo em alguns minutos. |
| `-1` | Um problema temporário na Meta. | Tente de novo em alguns minutos. |
| `-2` | Um problema temporário na Meta. | Tente de novo em alguns minutos. |

---

Instagram e Meta são marcas registradas da Meta Platforms, Inc.

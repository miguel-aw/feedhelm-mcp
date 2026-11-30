# O que a Meta não permite depois de publicar

> **Projeto não oficial. Sem vínculo, aprovação ou patrocínio da Meta Platforms, Inc.**

Leia isto antes de deixar um assistente publicar por você. Algumas coisas não podem ser desfeitas, e algumas nem podem ser editadas. Esta página diz quais, em palavras simples. A própria ferramenta nunca promete um desfazer que a Meta não oferece, e um assistente pode pedir a mesma lista com a ferramenta `get_write_limits`.

## Antes de publicar

- A legenda de um post publicado **não pode ser editada**.
- A foto ou o vídeo de um post publicado **não pode ser trocado**.
- Um item dentro de um carrossel **não pode ser editado, trocado nem apagado sozinho**. Só o carrossel inteiro pode ser apagado.
- Um comentário **não pode ser editado**.
- A única forma de corrigir um post é **apagar e publicar de novo**. As curtidas e os comentários do post antigo são perdidos.
- Um post pode sair enquanto a Meta descarta a legenda sem avisar. Depois de publicar, a ferramenta lê o post de volta e avisa você; confira.
- Esta ferramenta não tem como desfazer uma mensagem que você enviou.

Se você não tiver certeza, peça antes uma simulação (dry run) ou deixe a aprovação no modo `confirm`, em que nada é publicado até você dar um código de uso único.

## O que você pode mudar, e como

Uma ferramenta mantém a marca [EXPERIMENTAL] até ser testada em uma conta real. Várias já foram (veja as datas abaixo). A [matriz de verificação](../VERIFIED.md) mostra o que foi testado ao vivo e o que não foi.

### Apagar uma publicação

`delete_media` [EXPERIMENTAL] apaga uma das suas publicações e não dá para desfazer. A Meta documenta isso só para contas conectadas pelo login do Facebook. Com o login do Instagram a ferramenta recusa, e você apaga a publicação no app do Instagram. Se funciona não está confirmado: uma chamada real (2026-11-27) foi recusada pela Meta porque o token não tinha a permissão `instagram_manage_contents`, e o post continuou.

### Ligar ou desligar comentários

`set_comments_enabled` [EXPERIMENTAL] liga ou desliga os comentários de uma publicação. Não funciona para vídeos ao vivo.

### Ocultar ou mostrar um comentário

`set_comment_hidden` oculta ou mostra um comentário de cada vez (testado ao vivo em 2026-11-24, nos dois sentidos). Um comentário oculto não pode ser respondido até você mostrá-lo. Os seus próprios comentários continuam visíveis. Depois da mudança a ferramenta relê o comentário pelo id e diz se ele está oculto. Um comentário oculto não aparece em `list_comments` nem em `list_comment_replies` (as respostas dele somem junto), então guarde o id: ele está no resultado e em `list_audit_log` (id do resultado). Para mostrá-lo de novo, chame `set_comment_hidden` com esse `comment_id` e `hidden=false`.

### Apagar um comentário

`delete_comment` apaga um comentário de cada vez (testado ao vivo em 2026-11-26, um comentário). É definitivo. Para mudar uma resposta que você escreveu, apague-a e escreva uma nova.

### Cancelar um post agendado

`cancel_scheduled` cancela um post agendado que ainda não começou. Não exige código de aprovação, porque só diminui o que é publicado.

### Mudar o horário de um post agendado

`reschedule_scheduled` muda para um novo horário um post agendado que está esperando ou que foi perdido. No modo `confirm` ele exige um código de aprovação.

## A lista completa de limites

Cada item diz se a coisa é permitida, quanta certeza temos e o que isso significa para você. "Não verificado" quer dizer que a regra vem da documentação da Meta e nunca foi confirmada em uma conta real.

### Publicação

<!-- limit:caption_edit -->
- **Editar uma legenda.** Não permitido (confiança alta). A legenda de um post publicado não pode ser editada. A única forma de corrigir é apagar o post e publicar de novo, e as curtidas e os comentários do post antigo são perdidos.

<!-- limit:media_replace -->
- **Trocar a foto ou o vídeo.** Não permitido (confiança alta). A foto ou o vídeo de um post publicado não pode ser trocado. Para mudar, apague o post e publique de novo; as curtidas e os comentários do post antigo são perdidos.

<!-- limit:publish_caption_silently_dropped -->
- **A legenda pode sumir sem aviso.** Permitido (confiança média). Um post pode ser publicado com sucesso e a legenda ser descartada sem aviso. Depois de publicar, sempre leia o post de volta e confira se a legenda realmente está lá.

<!-- limit:carousel_child_edit -->
- **Editar ou trocar um item de um carrossel.** Não permitido (confiança alta). Uma foto ou vídeo dentro de um carrossel não pode ser editado ou trocado sozinho. Só dá para apagar o carrossel inteiro e publicar de novo.

<!-- limit:correction_is_delete_and_republish -->
- **Corrigir uma publicação.** Permitido (confiança alta). A única forma de corrigir um post publicado é apagá-lo e publicar de novo. As curtidas e os comentários do post antigo são perdidos.

<!-- limit:resumable_upload -->
- **Enviar um vídeo direto ao Instagram.** Não verificado (confiança média). Enviar um vídeo direto ao Instagram sem o seu próprio bucket (envio retomável) só funciona para contas conectadas pelo Facebook, vem desligado por padrão e ainda não foi confirmado ao vivo.

<!-- limit:carousel_max_items -->
- **Tamanho do carrossel.** Permitido (confiança alta). Um carrossel pode ter até 10 fotos ou vídeos aqui. O Instagram pode permitir mais no futuro; este limite fica até ser confirmado em uma conta real.

<!-- limit:ai_label_read_back -->
- **Conferência do rótulo de IA e da legenda após publicar.** Permitido (confiança média). Depois de publicar, o post é lido de volta para conferir o rótulo de IA e a legenda, e o resultado é informado com clareza. O Instagram nem sempre devolve o rótulo.

### Apagar publicações

<!-- limit:carousel_child_delete -->
- **Apagar um item de um carrossel.** Não permitido (confiança alta). Uma imagem dentro de um carrossel não pode ser apagada sozinha. Só dá para apagar o carrossel inteiro.

<!-- limit:media_delete -->
- **Apagar uma publicação.** Não verificado (confiança média). O Instagram documenta a exclusão de um post só para algumas formas de conectar a conta, então pode falhar dependendo do seu tipo de login. Uma chamada real foi tentada (2026-11-27) e a Meta recusou por falta de permissão, então não está confirmado e não se deve contar com isso.

<!-- limit:media_delete_facebook_login -->
- **Apagar uma publicação (login pelo Facebook).** Não verificado (confiança média). Quando a sua conta está conectada pelo Facebook, o Instagram documenta apagar um post e isso precisa da permissão instagram_manage_contents. Uma chamada real foi tentada ao vivo (2026-11-27) e a Meta recusou porque o token não tinha essa permissão, então não está confirmado.

<!-- limit:media_delete_instagram_login -->
- **Apagar uma publicação (login pelo Instagram).** Não permitido (confiança média). Quando a sua conta está conectada com o login do Instagram, o Instagram não documenta apagar um post, então esta ferramenta recusa. Apague o post no app do Instagram.

### Comentários

<!-- limit:comment_edit -->
- **Editar um comentário.** Não permitido (confiança alta). Um comentário não pode ser editado. Para mudar uma resposta, apague-a e escreva uma nova. Um comentário também pode ser ocultado ou mostrado de novo.

<!-- limit:comment_reply_hide_delete_toggle -->
- **Responder, ocultar, mostrar ou apagar um comentário.** Permitido (confiança alta). Responder a um comentário, ocultá-lo ou mostrá-lo e apagá-lo são ações possíveis.

<!-- limit:comment_toggle -->
- **Ligar ou desligar os comentários de uma publicação.** Não verificado (confiança média). Ligar ou desligar os comentários de um post é documentado pelo Instagram, mas ainda não foi confirmado ao vivo. Não funciona para vídeos ao vivo.

<!-- limit:comment_reply_hidden -->
- **Responder a um comentário oculto.** Não permitido (confiança alta). Não dá para responder a um comentário oculto. Mostre-o primeiro e depois responda.

<!-- limit:comment_live_video -->
- **Comentários em vídeos ao vivo.** Não permitido (confiança alta). Comentários de vídeos ao vivo não podem ser tratados aqui. Use o app do Instagram.

<!-- limit:comment_hide_owner_comment -->
- **Ocultar o seu próprio comentário.** Não permitido (confiança alta). Os comentários da sua própria conta continuam sempre visíveis, mesmo que você tente ocultá-los.

<!-- limit:comment_moderation_live -->
- **Ferramentas de comentário em conta real.** Não verificado (confiança média). Responder a uma resposta foi feito a partir da documentação da Meta e nunca testado ao vivo. Responder a um comentário principal funcionou ao vivo (2026-11-23), ocultar e mostrar um comentário funcionou ao vivo (2026-11-24) e apagar um comentário funcionou ao vivo (2026-11-26), todos no Login do Facebook.

### Mensagens diretas

<!-- limit:dm_window_standard -->
- **Quando você pode responder uma mensagem.** Permitido (confiança alta). Você pode responder até 24 horas depois da última mensagem da pessoa.

<!-- limit:dm_human_agent -->
- **A janela de 7 dias para atendimento humano.** Não permitido (confiança alta). A janela de 7 dias para atendimento humano exige análise do app e verificação da empresa pela Meta, por isso não é oferecida.

<!-- limit:dm_ctd_ad -->
- **Janelas mais longas após anúncios.** Não permitido (confiança média). Janelas mais longas após anúncios não podem ser detectadas aqui, por isso não são usadas.

<!-- limit:private_reply -->
- **Mensagem privada em resposta a um comentário.** Não permitido (confiança alta). Mensagem privada em resposta a um comentário não é oferecida, porque chegaria a alguém que nunca escreveu para a conta.

<!-- limit:dm_last_20_messages -->
- **Quanto de uma conversa dá para ler.** Permitido (confiança alta). Só dá para ler as 20 mensagens mais recentes de uma conversa.

<!-- limit:dm_text_only -->
- **O que uma resposta pode conter.** Permitido (confiança alta). As respostas são só em texto, de até 1000 bytes. Fotos, cartões de link e voz não são enviados.

<!-- limit:dm_moves_to_general -->
- **Para onde a conversa vai depois da resposta.** Permitido (confiança média). Responder move a conversa para a pasta Geral da sua caixa de entrada do Instagram.

<!-- limit:dm_requests_30_days -->
- **Pedidos de mensagem antigos.** Permitido (confiança média). Pedidos de mensagem sem atividade há 30 dias deixam de aparecer.

<!-- limit:dm_standard_access_role_only -->
- **De quem você consegue ler mensagens.** Não verificado (confiança média). Enquanto o seu app da Meta não tiver Acesso Avançado, o Instagram pode deixar ler ou responder só mensagens de pessoas que têm uma função no app. Teste com uma segunda conta que tenha essa função.

<!-- limit:dm_unified_login_node -->
- **Ler mensagens numa conexão ligada ao Facebook.** Não verificado (confiança média). Ler mensagens em uma conexão ligada ao Facebook ainda não foi confirmado. Algumas conexões exigem um token de Página, que esta versão não aceita.

<!-- limit:dm_send_live -->
- **Responder uma mensagem em conta real.** Não verificado (confiança média). Responder uma mensagem foi feito a partir da documentação da Meta e nunca foi testado ao vivo em uma conta real.

## O que nunca foi testado ao vivo

Veja a [matriz de verificação](../VERIFIED.md) para o que tem teste ao vivo com data. Ainda não testado ao vivo: publicar um Reel por link ou de um arquivo local, publicar uma imagem ou um carrossel de arquivos locais, a rota de envio retomável, todas as ferramentas de mensagem direta, números e métricas (o token não tinha `instagram_manage_insights`), apagar um post (o token não tinha `instagram_manage_contents`, então a Meta recusou), os itens dentro de um carrossel, ligar ou desligar comentários de um post, o agendador com suspensão e despertar, a política de post perdido e a desinstalação do ajudante. Tudo o que está marcado [EXPERIMENTAL] ou "Não verificado" acima pode se comportar de outro jeito na sua conta, e quem responde pelo que faz com isso é você.

---

Instagram e Meta são marcas registradas da Meta Platforms, Inc.

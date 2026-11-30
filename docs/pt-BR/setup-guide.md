# Configurar a Meta à mão

> **Projeto não oficial. Sem vínculo, aprovação ou patrocínio da Meta Platforms, Inc.**

Este guia é para quem prefere fazer a parte da Meta por conta própria, ou não pode usar a configuração guiada (`feedhelm setup`, com o guia `feedhelm-connect` para o Claude no Chrome). Não precisa de código. Você vai clicar por telas do Instagram, do Facebook e do Meta for Developers e depois guardar dois segredos com um comando no seu próprio terminal.

Um aviso sincero: a Meta muda as telas e os nomes dos botões com frequência. Este guia descreve o que procurar pelo sentido. Se uma tela estiver diferente, confie na tela, não neste texto.

## Antes de começar

Reserve cerca de uma hora e um momento tranquilo. Deixe o celular por perto para os códigos de segurança. Instale antes a ferramenta, seguindo o [guia de instalação](install.md).

Marcadores usados abaixo: `<ig_handle>` é o seu nome de usuário no Instagram, `<page_name>` o nome da sua Página do Facebook, `<business_portfolio>` o nome do seu portfólio empresarial e `<app_id>` o número que a Meta dá ao seu app.

## Confirme que sua conta do Instagram é profissional

Abra o Instagram, vá em Configurações e veja o tipo de conta. Ela precisa ser **Comercial** (Empresa) ou **Criador de conteúdo**. Conta pessoal não funciona. Mudar é grátis e dá para voltar atrás. Siga as telas do Instagram e aceite os termos você mesmo.

## Página do Facebook

Dependendo do tipo de login que você escolher mais adiante, a conta do Instagram pode precisar estar ligada a uma Página do Facebook. Se você não tem uma Página, crie pela sua conta do Facebook: escolha um nome, uma categoria e uma descrição curta e ligue a Página à conta do Instagram nas configurações da Página. Crie a Página uma vez só e não repita.

## Conta de desenvolvedor

Entre no site Meta for Developers (developers.facebook.com) com a sua conta do Facebook. Na primeira vez, a Meta pede que você se registre como desenvolvedor e confirme um telefone ou e-mail. Os códigos e a aceitação dos termos são por sua conta.

## Portfólio empresarial

O tipo de login mais novo exige um portfólio empresarial (um espaço gratuito para os bens da sua empresa). Crie um nas configurações do Meta Business com o nome `<business_portfolio>`. Pode deixar sem verificar ("verificar depois"). Crie uma vez só.

## Criar o app

No Meta for Developers, crie **um** app. Escolha o caso de uso sobre gerenciar mensagens e conteúdo no Instagram (o texto muda; procure pelo sentido). Dê um nome simples e o seu e-mail de contato. Um app por pessoa basta. Se a criação parecer falhar, olhe a sua lista de apps antes de tentar de novo: criar vários apps de uma vez é justamente o que incomoda a Meta.

## Tipo de login e chave de usuário do sistema

Existem dois caminhos de login. O preferido usa uma **chave de usuário do sistema** (System User): esse tipo de chave não expira, então a conexão não quebra dois meses depois. Uma chave de curta duração serve para um primeiro teste, mas para de funcionar depois de um tempo.

No app, abra o produto Instagram e as configurações de login; nas configurações do Business, crie um usuário do sistema (System User), dê a ele o seu app e a sua conta do Instagram e escolha **Gerar token**. Você clica na tela de consentimento por conta própria. Não copie a chave para nenhum outro lugar além do campo oculto do passo "Guarde os segredos".

### Lições de uma sessão ao vivo (2026-11-21)

Isto foi visto uma vez; as telas da Meta mudam, então confie no que você vê. O que está marcado como NÃO VERIFICADO não foi testado.

- Para criar um usuário do sistema (System User), o app precisa pertencer ao **mesmo portfólio de negócios**. Se não pertencer, o botão Adicionar fica desativado, com uma dica dizendo que um app precisa fazer parte do portfólio. Adicionar um app a um portfólio é difícil de desfazer, então decida isso de propósito, e um assistente deve perguntar antes.
- O botão **Gerar token** dá um conjunto FIXO de permissões (observado em 2026-11-27: sem `instagram_manage_insights`, sem `instagram_manage_contents`); gerar de novo não inclui permissões adicionadas depois, e a Meta recusa apagar posts sem `instagram_manage_contents`. Como escolher as permissões é NÃO VERIFICADO; adicionar um app a um portfólio é difícil de desfazer, então pergunte à pessoa antes. Apagar no app do Instagram é o plano B manual.
- O botão **Gerar token** da página de configuração do Instagram no app **não** incluiu uma permissão recém-adicionada (`instagram_manage_insights`) em um token novo, mesmo depois de 4 regerações. Para escolher as permissões, um usuário do sistema no portfólio dono do app pode funcionar (NÃO VERIFICADO).
- Não gere tokens de novo e de novo: rajadas de atividade podem disparar a pausa de código `200` / `5258005` (veja o guia de problemas).
- A extensão Claude in Chrome pode se desconectar no meio da sessão. O guia então volta a passos manuais simples: ele diz o que clicar e você clica.
- Uma página pode aparecer acinzentada ou desativada enquanto ainda carrega. Espere, olhe de novo e não clique às cegas.
- Com o Unified login, os nomes de permissão no painel incluem as duas variantes, `instagram_*` e `instagram_business_*` (não totalmente verificado).

## Permissões por recurso

Peça só as permissões do que você vai ligar. Os nomes abaixo são os do login pelo Facebook; o caminho de login pelo Instagram acrescenta a palavra "business" (por exemplo `instagram_business_basic`).

- Ler sua conta, publicações e comentários: `instagram_basic`
- Métricas (números de alcance e engajamento): `instagram_manage_insights`
- Publicar fotos, carrosséis e Reels: `instagram_content_publish`
- Responder, ocultar ou apagar comentários: `instagram_manage_comments`
- Ler e responder mensagens diretas: `instagram_manage_messages`

Comece só com `instagram_basic`. Acrescente as outras depois, apenas quando você ligar esse recurso na configuração. Apagar uma publicação usa outra permissão e pode não funcionar em todos os caminhos de login; isso nunca foi testado ao vivo.

## Entre como testador do Instagram

Enquanto o seu app está em modo de desenvolvimento, ele só funciona para contas que têm uma função (role) no seu app. Nas funções do app, adicione a sua conta do Instagram `<ig_handle>` como **Testador do Instagram** (Instagram Tester). Depois abra o Instagram (Configurações, depois Apps e sites, depois Convites de testador) e aceite o convite você mesmo.

## Guarde os segredos

A sua chave de acesso e o segredo do app são segredos. **Nunca cole nenhum deles em um chat, em um e-mail nem em um arquivo de configuração do Claude.** Abra uma janela normal de terminal (não um chat) e rode estes dois comandos. Cada um mostra um campo oculto: cole o valor e aperte Enter. Nada aparece enquanto você cola; isso é normal.

```bash
feedhelm credentials set token
feedhelm credentials set app-secret
```

### Alternativa: copiar em vez de digitar

Você também pode **copiar** o valor na página da Meta (clique no botão Copiar da própria página) e rodar o mesmo comando com `--from-clipboard`:

```bash
feedhelm credentials set token --from-clipboard
feedhelm credentials set app-secret --from-clipboard
```

O comando lê a área de transferência sem mostrar, confere se parece uma credencial (e não, por exemplo, um comando copiado por engano), salva no chaveiro do sistema (ou em um arquivo `.env` privado) e depois **limpa a área de transferência**. Ele imprime "Salvo no chaveiro do sistema." e "A área de transferência foi limpa." e nunca o valor. Se a área de transferência não puder ser lida ou o valor parecer errado, nada é salvo e ela fica como estava. O campo oculto acima continua sendo o padrão.

### Deixar o assistente ajudar sem ver o segredo

Um modelo não consegue "esquecer" o que viu, então o desenho é que o assistente nunca guarda o segredo. Enquanto uma chave ou o segredo do app está na tela, o assistente espera e não olha a página. Você clica em **Copiar** você mesmo e avisa (por exemplo "copiei"); o assistente então roda o comando `--from-clipboard` e lê só a resposta mascarada. O segredo do app exige a sua própria senha para aparecer: você a digita, nunca o assistente.

O Claude Code pode pedir que você aprove a primeira chamada de uma ferramenta de escrita; essa pergunta é separada deste MCP e é você quem responde.

Ensaie antes com uma chave falsa: `feedhelm credentials rehearse --write-page` grava uma página local pequena com uma chave obviamente falsa e um botão Copiar. Abra, clique em Copiar, avise, e o assistente roda `feedhelm credentials rehearse` (não salva nada e limpa a área de transferência). Depois confirme que o valor falso nunca apareceu na conversa. Só então use as telas de verdade.

Limite honesto: ninguém pode garantir que uma ferramenta do navegador não anexe o conteúdo da página ao que o assistente recebe. Por isso existe o ensaio, e por isso um segredo que chegar à conversa é tratado como queimado: crie uma chave nova ou redefina o segredo do app e salve o novo. Outras duas ideias existem e não fazem parte do padrão: o assistente clicar em Copiar por você (pode não funcionar, porque navegadores podem recusar escrita na área de transferência vinda de um clique não humano; NÃO VERIFICADO) e um script da página enviar o valor a um receptor local (não construído, NÃO VERIFICADO, em geral bloqueado pela página).

Depois confira a conexão e faça uma checagem em linguagem simples:

```bash
feedhelm verify
feedhelm doctor
```

O seu `<app_id>` e o id do seu usuário no Instagram não são secretos; a configuração pede quando precisar.

## Armazenamento de mídia (opcional)

Para publicar a partir de arquivos do seu computador você também precisa de um bucket de armazenamento seu, que a configuração guiada pode criar com você. É opcional (links públicos funcionam sem ele) e pode custar dinheiro acima da faixa grátis da Cloudflare. Leia antes o [guia de armazenamento de mídia](media-storage.md).

## App Review e modo de desenvolvimento

O seu app fica em **modo de desenvolvimento**. Isso basta para a sua própria conta. Ele só funciona para contas que têm uma função (administrador, desenvolvedor ou testador) no seu próprio app. Contas que não são suas, sem função no seu app, precisam do **App Review da Meta**: a Meta tem de aprovar as permissões antes. O App Review não faz parte desta configuração, e quem responde às regras da Meta pela sua conta é você.

## Vá devagar

Faça os passos acima um de cada vez e dê pausas entre os que criam algo (Página, portfólio, app, funções, chave). Uma rajada de atividade pode fazer a Meta pausar a sua conta de desenvolvedor: o erro aparece como código 200 com subcódigo 5258005. Se acontecer, pare e siga os [passos de conta bloqueada e Confirmar conta](troubleshooting.md#conta-bloqueada-confirmar-conta): abra a página que a Meta indicar, escolha **Confirmar conta** (Confirm account), siga os passos e espere alguns minutos antes de tentar de novo. Não repita a mesma ação enquanto a pausa durar.

---

Instagram e Meta são marcas registradas da Meta Platforms, Inc.

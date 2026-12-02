# Armazenamento de mídia (opcional): seu próprio bucket no Cloudflare R2

> **Projeto não oficial. Sem vínculo, aval ou patrocínio da Meta Platforms, Inc.**

Esta página é só para quem quer publicar fotos, carrosséis ou Reels a partir de **arquivos do próprio computador**. Publicar a partir de links públicos funciona sem nada disso, então você pode pular esta página e voltar depois.

O Instagram só consegue buscar um arquivo em um endereço público da internet. Para publicar a partir de um arquivo, a ferramenta primeiro o envia para um bucket (um espaço de armazenamento) que é seu, entrega ao Instagram o endereço público e (se você deixar o padrão ligado) apaga o arquivo depois. A configuração guiada (`feedhelm setup`, com o guia `feedhelm-connect` para o Claude no Chrome) pode te levar passo a passo na criação desse bucket.

## O que foi conferido e o que não foi

- A rota (um bucket do Cloudflare R2 com endereço público, usada para publicar uma foto, um carrossel e um Reel a partir de arquivos locais) foi usada ao vivo pelo dono do projeto em 2026-11-30. Veja a [matriz de verificados](../VERIFIED.md).
- Esta etapa guiada foi executada ao vivo pelo dono em 2026-12-02, no painel da Cloudflare em inglês, em uma conta que já tinha o R2 ativo, então nenhum cartão foi pedido. Entrar, bucket, endereço público, token de API, salvar as chaves e um envio, leitura pública e exclusão de verdade funcionaram, e um token limitado a um bucket foi recusado em outro bucket.
- **Não verificado:** os nomes dos menus em português, se uma conta nova em folha precisa de cartão, um domínio próprio, a regra de ciclo de vida e uma execução por uma pessoa não técnica.
- Os passos abaixo seguem a documentação em inglês da Cloudflare e o uso ao vivo do dono. Esta etapa guiada **não** foi testada do começo ao fim com uma pessoa não técnica, e os **nomes dos menus em português do painel da Cloudflare não foram conferidos**. A Cloudflare muda as telas: confie na tela mais do que nesta página e peça ao assistente que descreva o que está vendo.

## Quanto custa, com honestidade

- O R2 tem uma faixa grátis: 10 GB de armazenamento, limites mensais de operações e downloads grátis (veja a página de preços do R2 na documentação da Cloudflare). Alguns posts por dia ficam muito longe do limite.
- Acima da faixa grátis ele cobra, e **não tem teto de gasto próprio**. Também pode pedir um cartão de pagamento quando você ativa o R2. Dar ou não o cartão é decisão sua. Se não quiser, pule esta página: links públicos continuam funcionando.

## Antes de começar

- Instale a ferramenta com o complemento `s3`, como o [guia de instalação](install.md) explica, senão as ferramentas de arquivo respondem que falta o complemento.
- Tenha uma conta na Cloudflare ou esteja pronto para criar uma. Você digita todo login, senha, código 2FA, CAPTCHA e dado de cartão. O assistente espera e nunca vê nada disso.
- Marcadores usados abaixo: `<bucket_name>` é o nome do bucket, `<account_id>` o ID da conta Cloudflare e `<public_url>` o endereço público do bucket.

## 1. Entrar ou criar a conta

Abra o painel da Cloudflare. Entre, ou crie uma conta e confirme o seu e-mail. **O assistente para aqui** até você dizer que terminou.

## 2. Abrir o R2

No menu do painel abra Storage and databases (armazenamento e bancos de dados) e depois R2. Se o R2 pedir para ativar um plano, **o assistente para**: qualquer cartão ou dado de cobrança é digitado só por você.

## 3. Criar o bucket

Escolha um nome só com letras minúsculas, números e hífens (de 3 a 63 caracteres), por exemplo `feedhelm-media-` seguido de seis caracteres aleatórios. O assistente sugere um nome e você aprova. Os padrões do formulário (localização Automatic, classe Standard) estão certos; mantenha-os e escolha nenhuma jurisdição. Crie um bucket só.

## 4. Ligar o endereço público

Abra as configurações do bucket e ative o endereço público de desenvolvimento (`r2.dev`). A Cloudflare abre uma janela que pede que você **digite uma palavra de confirmação** (`allow`) para permitir o acesso público: você digita, o assistente nunca. Depois anote o endereço público `<public_url>`.

Conheça os limites desse endereço: ele é para desenvolvimento, tem limite de requisições e não tem cache. Para alguns posts por dia costuma funcionar, mas não é garantido, e qualquer coisa no bucket pode ser lida por quem tiver o link. Um domínio próprio na Cloudflare é o endereço melhor para depois; ele exige um domínio seu e não é tratado aqui.

## 5. Achar o ID da conta

O ID da conta não é segredo. Ele aparece no painel (por exemplo na visão geral do R2, ao lado dos detalhes da conta). O endereço S3 é `https://<account_id>.r2.cloudflarestorage.com`; o cartão General do bucket também o mostra.

## 6. Criar o token de API

No R2 abra a página API Tokens e escolha Create Account API token. Os padrões do formulário são inseguros, então ajuste de propósito:

- Permissão: o formulário vem com "Object Read only". Troque para **Object Read & Write**, a permissão chamada Object Read and Write neste guia (leitura e escrita de objetos; nunca Admin).
- Escopo: o formulário vem com "Apply to all buckets". Troque para **Apply to specific buckets only** e escolha o único bucket que você criou.
- Deixe TTL e filtro de endereço IP como estão, a menos que saiba que precisa deles.

O assistente lê essas escolhas de volta e espera o seu sim explícito antes do clique final em criar.

**O assistente para na tela que mostra as chaves.** Ela mostra três valores:

1. **Token value**: um token de API da Cloudflare. Você **não** precisa dele. Não copie nem salve; ignore.
2. **Access Key ID**: 32 caracteres hexadecimais. Necessário.
3. **Secret Access Key**: 64 caracteres hexadecimais. Necessária, e aparece uma única vez.

## 7. Salvar as chaves sem o assistente ver

Enquanto as chaves estão na tela, o assistente não olha a página. Você clica em Copiar ao lado do Access Key ID (não do Token value) e diz "copiei"; o assistente roda o primeiro comando abaixo e lê só a resposta mascarada. Depois você faz o mesmo com a Secret Access Key (de novo, não o Token value):

```bash
feedhelm credentials set s3-access-key-id --from-clipboard
feedhelm credentials set s3-secret-access-key --from-clipboard
```

O comando confere o formato sem nunca mostrar o valor. Se um Access Key ID não tiver 32 caracteres hexadecimais, ou uma Secret Access Key não tiver 64, ele diz "isto não parece uma chave do R2 (esperado: N caracteres hexadecimais)" e não salva nada; um valor que parece um token da Cloudflare é apontado como provavelmente o Token value. Se o seu armazenamento não é o Cloudflare R2, rode o comando no seu próprio terminal com `--any-provider` para pular essa conferência.

Você também pode rodar os mesmos comandos sem `--from-clipboard` no seu próprio terminal e colar o valor no campo escondido. Se uma chave aparecer em algum chat, apague esse token no painel, crie outro e salve as chaves novas. Ensaie a passagem antes com o token falso (`feedhelm credentials rehearse --write-page`, veja o [guia de configuração](setup-guide.md)). O ensaio não inclui esta etapa: não existe página falsa de bucket.

## 8. Salvar os outros três valores

Eles não são segredo, mas são salvos com a mesma família de comandos (não existe opção que receba o valor). Copie cada um e rode o comando dele:

```bash
feedhelm credentials set s3-bucket --from-clipboard
feedhelm credentials set media-base-url --from-clipboard
feedhelm credentials set s3-endpoint --from-clipboard
```

Os valores são, na ordem, `<bucket_name>`, `<public_url>` (https, sem nome de arquivo) e `https://<account_id>.r2.cloudflarestorage.com`.

## 9. Conferir

```bash
feedhelm doctor
```

Passar significa que os cinco valores estão salvos e o endereço público parece válido. Um aviso sobre o endereço `r2.dev` é esperado (veja o passo 4). A conferência não faz chamada à Cloudflare, então não prova que um envio funciona: o primeiro envio de verdade acontece quando você publica um arquivo, e a ferramenta sempre mostra antes uma simulação. Se algo faltar, a conferência diz qual comando rodar. Para pular a etapa durante o `feedhelm setup`, responda não: ele avisa que o armazenamento de mídia não está configurado e que publicar a partir de links públicos continua funcionando.

Opcional: nas configurações do bucket você pode criar uma regra de ciclo de vida que apaga arquivos antigos depois de alguns dias (de 7 a 30 é razoável). Apagar cedo demais pode quebrar um post que ainda está sendo preparado.

---

Instagram e Meta são marcas registradas da Meta Platforms, Inc.

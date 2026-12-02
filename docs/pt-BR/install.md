# Instalar o feedhelm

> **Projeto não oficial. Sem vínculo, aprovação ou patrocínio da Meta Platforms, Inc.**

Esta página coloca a ferramenta no seu computador. Leva cerca de dez minutos. Você não precisa saber programar, mas vai digitar alguns comandos numa janela de terminal (no Mac: o aplicativo chamado Terminal).

**Situação:** o pacote está no PyPI como `feedhelm-mcp` (primeira versão em 2026-11-28), então dá para rodá-lo com uma única linha de `uvx` depois de instalar o uv. Você também pode instalá-lo como um comando permanente, ou gerá-lo você mesmo a partir de uma cópia do código ou de um arquivo wheel (um único arquivo instalável). Todos os jeitos estão abaixo.

## Requisitos

- Um computador Mac, Windows ou Linux. Os posts agendados (o ajudante em segundo plano) só têm instalação pronta para macOS por enquanto.
- Python 3.12 ou mais novo. Você não precisa instalar à mão: a ferramenta chamada uv cuida disso.
- Uma conta profissional do Instagram (Comercial ou Criador de conteúdo) ligada a uma Página do Facebook. Se você ainda não tem, o [guia de configuração na Meta](setup-guide.md) leva você passo a passo.

## Instalar o uv

O uv é um programa pequeno que instala e executa ferramentas em Python. Siga as instruções oficiais para o seu sistema: [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/). Depois feche e abra o terminal de novo e confira:

```bash
uv --version
```

## Instalar o feedhelm

Escolha um jeito.

**Jeito 1: pelo PyPI (recomendado).** Nada para baixar à mão. Rode sob demanda com `uvx`, ou instale o comando `feedhelm` uma vez:

```bash
uvx --with keyring --from feedhelm-mcp feedhelm setup
uv tool install --with keyring feedhelm-mcp
```

Arquivos do seu computador (`publish_image_file`, `publish_carousel_file`, `publish_reel_file`, `publish_story_file`) também precisam do complemento opcional de upload e do seu próprio bucket de armazenamento. Para isso, troque `feedhelm-mcp` por `'feedhelm-mcp[s3]'` nos comandos acima (por exemplo `uvx --with keyring --from 'feedhelm-mcp[s3]' feedhelm serve`). Se você só publica a partir de links públicos, a forma simples basta, e o `feedhelm doctor` avisa quando o complemento está faltando. A configuração guiada pode criar esse bucket com você; veja [armazenamento de mídia](media-storage.md) (opcional, pode custar dinheiro acima da faixa grátis).

**Jeito 2: a partir de uma cópia do código.** Baixe ou clone o projeto para uma pasta e instale a partir dela. `/CAMINHO/ABSOLUTO/PARA/feedhelm-mcp` representa o caminho completo da pasta.

```bash
uv tool install /CAMINHO/ABSOLUTO/PARA/feedhelm-mcp
```

**Jeito 3: a partir de um wheel.** Dentro da pasta do projeto, gere o wheel e instale o arquivo criado na pasta `dist`.

```bash
uv build --wheel
uv tool install /CAMINHO/ABSOLUTO/PARA/dist/feedhelm_mcp-0.1.1-py3-none-any.whl
```

Os jeitos 1 (a linha `uv tool install`), 2 e 3 instalam um comando chamado `feedhelm`. O nome do pacote é `feedhelm-mcp`; o nome puro `feedhelm` não é o pacote deste projeto, então nunca instale só por esse nome.

## Conferir se funciona

```bash
feedhelm version
```

Você deve ver um número de versão. Se o terminal disser que não achou o comando, feche e abra o terminal de novo, ou rode `uv tool update-shell` e abra um terminal novo.

## Próximo passo

Rode a configuração guiada. Ela conversa com você em linguagem simples, pergunta antes de mudar qualquer coisa e nunca pede que você digite um segredo num chat:

```bash
feedhelm setup
```

Depois conecte o seu assistente seguindo [Conectar ao Claude](claude-config.md). Se algo falhar, o final da mensagem de erro costuma dizer o que fazer; a ferramenta também tem o `feedhelm doctor`, uma checagem que explica os problemas em palavras simples.

---

Instagram e Meta são marcas registradas da Meta Platforms, Inc.

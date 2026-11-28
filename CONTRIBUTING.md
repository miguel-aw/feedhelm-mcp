# Contributing

> **Unofficial project. Not affiliated with, endorsed by or sponsored by Meta Platforms, Inc.**

Thank you for wanting to help. This page is in English first; the same content in Brazilian Portuguese is in the [Português (Brasil)](#português-brasil) section below. Contributions in either language are welcome.

## Before you start

- **Security problems** do not go in public issues. Follow [SECURITY.md](SECURITY.md) and use private vulnerability reporting.
- **Never paste** access tokens, app secrets, account ids, handles, emails or screenshots that show personal data into an issue, a pull request or a discussion. Use placeholders such as `<ig_handle>` or `<account_id>`. The output of `feedhelm doctor` is already redacted and is safe to share.
- Maintainers moderate issues, pull requests and discussions. Be kind and stay on topic; we may edit or remove content that is abusive or contains personal data.
- By contributing you agree that your work is released under the MIT license (see [LICENSE](LICENSE)).

## Set up

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```bash
make install   # install the locked dependencies
make hooks     # install the pre-commit hook that scans for secrets and personal data
```

## Checks before a pull request

```bash
make check       # lint, tests and the secret / personal-data scan
make typecheck   # mypy
make scan        # the denylist scan on its own
```

All three must pass. `make fmt` fixes formatting.

## Ground rules

- **Tests use fakes only.** The Graph API is faked with respx. No test may use a real token, a real account or a real network host, and no test may send a real write. Never put a real credential in a fixture.
- **No `print` on the server.** Standard output is the MCP protocol channel; log to standard error through the project's redacting logger.
- **Words for users live in the message catalog**, in English and Brazilian Portuguese together. Do not hard-code user-facing text.
- **Docs come in pairs.** Every page in `docs/en` has a page with the same file name in `docs/pt-BR`, written natively and not machine-translated. The README has a pt-BR twin, `README.pt-BR.md`. Tests keep the pairs in step (same sections, same code blocks, same links).
- **Be honest about what is verified.** If a feature was never tried on a real account, it stays marked [EXPERIMENTAL] and the [verified matrix](docs/VERIFIED.md) says so.
- **Keep Meta's rules in mind.** Do not add bulk actions, follows, cold messages or anything that could look like automation abuse.
- **Do not add dependencies lightly.** A new dependency needs a clear reason in the pull request.

## Pull requests

Describe what changed and why, keep the change small, and fill in the pull request checklist. Please add or update the tests and both language versions of any docs you touch.

## For maintainers

The release steps are in [docs/RELEASE.md](docs/RELEASE.md).

---

Instagram and Meta are trademarks of Meta Platforms, Inc.

## Português (Brasil)

> **Projeto não oficial. Sem vínculo, aprovação ou patrocínio da Meta Platforms, Inc.**

Obrigado por querer ajudar. Contribuições em português ou em inglês são bem-vindas.

### Antes de começar

- **Problemas de segurança** não vão em issues públicas. Siga o [SECURITY.md](SECURITY.md) e use o relato privado de vulnerabilidades.
- **Nunca cole** chaves de acesso, segredos do app, números de conta, nomes de usuário, e-mails ou capturas de tela com dados pessoais em uma issue, pull request ou discussão. Use marcadores como `<ig_handle>` ou `<account_id>`. A saída de `feedhelm doctor` já vem sem segredos e pode ser compartilhada.
- Os mantenedores moderam issues, pull requests e discussões. Seja gentil e fique no assunto; podemos editar ou remover conteúdo abusivo ou com dados pessoais.
- Ao contribuir, você concorda que seu trabalho seja distribuído sob a licença MIT (veja [LICENSE](LICENSE)).

### Preparar o ambiente

Você precisa do Python 3.12 ou mais novo e do [uv](https://docs.astral.sh/uv/).

```bash
make install   # install the locked dependencies
make hooks     # install the pre-commit hook that scans for secrets and personal data
```

### Verificações antes de um pull request

```bash
make check       # lint, tests and the secret / personal-data scan
make typecheck   # mypy
make scan        # the denylist scan on its own
```

Os três precisam passar. `make fmt` arruma a formatação.

### Regras básicas

- **Os testes usam só simulações.** A Graph API é simulada com respx. Nenhum teste pode usar uma chave real, uma conta real ou um servidor real, e nenhum teste pode enviar uma alteração de verdade. Nunca ponha uma credencial real em um arquivo de teste.
- **Nada de `print` no servidor.** A saída padrão é o canal do protocolo MCP; registre em erro padrão pelo registrador do projeto, que remove segredos.
- **Os textos para o usuário ficam no catálogo de mensagens**, em inglês e português do Brasil juntos. Não escreva texto de usuário direto no código.
- **A documentação vem em pares.** Cada página de `docs/en` tem uma página com o mesmo nome em `docs/pt-BR`, escrita de forma nativa e sem tradução automática. O README tem o par `README.pt-BR.md`. Os testes mantêm os pares alinhados (mesmas seções, mesmos blocos de código, mesmos links).
- **Seja honesto sobre o que foi verificado.** Se um recurso nunca foi testado em uma conta real, ele continua marcado como [EXPERIMENTAL] e a [matriz de verificação](docs/VERIFIED.md) diz isso.
- **Lembre das regras da Meta.** Não acrescente ações em massa, seguir, mensagens frias nem nada que pareça abuso de automação.
- **Não acrescente dependências à toa.** Uma dependência nova precisa de um bom motivo no pull request.

### Pull requests

Descreva o que mudou e por quê, mantenha a mudança pequena e preencha a lista do pull request. Inclua ou atualize os testes e as duas versões de idioma de qualquer documentação que você mexer.

### Para mantenedores

Os passos de uma versão estão em [docs/RELEASE.md](docs/RELEASE.md).

---

Instagram e Meta são marcas registradas da Meta Platforms, Inc.

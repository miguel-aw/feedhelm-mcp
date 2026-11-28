# Release checklist

> **Unofficial project. Not affiliated with, endorsed by or sponsored by Meta Platforms, Inc.**

This page is for maintainers. It lists, in order, what to do before a version goes public. Nothing in it publishes by itself: no make target pushes, creates a repository or uploads a package. Those steps are done by a maintainer, by hand, after an explicit decision. The page is written in English first; the Portuguese version is in the [Português (Brasil)](#português-brasil) section below.

Placeholders: `<release_dir>` is an empty folder outside this repository, `<public_name>` is the name shown on commits, `<noreply_email>` is the GitHub noreply address of the account that will own the repository.

## Before you start

- Install gitleaks (macOS: `brew install gitleaks`; other systems: see the [gitleaks project](https://github.com/gitleaks/gitleaks)). The release scan **fails** without it, on purpose: a missing scanner never counts as a clean scan.
- Copy `.denylist.example` to `.denylist.local` and list your private terms (full names, handles, project names, ids), one per line. The file is ignored by git and never leaves your computer. The release scan fails without it too.
- Confirm `.gitleaks.toml` works with the gitleaks you installed: `gitleaks dir . --config .gitleaks.toml --redact --no-banner`.

## The checklist

1. **Version.** Set the version in `pyproject.toml`, and give the new section of [CHANGELOG.md](../CHANGELOG.md) its date.
2. **Checks.** Run `make check`, `make typecheck` and `make package-check`. All must pass.
3. **Build the release tree.** First release: `make release OUT=<release_dir> NAME=<public_name> EMAIL=<noreply_email>`. Later releases: `uv run python scripts/build_release.py update --repo <public_clone> --name <public_name> --email <noreply_email>`. The tree is built from committed files only, with a fresh history of one commit, and it never contains planning notes, private briefs, local denylists or tool settings.
4. **Review.** Read the manifest the script prints and open the tree. Check that the single commit uses the noreply identity and a UTC date.
5. **Scan.** `make release-scan OUT=<release_dir>` must finish with "all scans clean". It checks the tree, the history and the built source package with your private terms and with gitleaks, and keeps its reports out of both repositories.
6. **Package.** Inside `<release_dir>` run `uv build`, then `uv publish --dry-run`, then `uvx --from twine==7.0.0 twine check dist/*`. Look at the [twine package page](https://pypi.org/project/twine/) first to confirm it is the project you expect.
7. **Push.** Only after an explicit yes from the maintainers. Push from `<release_dir>`, never from the development repository.
8. **Publish.** Use a short-lived PyPI token (or trusted publishing) with two-factor authentication on the account, and delete the token afterwards. Check first that the distribution name `feedhelm-mcp` is still free.
9. **Smoke test in a clean environment.** Use an empty temporary home folder and no cache, for example `HOME=<temp_dir> uvx --isolated --no-cache --from feedhelm-mcp feedhelm version`, then run the guided setup in practice mode: `HOME=<temp_dir> uvx --isolated --no-cache --from feedhelm-mcp feedhelm setup --dry-run`.
10. **Trial by a non-technical person.** Have someone who does not code follow the install and setup guides from the start, in their own language, without help. Write down every place they got stuck and fix the docs.
11. **Pending live verification.** Read [VERIFIED.md](VERIFIED.md). Every tool whose row is not "works" stays labelled [EXPERIMENTAL] and the release notes must say so. A label comes off only after a real, dated test on a real account.

Never skip a failing scan. If a scan reports something, fix the cause (remove the data, rewrite the history by building again) and run the scan from the start.

---

Instagram and Meta are trademarks of Meta Platforms, Inc.

## Português (Brasil)

> **Projeto não oficial. Sem vínculo, aprovação ou patrocínio da Meta Platforms, Inc.**

Esta página é para mantenedores. Ela lista, em ordem, o que fazer antes de uma versão ficar pública. Nada aqui publica sozinho: nenhum alvo do make envia código, cria repositório ou sobe pacote. Esses passos são feitos por um mantenedor, à mão, depois de uma decisão explícita.

Marcadores: `<release_dir>` é uma pasta vazia fora deste repositório, `<public_name>` é o nome que aparece nos commits e `<noreply_email>` é o endereço noreply do GitHub da conta que será dona do repositório.

### Antes de começar

- Instale o gitleaks (macOS: `brew install gitleaks`; outros sistemas: veja o [projeto gitleaks](https://github.com/gitleaks/gitleaks)). A verificação de release **falha** sem ele, de propósito: um verificador ausente nunca conta como verificação limpa.
- Copie `.denylist.example` para `.denylist.local` e liste seus termos privados (nomes completos, perfis, nomes de projetos, números), um por linha. O arquivo é ignorado pelo git e nunca sai do seu computador. A verificação de release também falha sem ele.
- Confirme que o `.gitleaks.toml` funciona com o gitleaks que você instalou: `gitleaks dir . --config .gitleaks.toml --redact --no-banner`.

### A lista

1. **Versão.** Defina a versão no `pyproject.toml` e ponha a data na nova seção do [CHANGELOG.md](../CHANGELOG.md).
2. **Verificações.** Rode `make check`, `make typecheck` e `make package-check`. Todas precisam passar.
3. **Monte a árvore do release.** Primeira versão: `make release OUT=<release_dir> NAME=<public_name> EMAIL=<noreply_email>`. Versões seguintes: `uv run python scripts/build_release.py update --repo <public_clone> --name <public_name> --email <noreply_email>`. A árvore é montada só com arquivos já commitados, com um histórico novo de um commit, e nunca contém anotações de planejamento, resumos privados, listas locais de termos nem configurações de ferramentas.
4. **Revisão.** Leia a lista que o script mostra e abra a árvore. Confira que o único commit usa a identidade noreply e uma data em UTC.
5. **Verificação.** `make release-scan OUT=<release_dir>` precisa terminar com "all scans clean". Ela confere a árvore, o histórico e o pacote de código gerado, com seus termos privados e com o gitleaks, e mantém os relatórios fora dos dois repositórios.
6. **Pacote.** Dentro de `<release_dir>` rode `uv build`, depois `uv publish --dry-run`, depois `uvx --from twine==7.0.0 twine check dist/*`. Veja antes a [página do pacote twine](https://pypi.org/project/twine/) para confirmar que é o projeto esperado.
7. **Envio.** Só depois de um sim explícito dos mantenedores. Envie a partir de `<release_dir>`, nunca do repositório de desenvolvimento.
8. **Publicação.** Use uma chave do PyPI de curta duração (ou publicação confiável) com verificação em duas etapas na conta, e apague a chave depois. Confira antes que o nome de distribuição `feedhelm-mcp` ainda está livre.
9. **Teste em ambiente limpo.** Use uma pasta pessoal temporária vazia e nenhum cache, por exemplo `HOME=<temp_dir> uvx --isolated --no-cache --from feedhelm-mcp feedhelm version`, e depois rode a configuração guiada em modo de ensaio: `HOME=<temp_dir> uvx --isolated --no-cache --from feedhelm-mcp feedhelm setup --dry-run`.
10. **Teste com uma pessoa não técnica.** Peça a alguém que não programa para seguir os guias de instalação e configuração desde o começo, no idioma dela, sem ajuda. Anote cada ponto em que travou e corrija a documentação.
11. **Verificação ao vivo pendente.** Leia o [VERIFIED.md](VERIFIED.md). Toda ferramenta cuja linha não diga "funciona" continua com o rótulo [EXPERIMENTAL], e as notas da versão precisam dizer isso. O rótulo só sai depois de um teste real, com data, em uma conta real.

Nunca ignore uma verificação que falhou. Se ela apontar algo, corrija a causa (remova o dado, monte de novo para reescrever o histórico) e rode a verificação desde o começo.

---

Instagram e Meta são marcas registradas da Meta Platforms, Inc.

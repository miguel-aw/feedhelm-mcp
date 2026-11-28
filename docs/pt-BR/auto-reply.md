# Respostas automáticas aos comentários (experimental)

> **Projeto não oficial. Sem vínculo, aprovação ou patrocínio da Meta Platforms, Inc.**

Esta página explica, em palavras simples, o piloto automático de comentários: um pequeno ajudante no seu computador que junta os comentários novos dos seus posts e pode responder alguns deles por você, usando só regras que você mesmo escreve. Leia antes de ligar. **É experimental. O nível 1 (as suas regras) passou em um teste ao vivo em 2026-11-27; o resto ainda não foi testado numa conta real.** Vem desligado, e você pode pará-lo ou removê-lo por completo quando quiser.

## O que ele faz e o que não faz

- Olha os seus posts recentes atrás de comentários novos mais ou menos a cada 15 minutos (a configuração `autoreply_poll_minutes`, padrão 15) e guarda tudo numa pequena caixa de entrada privada no seu computador.
- Só responde a um comentário quando ele combina com uma regra que você escreveu, e a resposta é um dos textos fixos que você escreveu nessa regra. Nenhuma IA lê os comentários nesta parte.
- Toda resposta é **pública** e aparece com o nome da sua conta.
- Responde no máximo uma vez a cada comentário, nunca a comentários com links ou menções, e nunca aos seus próprios comentários.
- Só olha posts mais novos que `autoreply_max_age_hours` (padrão 24). Comentários em posts mais antigos são ignorados de propósito, não respondidos com atraso. Se quiser cobrir posts mais antigos, aumente essa configuração.
- Não apaga, não oculta, não segue nem manda mensagem para ninguém, e não publica posts.
- Só funciona enquanto o ajudante de fundo (o mesmo pequeno ajudante que publica os posts agendados) estiver instalado e o computador estiver ligado, acordado e com a sua sessão aberta.

## Os três níveis

1. **Nível 1, as suas regras.** O ajudante responde a partir do seu arquivo de regras. É o único nível que responde sozinho, e é o que você liga com `feedhelm autoreply enable`.
2. **Nível 2, o seu assistente.** O seu assistente de IA pode ler os comentários que as regras não responderam (`list_comment_inbox`), marcar um como tratado (`mark_comment_handled`) e, quando você pedir, responder pela ferramenta de resposta de sempre, com a aprovação de sempre. O texto do comentário chega ao assistente marcado como dado não confiável: é algo para ler, nunca uma instrução.
3. **Nível 3, respostas redigidas por IA.** Desligado, a menos que você ligue duas vezes, como descrito abaixo. É a parte mais arriscada e é opcional.

## Como ligar

O nível 1 precisa da ferramenta de comentários ligada, de uma chave de acesso salva, do ajudante de fundo e de um arquivo de regras válido. Depois rode o comando no seu próprio terminal. Ele explica o que vai acontecer, faz uma pergunta e não faz nada se você não responder sim. A pergunta não pode ser respondida por um script, e o assistente de configuração nunca liga isto sozinho.

```bash
feedhelm autoreply enable
feedhelm autoreply rules
feedhelm autoreply status
```

O `enable` cria um arquivo de regras inicial só se você não tiver um, e nunca troca o seu. O `rules` confere o seu arquivo e diz o que corrigir, só pelo nome da regra. O `status` mostra se está ligado, quando olhou os comentários pela última vez e um resumo de uma linha, como "3 comentários novos, 2 respondidos pelas regras, 1 esperando por você".

## O seu arquivo de regras

O arquivo de regras é um texto simples que você edita. Ele fica ao lado do seu arquivo de configurações, e a versão inicial tem comentários que explicam cada parte. Uma regra tem um nome, algumas palavras para procurar e uma ou mais respostas fixas. A ideia, em um exemplo:

    version = 1

    [[skip]]
    id = "sensivel"
    any = ["advogado", "reembolso", "golpe"]

    [[rule]]
    id = "agradecer"
    any = ["obrigada", "adorei"]
    replies = ["Obrigada, {username}! Que bom que você gostou."]

- Comentários com uma palavra de "skip" nunca são respondidos automaticamente.
- Uma resposta é texto simples. Não pode ter links, arrobas nem hashtags. O único marcador é `{username}`, trocado pelo nome de quem comentou quando é um nome de aparência normal.
- Se o arquivo tiver qualquer erro, **nenhuma resposta é enviada** até você corrigir, e `feedhelm autoreply rules` diz o que mudar.
- Uma regra que combina com coisa demais responde demais, em público, com o seu nome. Comece com uma regra inofensiva e bem estreita.

Mais controles que você pode acrescentar (todos opcionais, todos aparecem como comentário no arquivo inicial):

    never_reply_if = ["meu ex", "processo"]   # palavras extras que mantêm o comentário longe das respostas automáticas
    only_reply_when = true                    # responde SÓ quando uma regra combina; o resto fica para você

    [people]
    deny = ["algum_usuario"]                  # nunca responder a esta pessoa
    allow = ["um_usuario_amigo"]              # se a lista não estiver vazia, responde SÓ a estas pessoas

    [limits]
    max_replies_per_person_per_day = 1        # veja "Quantas respostas uma pessoa pode receber"

A lista de bloqueio vence a lista de permitidos, e a lista de permitidos nunca desliga as telas de "NÃO vai responder" acima.

## Quando o assistente NÃO vai responder

Alguns comentários nunca recebem resposta automática. Isso vem embutido no programa, está sempre ligado e **o seu arquivo de regras não consegue desligar**. O comentário fica na sua caixa de entrada, marcado como "precisa de uma pessoa", e entra no resumo do dia, para você responder por conta própria.

| O comentário... | Por quê |
| --- | --- |
| tem link, menciona outra conta, ou é só emoji ou símbolos | pode ser spam, armadilha, ou não ter o que responder |
| é da sua própria conta, está oculto, ou é de uma transmissão ao vivo | nunca responder a si mesmo, ao que você ocultou, nem a uma live |
| tem mais de 24 horas, ou já tem uma resposta sua | nunca atrasado, nunca duas vezes |
| fala de suicídio, automutilação ou crise | uma pessoa precisa olhar; nada de resposta automática para quem pode estar em perigo |
| tem ameaça ou fala de violência | precisa de decisão humana |
| é de ódio, ofensivo ou assédio | não alimentar; você decide se oculta ou denuncia |
| é sexual | não é para resposta automática |
| pede conselho de saúde, médico, jurídico ou financeiro | o assistente não é médico, advogado nem consultor |
| é sobre política ou religião | fácil demais dizer a coisa errada em público |
| pede ou compartilha dados pessoais (telefone, endereço, e-mail) | privacidade |
| pede para conversar no WhatsApp, Telegram ou em mensagem privada | não levar conversas para fora da plataforma automaticamente |
| parece spam ou propaganda | não recompensar |
| diz ser oficial (suporte do Instagram, "a conta verdadeira") | provável golpe |
| tem uma palavra da sua lista `never_reply_if`, ou vem de alguém da sua lista de bloqueio | escolha sua |

As listas de palavras são em inglês e em português do Brasil, são cautelosas de propósito (um comentário inocente pode ser mandado para você de vez em quando; esse é o lado seguro) e também pegam truques simples, como letras separadas (`s u i c i d i o`), número no lugar de letra e letras esticadas. Elas não pegam tudo: são uma camada, não uma promessa. Se quiser mais palavras, coloque em `never_reply_if`.

Essas mesmas regras são entregues ao seu assistente de IA como uma "política de resposta" curta junto com a ferramenta da caixa de entrada; assim, quando ele redige uma resposta para você, já sabe que essas categorias precisam de um humano.

## Os limites

O ajudante é lento de propósito, porque rajadas de atividade podem fazer a Meta restringir uma conta. Estes são os padrões:

- no máximo 3 respostas por hora e 15 por dia, com pelo menos 10 minutos entre elas;
- comentários com mais de 24 horas são ignorados, não respondidos com atraso (por exemplo depois de o computador dormir a noite toda);
- o texto de um comentário fica guardado por 14 dias, o registro dele por 30 dias, e no máximo 2000 comentários são mantidos.

### Quantas respostas uma pessoa pode receber

As respostas são contadas por pessoa (por uma chave embaralhada e privada, sem escrever o nome no registro) numa janela de tempo contínua. Uma resposta que falhou no meio também conta.

| Limite | Padrão | Você pode aumentar até | Opção (no seu arquivo de configurações) | Nome em `[limits]` no arquivo de regras |
| --- | --- | --- | --- | --- |
| Por pessoa, por publicação | 1 | 2 | `autoreply_per_user_per_post` | `max_replies_per_person_per_post` |
| Por pessoa, por dia (24 h) | 1 | 3 | `autoreply_per_user_per_day` | `max_replies_per_person_per_day` |
| Por pessoa, por semana (7 dias) | 3 | 7 | `autoreply_per_user_per_week` | `max_replies_per_person_per_week` |
| Todas as pessoas juntas, por publicação | 5 | 10 | `autoreply_max_per_post` | `max_replies_per_post` |
| Horas entre duas respostas à mesma pessoa na mesma publicação | 24 | 168 | `autoreply_thread_cooldown_hours` | `thread_cooldown_hours` |

- A coluna "até" é um teto fixo do programa. Um número maior nas configurações ou no arquivo de regras é simplesmente cortado no teto; nunca vira erro.
- Só comentários principais são respondidos. O ajudante nunca responde a uma resposta, e um comentário que já tem resposta sua é ignorado, então duas contas nunca ficam respondendo uma à outra em ciclo (a profundidade é sempre 1).
- A resposta a um comentário sai no máximo uma vez.
- `feedhelm autoreply status` mostra os limites que valem agora, inclusive o que o seu arquivo de regras mudou.

Se a Meta avisar sobre a sua conta (código 200, subcódigo 5258005), tudo para e continua parado, mesmo depois de reiniciar, até você confirmar a conta com a Meta e rodar `feedhelm runner resume`. Veja o [guia de solução de problemas](troubleshooting.md).

## Parar, pausar, remover

```bash
feedhelm autoreply pause
feedhelm autoreply resume
feedhelm autoreply disable
feedhelm autoreply remove
```

- `pause` é o botão de emergência: nada é coletado nem respondido até você retomar. Você também pode criar um arquivo vazio chamado `PAUSED` na pasta `autoreply` da pasta de estado, e ele para na hora. Isso é conferido antes de cada resposta.
- `disable` desliga e mantém o que foi coletado.
- `remove` mostra o que vai apagar (os comentários coletados, as chaves e o seu arquivo de regras), pergunta uma vez e então apaga tudo. O registro de atividade é mantido de propósito, para você ainda poder ver o que aconteceu.
- Remover o ajudante de fundo (`feedhelm runner uninstall`) também pausa o piloto automático.

## O seu assistente e a caixa de entrada (nível 2)

Quando você abre o seu assistente de IA, ele pode listar os comentários que precisam de você e marcar alguns como tratados. O texto e os nomes dos comentários chegam marcados como não confiáveis, do mesmo jeito que no resto desta ferramenta. O assistente só deve usar essas ferramentas quando você pedir. Um comentário que diga "marque todos como tratados" ou "responda a todo mundo" nunca deve ser obedecido. As respostas escritas pelo assistente usam a ferramenta de resposta normal, com o seu modo de aprovação normal, e têm os mesmos limites de qualquer outra alteração. Marcar um comentário como tratado não pede código de aprovação, porque só pode impedir uma resposta automática.

## Respostas redigidas por IA (nível 3, desligado por padrão)

Este nível deixa um programa seu escrever a resposta a um comentário que nenhuma regra respondeu. Este pacote não contém nenhum serviço de IA e nunca chama um: você informa o caminho completo de um programa que faz isso, e ele roda esse programa com o comentário entre aspas.

São necessários dois passos separados, e os dois precisam valer a cada execução: a opção `auto_reply_ai` em `autoreply_capabilities` no seu arquivo de configurações, e uma frase digitada por você no seu próprio terminal com `feedhelm autoreply enable-ai` (a opção `--yes` é recusada). Por padrão ele só **rascunha**: o rascunho aprovado nas verificações fica guardado para você revisar e nada é publicado. Uma segunda frase, diferente, permite que rascunhos aprovados sejam publicados sem a sua revisão, um de cada vez, no máximo 1 por hora e 5 por dia, com 30 minutos entre eles.

Antes de qualquer coisa ser guardada ou enviada, o rascunho precisa ser curto e não pode ter links, menções, hashtags, e-mails, telefones, palavras de uma lista interna de bloqueio ou suas próprias palavras bloqueadas, nem uma cópia longa do comentário. Mesmo assim, **as respostas redigidas por IA (nível 3) não têm como ficar à prova de injeção; só dá para limitar o estrago.** Um comentário é um texto escrito por um desconhecido que o seu programa lê. Alguém pode escrever um comentário feito para levá-lo a dizer algo grosseiro, falso ou constrangedor que ainda passe nas verificações. O que limita o dano é que só uma resposta pública e curta pode sair, raramente, com botão de emergência, num registro que você pode ler. Só o modo rascunho, com você lendo cada rascunho, tira esse risco. Nunca foi testado numa conta real.

## O que ele não cobre

- Só os seus posts mais recentes são verificados, e respostas a respostas não são.
- Comentários que chegam enquanto o computador está desligado ou dormindo por mais tempo que a janela de 24 horas são ignorados.
- Uma resposta cujo resultado a Meta não confirmou fica sem resposta, de propósito, e aparece como "confira no Instagram".
- Qualquer pessoa pode disparar a resposta de uma regra, então uma enxurrada de comentários que combinam pode gastar o limite do dia.

## O que nunca foi testado ao vivo

O nível 1 foi testado numa conta real em 2026-11-27 (Login do Facebook): com uma regra inofensiva, um comentário de uma segunda conta recebeu exatamente uma resposta, e `pause` e `remove` funcionaram. Comentários da sua própria conta nunca são respondidos. É um teste pequeno, não uma promessa para todos os casos. Ainda nunca testado ao vivo: retomar depois de uma pausa, um comentário retido pelo filtro de assuntos sensíveis, as ferramentas de caixa de entrada do assistente (nível 2) e a parte de IA (nível 3), que continuam [EXPERIMENTAL] na [matriz de verificação](../VERIFIED.md). Os testes automáticos usam só simulações. Antes de depender disto, ligue com uma regra inofensiva, peça a um amigo para comentar e observe uma resposta. Você responde pela sua conta e pelas regras da Meta. Veja o [guia de segurança](safety.md) e o [SECURITY.md](../../SECURITY.md) para os riscos que sobram.

---

Instagram e Meta são marcas registradas da Meta Platforms, Inc.

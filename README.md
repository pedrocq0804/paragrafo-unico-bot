# Robô do Parágrafo Único (@o.paragrafo.unico)

Automação que, todo dia, procura notícias e prazos com gancho jurídico, escreve carrosséis em linguagem simples, gera as artes na identidade visual do perfil, pede sua aprovação no Telegram e publica no Instagram.

Ela roda **de graça no GitHub Actions** e **não depende de nenhuma IA específica**: usa Gemini, Groq, Grok ou Claude, o que tiver chave configurada, e troca sozinha de provedor se um falhar.

---

## Como funciona o dia

| Horário (Brasília) | O que acontece |
|---|---|
| 06:30 e 14:00 | O robô lê os feeds de notícias e o calendário de prazos e te manda **3 pautas** no Telegram. |
| Quando você toca numa pauta | Em poucos minutos chega a **prévia do carrossel** (imagens + legenda + o que conferir). |
| Você escolhe | ✅ Aprovar (vai ao ar no próximo horário), ⚡ Publicar agora, 🔁 Refazer (diga o que mudar) ou 🗑 Descartar. |
| 11:30 e 18:30 | Os posts aprovados são publicados no Instagram. |
| Segunda, 09:00 | Resumo das métricas da semana. O pauteiro usa esse desempenho para escolher melhor. |

Comandos no Telegram: `/pautas` (busca pautas na hora), `/fila` (o que está agendado), `/ajuda`.

> O robô responde em até ~10 minutos, porque o GitHub executa as rotinas em intervalos e às vezes atrasa um pouco.

---

## O que custa

- **GitHub Actions:** grátis em repositório público.
- **Telegram e API do Instagram:** grátis.
- **IA:** o Gemini (Google AI Studio) e o Groq têm camada gratuita, suficiente para 2 posts por dia. Os limites mudam com o tempo; confira no painel de cada um. Na camada gratuita do Gemini, o Google pode usar as solicitações para melhorar os produtos dele. Como o conteúdo é público, não há problema, mas não coloque dados de clientes nos prompts.
- **Grok (xAI) e Claude (Anthropic):** pagos por uso. Ficam como reserva opcional.

---

## Configuração (uma vez só, ~40 minutos)

### 1. Repositório no GitHub
1. Crie um repositório **público** chamado `paragrafo-unico-bot`. Ele precisa ser público porque o Instagram baixa as imagens por um link aberto. As chaves ficam nos *Secrets* e nunca aparecem.
2. Suba os arquivos desta pasta, incluindo a pasta oculta `.github`.
3. Em **Settings › Actions › General › Workflow permissions**, marque **Read and write permissions** e salve.

### 2. Chave de IA (gratuita)
1. Entre em **aistudio.google.com**, clique em **Get API key** e crie uma chave.
2. No GitHub: **Settings › Secrets and variables › Actions › New repository secret**. Nome: `GEMINI_API_KEY`. Valor: a chave.
3. Opcional, como reserva: crie uma chave em **console.groq.com/keys** e salve como `GROQ_API_KEY`.

### 3. Robô do Telegram
1. No Telegram, fale com **@BotFather**, mande `/newbot` e siga as instruções. Ele te dá um *token*.
2. Salve o token no GitHub como `TELEGRAM_BOT_TOKEN`.
3. Abra o seu robô no Telegram e mande `/start`.
4. No GitHub, vá em **Actions › Ferramentas › Run workflow** e escolha `descobrir_chat`. No log aparece `TELEGRAM_CHAT_ID = 123456789`.
5. Salve esse número como `TELEGRAM_CHAT_ID`.

### 4. Primeiro teste
1. **Actions › Ferramentas › Run workflow › `teste_ia`**: confirma que a IA responde.
2. **Actions › Pautas do dia › Run workflow**: as pautas devem chegar no Telegram.
3. Toque numa pauta e aguarde a prévia. Até aqui, sem Instagram conectado, o robô avisa que o post está pronto para você publicar à mão.

### 5. Conectar o Instagram (publicação automática)
A Meta muda essas telas com frequência; os nomes podem variar um pouco.
1. Confirme que @o.paragrafo.unico é **conta Profissional** (Criador de conteúdo).
2. Em **developers.facebook.com**, crie um app. No caso de uso, escolha a opção de **gerenciar mensagens e conteúdo no Instagram** (API do Instagram com login do Instagram).
3. Em **Funções do app**, adicione o @o.paragrafo.unico como testador e aceite o convite no Instagram (Configurações › Apps e sites). Em modo de desenvolvimento, o app funciona para as contas com função nele, sem precisar de revisão da Meta.
4. Na configuração da API do Instagram, **gere um token de acesso** para a conta, com as permissões `instagram_business_basic`, `instagram_business_content_publish` e `instagram_business_manage_insights`.
5. Salve o token como `IG_ACCESS_TOKEN`.
6. Rode **Ferramentas › `teste_ia`** de novo: o log mostra `IG_USER_ID = ...`. Salve esse número como `IG_USER_ID`.

### 6. Renovação automática do token (recomendado)
O token do Instagram vale cerca de 60 dias. O robô renova sozinho nos dias 1º e 15, mas, para gravar o token novo no GitHub, precisa de permissão:
1. Em **GitHub › Settings (do seu perfil) › Developer settings › Fine-grained tokens**, crie um token só para este repositório, com permissão **Secrets: Read and write**.
2. Salve como `GH_PAT`.

Sem isso, o robô te avisa no Telegram para trocar o token manualmente.

---

## Ajustes sem mexer em código

- **`config.yaml`**: horários de publicação, quantidade de pautas, feeds de notícias, ordem dos provedores de IA e nomes dos modelos.
- **`calendario.yaml`**: datas fixas que viram pauta (Dia do Consumidor etc.). Prazos variáveis, como o do Imposto de Renda, devem ser atualizados aqui todo ano.
- **`src/prompts.py`**: tom de voz e regras de conteúdo (incluindo as do Provimento 205/2021 da OAB).
- **`templates/slide.html`**: visual das artes.

Prazos automáticos já incluídos: 5º dia útil (sábado conta, domingo e feriado não), 1ª e 2ª parcelas do 13º (com aviso quando caem em domingo) e véspera da Black Friday.

## Trocar de IA

Basta mudar a ordem em `config.yaml › ia › provedores` ou cadastrar outra chave. Se você parar de assinar qualquer serviço, o robô usa o próximo da lista. Para usar o Grok, cadastre `XAI_API_KEY`; para o Claude, `ANTHROPIC_API_KEY`.

## Revisão automática antes da prévia

Cada post passa por três checagens antes de chegar no Telegram:

1. **Apuração na fonte primária.** Antes de escrever, o robô usa a busca do Google pelo Gemini para achar o ato
   oficial (Diário Oficial, Planalto, STF etc.): número, datas, listas completas, regras de transição e modulação.
   O redator e o revisor usam essa apuração; as notícias viram só contexto. Desligue em
   `config.yaml › ia › pesquisa › ligada`.
2. **Revisão jurídica e editorial.** Uma segunda passada da IA confere o texto contra a apuração: generalizações,
   dispositivos misturados, listas vagas, regra antiga apresentada como atual, títulos de slide imprecisos,
   passos finais genéricos e selo do quadro. Corrige o que dá e lista o resto em "Confira antes de aprovar".
   Se falhar, tenta de novo antes de desistir.
3. **Checagem de formatação.** Depois de gerar as artes, o robô mede cada slide: texto vazando do quadro,
   palavra cortada na margem, letra pequena demais para o celular, campos vazios, travessão e emoji. Se achar
   algo, pede à IA para encurtar só os slides com problema e gera as artes de novo.

O resumo no Telegram mostra o resultado de cada etapa (⚖️ jurídico, 🎨 formatação, 🔍 fontes apuradas).
Para testar sem internet: `python -m testes.teste_revisao`.

## Segurança e responsabilidade

- Todo post passa pela sua aprovação. Leia sempre o bloco **"Confira antes de aprovar"**: a IA pode errar número de artigo ou detalhe da notícia.
- O robô nunca escreve chamada para contratar serviços e sempre inclui o aviso de conteúdo informativo.
- Só o seu chat do Telegram (`TELEGRAM_CHAT_ID`) consegue comandar o robô.
- Em repositório público, as artes e o histórico de posts ficam visíveis (as chaves não).

## Testar no computador (opcional)

```bash
pip install -r requirements.txt
python -m playwright install chromium
python -m src.main exemplo            # gera as artes de exemplo em publicacoes/exemplo
python -m testes.teste_fluxo          # simula o fluxo completo sem internet
```

## Estrutura

```
config.yaml           ajustes gerais
calendario.yaml       datas fixas
src/radar.py          leitura dos feeds RSS
src/calendario.py     dias úteis e prazos
src/ia.py             cliente de IA multi-provedor
src/prompts.py        regras de conteúdo
src/conteudo.py       pauteiro e redator
src/artes.py          geração das imagens
src/telegram.py       aprovação pelo Telegram
src/instagram.py      publicação e métricas
src/main.py           comandos
.github/workflows/    rotinas agendadas
estado/               memória do robô (atualizada automaticamente)
publicacoes/          imagens geradas
```

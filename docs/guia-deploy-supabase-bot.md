# Guia Passo a Passo: Supabase + Bot do Telegram + App Online

Este guia coloca todo o sistema **Ofertas Santo Ângelo** no ar em cerca de **15 minutos**, usando planos gratuitos.

---

## Parte 1 — Configurar o Banco na Nuvem (Supabase — 5 min)

1. Acesse [supabase.com](https://supabase.com/) e crie um projeto gratuito (região **South America — São Paulo** para ficar rápido em Santo Ângelo).
2. No menu lateral, abra **SQL Editor** → **New query**:
   - Cole e execute todo o conteúdo de `sql/schema.sql`.
   - Em seguida, cole e execute todo o conteúdo de `sql/seed-e-rls.sql`.
3. Crie seu usuário Admin:
   - Vá em **Authentication → Users → Add user → Create new user** (informe seu e-mail e senha).
4. Pegue suas chaves em **Project Settings → API**:
   - **Project URL** (`https://xxxx.supabase.co`)
   - **anon public key** (usada no App Web)
   - **service_role secret key** (usada **apenas** no Bot do Telegram — nunca coloque no frontend!)

---

## Parte 2 — Conectar o App Web (`app/index.html`)

1. Abra `app/index.html` no navegador e vá na aba **Mercados & Dados**.
2. Cole a **Supabase URL** e a **Supabase Anon Key** e clique em **Salvar credenciais**.
3. Na seção **Login Admin**, entre com o e-mail e senha criados no passo 1.3.
4. Pronto! A partir de agora:
   - As ofertas publicadas na aba **Importar IA** sobem direto para o banco na nuvem.
   - Qualquer item enviado pelo Bot do Telegram com baixa confiança pode ser carregado clicando em **"Carregar pendências (Bot)"** para revisar e aprovar.
5. Para publicar o app para outras pessoas da cidade, arraste a pasta `app/` no [Netlify Drop](https://app.netlify.com/drop) ou publique na **Vercel** / **GitHub Pages**.

---

## Parte 3 — Criar e Rodar o Bot do Telegram (5 min)

1. No Telegram, procure por **`@BotFather`** e envie `/newbot`.
2. Escolha um nome (ex.: `Ofertas Santo Angelo Bot`) e um username (ex.: `ofertas_santo_angelo_bot`).
3. Copie o **Token** gerado.
4. Na pasta `bot/`:
   - Copie `.env.example` para `.env` e preencha `TELEGRAM_BOT_TOKEN`, `GEMINI_API_KEY`, `SUPABASE_URL` e `SUPABASE_SERVICE_KEY`.
5. Instale o Python 3.11+ (se ainda não tiver, em [python.org](https://www.python.org/downloads/) marcando *"Add Python to PATH"*) e rode no terminal:
   ```powershell
   cd C:\Users\leob_\.gemini\antigravity\scratch\ofertas-santo-angelo\bot
   pip install -r requirements.txt
   python telegram_bot.py
   ```
6. Envie `/start` para o seu bot no Telegram:
   - Ele vai responder com o seu **Telegram ID numérico**.
   - Coloque esse número em `TELEGRAM_ADMIN_IDS=` no `.env` e reinicie o bot para que **só você** possa enviar encartes.

### Como usar no dia a dia (pelo celular!)
- Chegou um encarte no grupo de WhatsApp do **Stok Center**, **Boa Vista** ou **Atacadão**?
- **Encaminhe a imagem** para o seu Bot no Telegram → toque no botão do mercado → em ~5 segundos as ofertas já aparecem no seu aplicativo!

### Dica para deixar o Bot rodando 24h (sem deixar o PC ligado)
- Suba a pasta `bot/` em um repositório privado no GitHub e faça deploy gratuito como **Background Worker** no **Render**, **Railway** ou **Koyeb**, configurando as mesmas variáveis do `.env`.

---

## Parte 4 — Coleta 100% Automática 2x ao Dia (GitHub Actions — Grátis!)

Para que o próprio sistema busque os encartes todos os dias às **08h e 13h** (sem precisar deixar seu computador ligado):

1. Suba esta pasta inteira (`ofertas-santo-angelo`) em um repositório no **GitHub** (pode ser privado).
2. No GitHub, vá em **Settings → Secrets and variables → Actions → New repository secret** e cadastre:
   - `GEMINI_API_KEY`
   - `SUPABASE_URL`
   - `SUPABASE_SERVICE_KEY`
   - `APIFY_TOKEN` *(opcional — para ativar a coleta automática de perfis públicos do Instagram em `collector/sources.json`)*
3. Vá na aba **Actions** do repositório, selecione **"Coleta Automática de Ofertas — Santo Ângelo"** e clique em **Run workflow** para testar na hora!
4. A partir daí, ele rodará sozinho às **08:00 e 13:00** todos os dias, extraindo datas de início/fim para alimentar automaticamente os filtros de **Ofertas do Dia**, **Pontuais (2–4 dias)** e **Semanais** no app.

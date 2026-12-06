# Ofertas Santo Ângelo (RS)

Aplicativo agregador e comparador de promoções dos supermercados de **Santo Ângelo - RS**, com extração automática de encartes usando **Gemini Vision**.

## Estrutura do Projeto

- `app/` — **MVP Completo do Aplicativo (Web / PWA, zero instalação)**
  - `app/index.html`, `app/styles.css`, `app/app.js`, `app/manifest.json`
  - **Aba Ofertas:** busca instantânea, filtros por mercado e categoria, ordenação por menor preço ou menor `R$/kg` / `R$/L`, selo automático de **"Menor preço da cidade"** e filtro de validade.
  - **Aba Minha Lista:** agrupa os itens escolhidos por mercado, calcula subtotais e gera texto formatado para copiar e enviar no WhatsApp.
  - **Aba Importar IA:** permite selecionar **várias páginas de encarte de uma vez**, extrair via `gemini-3.5-flash-lite`, editar/corrigir preços direto na tabela e publicar no comparador.
  - **Aba Mercados & Dados:** resumo por mercado, backup/restauração JSON e sincronização opcional com **Supabase**.
- `docs/catalogo-mercados.csv` e `docs/catalogo-mercados.md` — Catálogo dos mercados de Santo Ângelo e canais de coleta por camada.
- `docs/arquitetura.md` — Arquitetura técnica do sistema.
- `sql/schema.sql` — Schema PostgreSQL / Supabase completo.
- `extractor/extrair_encarte.py` — Script Python CLI para automação em servidor.
- `prototipo/index.html` — Protótipo simples apenas do extrator.

## Como usar agora

1. Abra `app/index.html` no Chrome ou Edge (não precisa instalar nada).
2. Ele já abre com algumas ofertas de exemplo de Santo Ângelo para você testar a busca, os filtros e a lista de compras.
3. Vá na aba **Importar IA**, cole sua chave do Google AI Studio, selecione uma ou mais fotos de encartes do WhatsApp/Instagram, revise os itens extraídos e clique em **"Publicar no Comparador"**.

## Como colocar no ar de graça (para outras pessoas de Santo Ângelo usarem)

1. **Hospedagem gratuita (sem servidor):** arraste a pasta `app/` no [Netlify Drop](https://app.netlify.com/drop) ou suba no **Vercel** / **GitHub Pages** — você ganha um link HTTPS na hora (e as pessoas podem instalar no celular como app).
2. **Banco na nuvem (para todos verem as mesmas ofertas):**
   - Crie uma conta gratuita no [Supabase](https://supabase.com/).
   - Cole e execute o arquivo `sql/schema.sql` no **SQL Editor** do Supabase.
   - Em produção, separe a aba **Importar IA** em uma área protegida/backend para que sua chave Gemini nunca fique exposta ao público.

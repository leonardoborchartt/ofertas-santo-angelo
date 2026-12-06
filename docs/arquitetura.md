# Arquitetura Técnica — Ofertas Santo Ângelo

Arquitetura pensada para **baixo custo inicial**, **alta velocidade de validação (MVP)** e **fácil evolução** para automação completa de coleta.

---

## 1. Visão Geral do Fluxo de Dados

```mermaid
flowchart LR
    subgraph Fontes["1. Fontes de Coleta"]
        W["Sites e Agregadores\n(Playwright / Cron)"]
        WA["Comunidades WhatsApp\n(Número dedicado + Webhook)"]
        IG["Instagram / Facebook\n(Curadoria ou Coletor)"]
        BOT["Bot Telegram/WhatsApp\n(Envio manual / Lojistas)"]
    end

    subgraph Ingestao["2. Ingestão e Armazenamento"]
        API["API de Ingestão\n(Deduplicação por SHA-256)"]
        ST["Object Storage\n(Imagens e PDFs)"]
    end

    subgraph IA["3. Pipeline de Extração"]
        LLM["Gemini Vision\n(Extração Estruturada JSON)"]
        NORM["Normalizador\n(Unidades, R$/kg, Matching)"]
        REV["Fila de Revisão\n(Se confiança < 0.85)"]
    end

    subgraph App["4. Banco e Aplicativo"]
        DB["PostgreSQL / Supabase"]
        WEB["Web App / PWA\n(Busca, Filtros, Comparador)"]
    end

    W --> API
    WA --> API
    IG --> API
    BOT --> API
    API --> ST
    API --> LLM
    LLM --> NORM
    NORM -->|"Alta confiança"| DB
    NORM -->|"Baixa confiança"| REV
    REV -->|"Aprovado"| DB
    DB --> WEB
```

---

## 2. Stack Recomendada (MVP Enxuto e Barato)

| Camada | Tecnologia Sugerida | Por quê? |
| :--- | :--- | :--- |
| **Banco + Storage + Auth** | **Supabase** (PostgreSQL) | Plano gratuito generoso, busca full-text (`pg_trgm` / `unaccent`), storage para imagens de encartes e API pronta. |
| **Extração com IA** | **Gemini 3.5 Flash-Lite** (Multimodal) | Excelente leitura de encartes densos com preços/selos de clube, suporte nativo a JSON estruturado e custo muito baixo por imagem. |
| **Backend / Workers** | **Python (FastAPI + scripts cron)** ou **Node.js (TypeScript)** | Fácil integração com Playwright, Gemini API, Telegram Bot e Evolution API (WhatsApp). |
| **Frontend (App)** | **Next.js (PWA)** | Funciona no navegador e pode ser instalado na tela inicial do celular sem depender da App Store/Play Store no início; ótimo para SEO local ("ofertas mercado santo angelo"). |
| **Revisão Rápida (MVP)** | **Bot no Telegram** ou página `/admin` simples | Permite corrigir 1 ou 2 preços duvidosos em segundos pelo celular. |

---

## 3. Como Funciona o Coração do Sistema (Normalização e Comparação)

O maior desafio de um comparador de mercados é que o mesmo item aparece escrito de várias formas:
* Mercado A: `ARROZ TIO JOAO PARB 5KG` — `R$ 27,90`
* Mercado B: `Arroz Parboilizado Tio João Pct 5 kg` — `R$ 26,49 (Clube)`

### Solução em 3 passos:
1. **Extração estruturada:** A IA já separa `nome`, `marca`, `quantidade` (`5`), `unidade` (`kg`), `preco_normal` (`27.90`), `preco_clube` (`26.49`), `preco_atacado` e `qtd_minima_atacado`.
2. **Cálculo automático de Preço por Unidade Base (`preco_por_unidade_base`):**
   * Tudo em peso é convertido para **R$/kg** (ex.: `500g` → `0.5 kg`).
   * Tudo em volume é convertido para **R$/L** (ex.: `350ml` → `0.35 L`).
   * Isso permite comparar um pacote de café de `250g` com um de `500g` instantaneamente.
3. **Matching de Produto Canônico:**
   * Usa similaridade de texto (`pg_trgm` no PostgreSQL) + marca + peso para sugerir/vincular ao `produtos_canonicos` (ex.: `Arroz Parboilizado Tio João 5kg`), permitindo exibir: *"Menor preço hoje em Santo Ângelo: R$ 26,49 no Stok Center"*.

---

## 4. Regras Importantes de Negócio

* **Validade obrigatória:** Toda oferta tem `validade_inicio` e `validade_fim`. Quando vence, sai automaticamente da tela principal (`vw_ofertas_ativas`), evitando frustração do usuário ir ao mercado e o preço ter mudado.
* **Diferenciação de preço de clube / atacado:** No varejo gaúcho (Stok Center, Atacadão, Rede Vivo), há diferença grande entre preço normal, preço de clube (CPF no caixa) e preço de atacado (a partir de X unidades). O banco guarda os três separadamente e o app exibe uma tag clara (`Clube`, `Atacado 3+ un`).
* **Link/Evidência do encarte original:** Cada oferta aponta para o `encarte_id` original, permitindo que o usuário clique em *"Ver encarte original"* para conferir a imagem caso tenha dúvida.

---

## 5. Modelo de Banco de Dados

O schema SQL completo (pronto para rodar no PostgreSQL / Supabase) está em [`sql/schema.sql`](../sql/schema.sql).

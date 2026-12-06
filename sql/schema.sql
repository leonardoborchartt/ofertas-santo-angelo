-- Schema PostgreSQL / Supabase — Ofertas Santo Ângelo
-- Extensões recomendadas para busca tolerante a acentos e erros de digitação
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "unaccent";
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- 1. Mercados cadastrados
CREATE TABLE mercados (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    slug            TEXT UNIQUE NOT NULL,          -- ex: 'stok-center', 'boa-vista'
    nome            TEXT NOT NULL,
    tipo            TEXT NOT NULL DEFAULT 'supermercado', -- 'atacarejo' | 'supermercado' | 'mercado_bairro' | 'acougue'
    bairro          TEXT,
    endereco        TEXT,
    cidade          TEXT NOT NULL DEFAULT 'Santo Ângelo',
    uf              CHAR(2) NOT NULL DEFAULT 'RS',
    ativo           BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Fontes de coleta por mercado (Instagram, WhatsApp, Site, Agregador, Envio Direto)
CREATE TABLE fontes_coleta (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    mercado_id      UUID NOT NULL REFERENCES mercados(id) ON DELETE CASCADE,
    canal           TEXT NOT NULL,                 -- 'site' | 'whatsapp' | 'instagram' | 'facebook' | 'agregador' | 'envio_direto'
    identificador   TEXT NOT NULL,                 -- URL, @handle ou ID do grupo/comunidade
    camada          SMALLINT NOT NULL DEFAULT 1,   -- 1=Site/Agregador, 2=WhatsApp, 3=Redes Sociais, 4=Envio Direto
    ativo           BOOLEAN NOT NULL DEFAULT TRUE,
    ultima_coleta   TIMESTAMPTZ,
    criado_em       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (mercado_id, canal, identificador)
);

-- 3. Encartes / imagens / PDFs ingeridos (com deduplicação via SHA-256)
CREATE TABLE encartes (
    id                  UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    mercado_id          UUID NOT NULL REFERENCES mercados(id) ON DELETE CASCADE,
    fonte_id            UUID REFERENCES fontes_coleta(id) ON DELETE SET NULL,
    arquivo_url         TEXT NOT NULL,             -- URL no Storage (Supabase Storage / S3)
    arquivo_hash        TEXT NOT NULL UNIQUE,      -- SHA-256 para evitar reprocessar mesma imagem
    tipo_arquivo        TEXT NOT NULL DEFAULT 'image/jpeg', -- 'image/jpeg' | 'image/png' | 'application/pdf'
    data_publicacao     DATE,
    validade_inicio     DATE,
    validade_fim        DATE,
    status              TEXT NOT NULL DEFAULT 'pendente', -- 'pendente' | 'processando' | 'revisao' | 'publicado' | 'erro'
    raw_ai_json         JSONB,                     -- Resposta bruta da IA para auditoria/reprocessamento
    erro_detalhe        TEXT,
    criado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processado_em       TIMESTAMPTZ
);

-- 4. Produtos canônicos (para comparação exata entre mercados diferentes)
CREATE TABLE produtos_canonicos (
    id                  UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    nome_padrao         TEXT NOT NULL,             -- ex: 'Arroz Parboilizado Tio João 5kg'
    marca               TEXT,
    categoria           TEXT NOT NULL,             -- 'Mercearia' | 'Açougue' | 'Hortifrúti' | 'Bebidas' | 'Limpeza' | 'Higiene' | 'Padaria' | 'Laticínios' | 'Outros'
    quantidade          NUMERIC(10,3),
    unidade             TEXT,                      -- 'kg' | 'g' | 'l' | 'ml' | 'un'
    ean                 TEXT,                      -- Código de barras (opcional)
    criado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_produtos_canonicos_nome_trgm
    ON produtos_canonicos USING gin (nome_padrao gin_trgm_ops);

-- 5. Ofertas extraídas de cada encarte
CREATE TABLE ofertas (
    id                      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    encarte_id              UUID NOT NULL REFERENCES encartes(id) ON DELETE CASCADE,
    mercado_id              UUID NOT NULL REFERENCES mercados(id) ON DELETE CASCADE,
    produto_canonico_id     UUID REFERENCES produtos_canonicos(id) ON DELETE SET NULL,

    -- Dados extraídos do encarte
    nome_bruto              TEXT NOT NULL,         -- Texto exato lido no encarte
    marca                   TEXT,
    categoria               TEXT NOT NULL DEFAULT 'Outros',
    quantidade              NUMERIC(10,3),         -- ex: 500, 5, 1
    unidade                 TEXT,                  -- 'kg' | 'g' | 'l' | 'ml' | 'un'

    -- Preços (suporta varejo, clube de vantagens e atacado)
    preco_normal            NUMERIC(10,2),
    preco_clube             NUMERIC(10,2),
    preco_atacado           NUMERIC(10,2),
    qtd_minima_atacado      INT,

    -- Preço efetivo e normalizado para ordenação/comparação (R$/kg, R$/L ou R$/un)
    menor_preco_efetivo     NUMERIC(10,2) GENERATED ALWAYS AS (
                                LEAST(
                                    COALESCE(preco_normal, 999999),
                                    COALESCE(preco_clube, 999999),
                                    COALESCE(preco_atacado, 999999)
                                )
                            ) STORED,
    unidade_base            TEXT,                  -- 'kg' | 'l' | 'un'
    preco_por_unidade_base  NUMERIC(10,2),

    -- Validade e qualidade da extração
    validade_inicio         DATE,
    validade_fim            DATE,
    observacao              TEXT,                  -- ex: 'Válido somente quinta-feira' ou 'Limite 5 un por CPF'
    confianca_ia            NUMERIC(3,2) NOT NULL DEFAULT 0.00, -- 0.00 a 1.00
    status                  TEXT NOT NULL DEFAULT 'revisao',    -- 'revisao' | 'publicado' | 'rejeitado'

    criado_em               TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_ofertas_busca_trgm
    ON ofertas USING gin (nome_bruto gin_trgm_ops);

CREATE INDEX idx_ofertas_ativos_validade
    ON ofertas (status, validade_fim, categoria, menor_preco_efetivo);

CREATE INDEX idx_ofertas_mercado
    ON ofertas (mercado_id, validade_fim);

-- 6. View pronta para o App (apenas ofertas publicadas e dentro da validade, com status temporal)
CREATE OR REPLACE VIEW vw_ofertas_ativas AS
SELECT
    o.id,
    m.slug              AS mercado_slug,
    m.nome              AS mercado_nome,
    m.bairro            AS mercado_bairro,
    o.nome_bruto,
    o.marca,
    o.categoria,
    o.quantidade,
    o.unidade,
    o.preco_normal,
    o.preco_clube,
    o.preco_atacado,
    o.qtd_minima_atacado,
    o.menor_preco_efetivo,
    o.unidade_base,
    o.preco_por_unidade_base,
    o.validade_inicio,
    o.validade_fim,
    CASE
        WHEN o.validade_inicio IS NOT NULL AND o.validade_fim IS NOT NULL
        THEN (o.validade_fim - o.validade_inicio) + 1
        ELSE NULL
    END                 AS duracao_dias,
    CASE
        WHEN o.validade_inicio > CURRENT_DATE THEN 'em_breve'
        WHEN o.validade_inicio = CURRENT_DATE AND o.validade_fim = CURRENT_DATE THEN 'so_hoje'
        WHEN o.validade_fim = CURRENT_DATE THEN 'termina_hoje'
        WHEN o.validade_inicio IS NOT NULL AND o.validade_fim IS NOT NULL AND ((o.validade_fim - o.validade_inicio) + 1) <= 4 THEN 'pontual'
        WHEN o.validade_inicio IS NOT NULL AND o.validade_fim IS NOT NULL AND ((o.validade_fim - o.validade_inicio) + 1) <= 8 THEN 'semanal'
        ELSE 'prolongada'
    END                 AS status_temporal,
    o.observacao,
    e.arquivo_url       AS encarte_url
FROM ofertas o
JOIN mercados m ON m.id = o.mercado_id
JOIN encartes e ON e.id = o.encarte_id
WHERE o.status = 'publicado'
  AND m.ativo = TRUE
  AND (o.validade_fim IS NULL OR o.validade_fim >= CURRENT_DATE)
ORDER BY o.menor_preco_efetivo ASC;

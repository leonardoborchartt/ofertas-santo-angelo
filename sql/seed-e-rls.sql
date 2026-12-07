-- Seed inicial dos mercados de Santo Ângelo + Storage + Row Level Security (RLS)
-- Execute este arquivo no SQL Editor do Supabase APÓS rodar o sql/schema.sql

-- 1. Cadastrar os 10 mercados iniciais de Santo Ângelo
INSERT INTO mercados (slug, nome, tipo, bairro, endereco) VALUES
  ('stok-center', 'Stok Center', 'atacarejo', 'Sossego / Centro', 'Rua Quinze de Novembro, 949'),
  ('atacadao', 'Atacadão', 'atacarejo', 'Boa Esperança', 'Av. Brasil, 1465'),
  ('zat-atacadista', 'Zat Atacadista', 'atacarejo', 'Vila Oliveira', 'Rua Sete Povos das Missões, s/n'),
  ('boa-vista', 'Boa Vista Supermercados', 'supermercado', 'Centro', 'Rua Florêncio de Abreu, 1741'),
  ('rede-vivo', 'Rede Vivo Supermercados', 'supermercado', 'Centro', 'Rua Vinte e Cinco de Julho, 709'),
  ('super-ceretta', 'Super Ceretta', 'mercado_bairro', 'Centro / Cohab', 'Rua Carlos Gomes, 116'),
  ('supermercado-mattana', 'Supermercado Mattana', 'mercado_bairro', 'Hortência', 'Av. Sagrada Família'),
  ('supermercado-cripy', 'Supermercado Cripy', 'mercado_bairro', 'Centro / Oliveira', 'Rua Sete de Setembro, 185-205'),
  ('supermercado-super-lar', 'Supermercado Super Lar', 'mercado_bairro', 'Pippi', 'Rua São Nicolau, 202'),
  ('weinert-supermercados', 'Weinert Supermercados', 'supermercado', 'Centro / Pippi / Sossego', 'Av. Brasil, 560 (Matriz) / R. Mal. Floriano, 795'),
  ('supermercado-dido', 'Supermercado e Açougue Dido', 'acougue', 'Centro', 'Rua Tiradentes, 873')
ON CONFLICT (slug) DO NOTHING;

-- 2. Bucket público no Supabase Storage para salvar as imagens dos encartes
INSERT INTO storage.buckets (id, name, public)
VALUES ('encartes', 'encartes', TRUE)
ON CONFLICT (id) DO NOTHING;

-- Permitir leitura pública das imagens dos encartes e upload apenas por admin autenticado
DROP POLICY IF EXISTS "Leitura publica de encartes" ON storage.objects;
CREATE POLICY "Leitura publica de encartes"
  ON storage.objects FOR SELECT
  USING (bucket_id = 'encartes');

DROP POLICY IF EXISTS "Upload autenticado de encartes" ON storage.objects;
CREATE POLICY "Upload autenticado de encartes"
  ON storage.objects FOR INSERT
  TO authenticated
  WITH CHECK (bucket_id = 'encartes');

-- 3. Ativar Row Level Security (RLS) nas tabelas principais
ALTER TABLE mercados ENABLE ROW LEVEL SECURITY;
ALTER TABLE fontes_coleta ENABLE ROW LEVEL SECURITY;
ALTER TABLE encartes ENABLE ROW LEVEL SECURITY;
ALTER TABLE produtos_canonicos ENABLE ROW LEVEL SECURITY;
ALTER TABLE ofertas ENABLE ROW LEVEL SECURITY;

-- Leitura pública: qualquer usuário do app pode ver mercados ativos, encartes e ofertas publicadas
DROP POLICY IF EXISTS "Publico le mercados ativos" ON mercados;
CREATE POLICY "Publico le mercados ativos"
  ON mercados FOR SELECT
  USING (ativo = TRUE);

DROP POLICY IF EXISTS "Publico le encartes" ON encartes;
CREATE POLICY "Publico le encartes"
  ON encartes FOR SELECT
  USING (TRUE);

DROP POLICY IF EXISTS "Publico le ofertas publicadas" ON ofertas;
CREATE POLICY "Publico le ofertas publicadas"
  ON ofertas FOR SELECT
  USING (status = 'publicado');

-- Escrita e gestão completa apenas para usuário Admin autenticado (Auth do Supabase)
-- (O Bot do Telegram usa a Service Role Key no servidor, que já tem permissão total)
DROP POLICY IF EXISTS "Admin gerencia mercados" ON mercados;
CREATE POLICY "Admin gerencia mercados"
  ON mercados FOR ALL
  TO authenticated
  USING (TRUE)
  WITH CHECK (TRUE);

DROP POLICY IF EXISTS "Admin gerencia encartes" ON encartes;
CREATE POLICY "Admin gerencia encartes"
  ON encartes FOR ALL
  TO authenticated
  USING (TRUE)
  WITH CHECK (TRUE);

DROP POLICY IF EXISTS "Admin gerencia ofertas" ON ofertas;
CREATE POLICY "Admin gerencia ofertas"
  ON ofertas FOR ALL
  TO authenticated
  USING (TRUE)
  WITH CHECK (TRUE);

-- Garantir que a view vw_ofertas_ativas respeite as políticas de segurança (PostgreSQL 15+)
ALTER VIEW vw_ofertas_ativas SET (security_invoker = true);

-- 4. Permissões explícitas na Data API (obrigatório em projetos Supabase modernos)
GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;

GRANT SELECT ON
  public.mercados,
  public.encartes,
  public.ofertas,
  public.produtos_canonicos,
  public.vw_ofertas_ativas
TO anon;

GRANT SELECT, INSERT, UPDATE, DELETE ON
  public.mercados,
  public.fontes_coleta,
  public.encartes,
  public.produtos_canonicos,
  public.ofertas
TO authenticated, service_role;

GRANT SELECT ON public.vw_ofertas_ativas TO authenticated, service_role;

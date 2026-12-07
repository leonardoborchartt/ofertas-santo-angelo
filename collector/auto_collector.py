"""
Coletor Automático de Encartes — Ofertas Santo Ângelo (RS)

Fontes suportadas automaticamente:
  - stok_center: busca os PDFs oficiais da Loja 60 (Santo Ângelo) direto em stokcenter.com.br/ofertas/
  - web_images: abre o site com Playwright + GPS de Santo Ângelo (-28.2992, -54.2633), segue links de
    ofertas/folhetos e coleta PDFs e imagens (ex.: Rede Vivo, Boa Vista)
  - apify_instagram: coleta posts/carrosséis recentes (últimos N dias) de perfis públicos do Instagram
    via Apify (ex.: Zat Atacadista, Stok Center, Atacadão, Boa Vista, Rede Vivo), enviando a legenda
    do post junto com a imagem para o Gemini extrair datas exatas de validade.
"""

import argparse
import asyncio
import hashlib
import html
import json
import os
import re
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote, urljoin

import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import types
from playwright.async_api import async_playwright

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
SOURCES_FILE = BASE_DIR / "sources.json"

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "")
APIFY_TOKEN = os.getenv("APIFY_TOKEN", "").strip()

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

PROMPT_AUTO = """
Você é um analisador automático de encartes de supermercados brasileiros (Santo Ângelo - RS).
Data de hoje: {hoje}.
Contexto adicional da postagem/encarte (se houver): {contexto}

Primeiro avalie se esta imagem ou PDF é REALMENTE um encarte/tabloide/arte de ofertas com produtos e preços.
Se for apenas banner institucional, notícia, foto de fachada, receita sem preço, logo, aviso sem preços ou imagem ilegível, retorne:
{{"eh_encarte_de_ofertas": false, "ofertas": []}}

Se FOR um encarte de ofertas, retorne APENAS um JSON válido neste formato:
{{
  "eh_encarte_de_ofertas": true,
  "validade_inicio": "YYYY-MM-DD ou null",
  "validade_fim": "YYYY-MM-DD ou null",
  "ofertas": [
    {{
      "nome_bruto": "string",
      "marca": "string ou null",
      "categoria": "Açougue | Hortifrúti | Mercearia | Bebidas | Laticínios | Limpeza | Higiene | Padaria | Outros",
      "quantidade": number ou null,
      "unidade": "kg | g | l | ml | un | null",
      "preco_normal": number ou null,
      "preco_clube": number ou null,
      "preco_atacado": number ou null,
      "qtd_minima_atacado": number ou null,
      "observacao": "string ou null",
      "confianca_ia": number entre 0 e 1
    }}
  ]
}}

Regras importantes:
- Leia com máxima atenção o período de validade na imagem/PDF E no contexto/legenda acima (ex: "Válido de 10/12 a 13/12", "05/12 A 10/12/2026", "Somente hoje", "Quarta do Hortifrúti") e preencha validade_inicio e validade_fim no formato YYYY-MM-DD usando o ano atual ({ano}).
- Se disser "somente hoje" ou mencionar apenas 1 dia, coloque validade_inicio igual a validade_fim.
- Converta preços com vírgula para ponto decimal (19,90 -> 19.90).
- Separe preco_normal, preco_clube (Clube Stok / Clube Rede Vivo / Meu Atacadão / App) e preco_atacado (com qtd_minima_atacado).
"""


def sb_headers(extra: dict | None = None) -> dict:
    h = {
        "apikey": SUPABASE_SERVICE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_KEY}",
        "Content-Type": "application/json",
    }
    if extra:
        h.update(extra)
    return h


def calcular_preco_base(item: dict) -> tuple[str | None, float | None]:
    precos = [
        p for p in (item.get("preco_normal"), item.get("preco_clube"), item.get("preco_atacado"))
        if isinstance(p, (int, float)) and p > 0
    ]
    if not precos:
        return None, None
    menor = min(precos)
    qtd = item.get("quantidade")
    u = (item.get("unidade") or "").lower().strip()
    if not qtd or not u:
        return None, None

    if u == "g":
        fator, base = qtd / 1000.0, "kg"
    elif u == "kg":
        fator, base = float(qtd), "kg"
    elif u == "ml":
        fator, base = qtd / 1000.0, "l"
    elif u == "l":
        fator, base = float(qtd), "l"
    else:
        fator, base = float(qtd), "un"

    return base, round(menor / fator, 2) if fator > 0 else None


async def coletar_stok_center(
    web_client: httpx.AsyncClient, url: str, cidade_attr: str, limit: int
) -> list[dict]:
    """Coleta todos os PDFs de encartes ativos da unidade de Santo Ângelo no site do Stok Center."""
    r = await web_client.get(url)
    r.raise_for_status()
    page_html = r.text

    # Encontra o bloco da cidade (ex: data-cidade="santo-ngelo") e o link /encarte/?id=...
    pattern_city = rf'data-cidade="{re.escape(cidade_attr)}".*?href="(/encarte/\?[^"]+)"'
    m = re.search(pattern_city, page_html, flags=re.IGNORECASE | re.DOTALL)
    if not m:
        print(f"  [!] Bloco da cidade '{cidade_attr}' não encontrado em {url}")
        return []

    raw_href = html.unescape(m.group(1))
    encarte_url = urljoin(url, quote(raw_href, safe="/?:=&%"))
    print(f"    ↳ Página de encartes Santo Ângelo: {encarte_url}")

    r2 = await web_client.get(encarte_url)
    r2.raise_for_status()
    enc_html = r2.text

    # Extrai pares (título/slug do encarte, URL do PDF) dos flipbooks DFLIP
    blocos = re.findall(
        r'data-title="([^"]+)"[^>]*>.*?window\.option_df_\d+\s*=\s*\{[^}]*"source"\s*:\s*"([^"]+\.pdf)"',
        enc_html,
        flags=re.IGNORECASE | re.DOTALL,
    )

    candidatos: list[dict] = []
    seen = set()
    for titulo, pdf_escaped in blocos:
        pdf_url = pdf_escaped.replace("\\/", "/")
        if pdf_url in seen:
            continue
        seen.add(pdf_url)
        candidatos.append({
            "url": pdf_url,
            "contexto": f"Encarte oficial Stok Center Santo Ângelo: {titulo}",
        })
        if len(candidatos) >= limit:
            break

    return candidatos


async def extrair_midias_da_pagina(page, min_width: int) -> tuple[list[str], list[str]]:
    await page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2)")
    await page.wait_for_timeout(1200)
    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    await page.wait_for_timeout(1200)

    imgs = await page.eval_on_selector_all(
        "img",
        """(elements, minW) => elements
            .filter(el => el.src && el.src.startsWith('http') && (el.naturalWidth >= minW || el.width >= minW))
            .map(el => ({ src: el.src, area: (el.naturalWidth || el.width) * (el.naturalHeight || el.height) }))
            .sort((a, b) => b.area - a.area)
            .map(x => x.src)""",
        min_width,
    )

    links = await page.eval_on_selector_all(
        "a[href]",
        """elements => elements.map(a => ({
            href: a.href,
            text: (a.innerText || '').toLowerCase().trim()
        }))""",
    )

    pdfs = []
    subpages = []
    keywords = ("oferta", "encarte", "tabloide", "folheto", "jornal", "catalogo", "promoc")
    for item in links:
        href = item.get("href") or ""
        text = item.get("text") or ""
        low = href.lower()
        if not href.startswith("http"):
            continue
        if ".pdf" in low or "download-folheto" in low:
            pdfs.append(href)
        elif any(k in low or k in text for k in keywords):
            if not any(skip in low for skip in ("whatsapp", "instagram", "facebook", "mailto:", "tel:")):
                subpages.append(href)

    midias = []
    seen = set()
    for u in pdfs + imgs:
        if u not in seen and not any(bad in u.lower() for bad in ("logo", "icon", "sprite", "avatar", "favicon")):
            seen.add(u)
            midias.append(u)

    unique_sub = []
    seen_s = set()
    for s in subpages:
        if s not in seen_s:
            seen_s.add(s)
            unique_sub.append(s)

    return midias, unique_sub[:3]


async def coletar_midias_web(url: str, min_width: int, limit: int, seguir_links: bool = True) -> list[dict]:
    todas: list[str] = []
    seen = set()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1366, "height": 900},
            locale="pt-BR",
            geolocation={"latitude": -28.2992, "longitude": -54.2633},
            permissions=["geolocation"],
        )
        page = await context.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=40000)
            await page.wait_for_timeout(3000)
            yes_btn = page.locator("#yesToLocation")
            if await yes_btn.count() > 0 and await yes_btn.first.is_visible():
                print("    📍 Aceitando geolocalização de Santo Ângelo no site...")
                await yes_btn.first.click()
                await page.wait_for_timeout(4000)

            midias, subpages = await extrair_midias_da_pagina(page, min_width)
            for m in midias:
                if m not in seen:
                    seen.add(m)
                    todas.append(m)

            if seguir_links:
                for sub in subpages:
                    if sub.rstrip("/") == url.rstrip("/") or sub.endswith("#"):
                        continue
                    try:
                        print(f"    ↳ Seguindo link de ofertas: {sub[:80]}")
                        await page.goto(sub, wait_until="domcontentloaded", timeout=30000)
                        await page.wait_for_timeout(3000)
                        if await yes_btn.count() > 0 and await yes_btn.first.is_visible():
                            await yes_btn.first.click()
                            await page.wait_for_timeout(4000)
                        sub_midias, _ = await extrair_midias_da_pagina(page, min_width)
                        for m in sub_midias:
                            if m not in seen:
                                seen.add(m)
                                todas.append(m)
                    except Exception as e:
                        print(f"    [!] Falha ao abrir sublink {sub[:60]}: {e}")
        finally:
            await browser.close()

    pdfs = [u for u in todas if ".pdf" in u.lower() or "download-folheto" in u.lower()]
    imgs = [u for u in todas if u not in pdfs]
    return [{"url": u, "contexto": f"Site oficial ({url})"} for u in (pdfs + imgs)[:limit]]


async def coletar_imagens_apify_instagram(username: str, limit: int, days_back: int = 5) -> list[dict]:
    """Coleta imagens/carrosséis recentes de um perfil público do Instagram via Apify, mantendo a legenda."""
    if not APIFY_TOKEN:
        print(f"  [!] APIFY_TOKEN não configurado nos Secrets; pulando Instagram @{username}.")
        return []

    endpoint = "https://api.apify.com/v2/acts/apify~instagram-post-scraper/run-sync-get-dataset-items"
    payload = {
        "username": [username],
        "resultsLimit": min(limit, 8),
        "onlyPostsNewerThan": f"{days_back} days",
    }
    async with httpx.AsyncClient(timeout=180) as client:
        resp = await client.post(
            endpoint,
            headers={"Authorization": f"Bearer {APIFY_TOKEN}"},
            json=payload,
        )
        if resp.is_error:
            raise RuntimeError(f"Apify HTTP {resp.status_code}: {resp.text[:250]}")
        posts = resp.json()

    tipos = [p.get("type") or p.get("error") for p in posts]
    print(f"    ↳ Apify retornou {len(posts)} item(ns): {tipos[:8]}")

    candidatos: list[dict] = []
    seen = set()
    for post in posts:
        if post.get("error"):
            continue
        caption = (post.get("caption") or "").strip()[:600]
        ts = (post.get("timestamp") or "")[:10]
        ctx = f"Instagram @{username} (publicado em {ts}): {caption}"

        urls_post = []
        # Carrosséis (Sidecar) possuem childPosts ou images
        for child in post.get("childPosts") or []:
            if child.get("displayUrl"):
                urls_post.append(child["displayUrl"])
        if not urls_post:
            for img in post.get("images") or []:
                if isinstance(img, str) and img.startswith("http"):
                    urls_post.append(img)
        if not urls_post and post.get("displayUrl"):
            urls_post.append(post["displayUrl"])

        for u in urls_post:
            if u not in seen:
                seen.add(u)
                candidatos.append({"url": u, "contexto": ctx})
            if len(candidatos) >= limit:
                return candidatos

    return candidatos


async def coletar_stories_apify_instagram(username: str, limit: int) -> list[dict]:
    """Coleta Stories ativos (últimas 24h) de um perfil público via Apify (sem login/cookies)."""
    if not APIFY_TOKEN:
        print(f"  [!] APIFY_TOKEN não configurado nos Secrets; pulando Stories @{username}.")
        return []

    actor = os.getenv("APIFY_STORIES_ACTOR", "datavoyantlab~advanced-instagram-stories-scraper")
    endpoint = f"https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items"
    payload = {"usernames": [username]}
    async with httpx.AsyncClient(timeout=180) as client:
        resp = await client.post(
            endpoint,
            headers={"Authorization": f"Bearer {APIFY_TOKEN}"},
            json=payload,
        )
        if resp.is_error:
            raise RuntimeError(f"Apify Stories HTTP {resp.status_code}: {resp.text[:250]}")
        items = resp.json()

    print(f"    ↳ Apify Stories retornou {len(items)} item(ns) para @{username}")
    candidatos: list[dict] = []
    seen = set()

    def extrair_url_story(obj: dict) -> str | None:
        for k in ("image_url", "imageUrl", "displayUrl", "display_url", "thumbnail_url", "thumbnailUrl", "media_url", "url"):
            val = obj.get(k)
            if isinstance(val, str) and val.startswith("http") and ".mp4" not in val.lower():
                return val
        iv = obj.get("image_versions2") or {}
        cands = iv.get("candidates") or []
        if cands and isinstance(cands[0], dict) and cands[0].get("url"):
            return cands[0]["url"]
        return None

    for item in items:
        if not isinstance(item, dict) or item.get("error"):
            continue
        # Alguns actors retornam stories aninhados em 'stories' ou 'items'
        nested = item.get("stories") or item.get("items")
        lista = nested if isinstance(nested, list) else [item]
        for st in lista:
            if not isinstance(st, dict):
                continue
            u = extrair_url_story(st)
            if not u or u in seen:
                continue
            seen.add(u)
            ts = str(st.get("taken_at") or st.get("timestamp") or date.today().isoformat())[:10]
            cap = str(st.get("caption") or st.get("accessibility_caption") or "").strip()[:400]
            candidatos.append({
                "url": u,
                "contexto": f"Instagram Story @{username} (postado em {ts}, válido por 24h se não houver outra data): {cap}",
            })
            if len(candidatos) >= limit:
                return candidatos

    return candidatos


def analisar_midia_gemini(file_bytes: bytes, mime_type: str, contexto: str = "") -> dict:
    hoje = date.today()
    prompt = PROMPT_AUTO.format(
        hoje=hoje.isoformat(),
        ano=hoje.year,
        contexto=contexto or "Nenhum",
    )
    client = genai.Client(api_key=GEMINI_API_KEY)
    resp = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=[prompt, types.Part.from_bytes(data=file_bytes, mime_type=mime_type)],
        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.1),
    )
    return json.loads(resp.text)


async def ja_processado(client: httpx.AsyncClient, file_hash: str) -> bool:
    resp = await client.get(
        f"{SUPABASE_URL}/rest/v1/encartes?arquivo_hash=eq.{file_hash}&select=id",
        headers=sb_headers(),
    )
    resp.raise_for_status()
    return bool(resp.json())


async def salvar_no_supabase(
    client: httpx.AsyncClient,
    mercado_slug: str,
    file_bytes: bytes,
    mime_type: str,
    file_hash: str,
    parsed: dict,
) -> int:
    m_resp = await client.get(
        f"{SUPABASE_URL}/rest/v1/mercados?slug=eq.{mercado_slug}&select=id",
        headers=sb_headers(),
    )
    m_resp.raise_for_status()
    rows = m_resp.json()
    if not rows:
        raise RuntimeError(f"Mercado '{mercado_slug}' não cadastrado no Supabase.")
    mercado_id = rows[0]["id"]

    if "pdf" in mime_type:
        ext = "pdf"
    elif "png" in mime_type:
        ext = "png"
    elif "webp" in mime_type:
        ext = "webp"
    else:
        ext = "jpg"

    storage_path = f"{mercado_slug}/{file_hash[:16]}.{ext}"
    up_headers = {
        "apikey": SUPABASE_SERVICE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_KEY}",
        "Content-Type": mime_type,
        "x-upsert": "true",
    }

    up = await client.post(
        f"{SUPABASE_URL}/storage/v1/object/encartes/{storage_path}",
        headers=up_headers,
        content=file_bytes,
    )
    up.raise_for_status()
    arquivo_url = f"{SUPABASE_URL}/storage/v1/object/public/encartes/{storage_path}"

    hoje = date.today().isoformat()
    val_ini = parsed.get("validade_inicio") or hoje
    val_fim = parsed.get("validade_fim") or (date.today() + timedelta(days=3)).isoformat()

    e_resp = await client.post(
        f"{SUPABASE_URL}/rest/v1/encartes",
        headers=sb_headers({"Prefer": "return=representation"}),
        json={
            "mercado_id": mercado_id,
            "arquivo_url": arquivo_url,
            "arquivo_hash": file_hash,
            "tipo_arquivo": mime_type,
            "data_publicacao": hoje,
            "validade_inicio": val_ini,
            "validade_fim": val_fim,
            "status": "publicado",
            "raw_ai_json": parsed,
        },
    )
    e_resp.raise_for_status()
    encarte_id = e_resp.json()[0]["id"]

    ofertas_payload = []
    for item in parsed.get("ofertas") or []:
        conf = float(item.get("confianca_ia") or 0.0)
        u_base, p_base = calcular_preco_base(item)
        ofertas_payload.append({
            "encarte_id": encarte_id,
            "mercado_id": mercado_id,
            "nome_bruto": item.get("nome_bruto") or "Produto sem nome",
            "marca": item.get("marca"),
            "categoria": item.get("categoria") or "Outros",
            "quantidade": item.get("quantidade"),
            "unidade": item.get("unidade"),
            "preco_normal": item.get("preco_normal"),
            "preco_clube": item.get("preco_clube"),
            "preco_atacado": item.get("preco_atacado"),
            "qtd_minima_atacado": item.get("qtd_minima_atacado"),
            "unidade_base": u_base,
            "preco_por_unidade_base": p_base,
            "validade_inicio": item.get("validade_inicio") or val_ini,
            "validade_fim": item.get("validade_fim") or val_fim,
            "observacao": item.get("observacao"),
            "confianca_ia": conf,
            "status": "publicado" if conf >= 0.85 else "revisao",
        })

    if ofertas_payload:
        o_resp = await client.post(
            f"{SUPABASE_URL}/rest/v1/ofertas",
            headers=sb_headers(),
            json=ofertas_payload,
        )
        o_resp.raise_for_status()

    return len(ofertas_payload)


async def executar(dry_run: bool = False):
    config = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    min_w = config.get("min_image_width", 400)
    limit = config.get("max_images_per_source", 10)
    days_back = config.get("apify_days_back", 5)

    total_novas = 0
    async with (
        httpx.AsyncClient(timeout=60, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as web_client,
        httpx.AsyncClient(timeout=60, headers={"User-Agent": "ofertas-santo-angelo-collector/1.0"}) as sb_client,
    ):
        for fonte in config["fontes"]:
            if not fonte.get("ativo"):
                continue

            slug = fonte["mercado_slug"]
            print(f"\n🔎 Coletando: {fonte['nome']} ({slug})")
            try:
                if fonte["tipo"] == "stok_center":
                    candidatos = await coletar_stok_center(
                        web_client,
                        fonte["url"],
                        fonte.get("cidade_attr", "santo-ngelo"),
                        limit,
                    )
                elif fonte["tipo"] == "web_images":
                    candidatos = await coletar_midias_web(
                        fonte["url"],
                        min_w,
                        limit,
                        seguir_links=fonte.get("seguir_links_ofertas", True),
                    )
                elif fonte["tipo"] == "apify_instagram":
                    candidatos = await coletar_imagens_apify_instagram(
                        fonte["username"], limit, days_back
                    )
                elif fonte["tipo"] == "apify_instagram_stories":
                    candidatos = await coletar_stories_apify_instagram(
                        fonte["username"], limit
                    )
                else:
                    print(f"  [!] Tipo desconhecido: {fonte['tipo']}")
                    continue
            except Exception as e:
                print(f"  [x] Falha ao coletar URLs: {e}")
                continue

            print(f"  → {len(candidatos)} mídia(s) candidata(s) encontrada(s).")

            for cand in candidatos:
                media_url = cand["url"]
                contexto = cand.get("contexto", "")
                try:
                    r = await web_client.get(media_url)
                    r.raise_for_status()
                    file_bytes = r.content
                    mime = r.headers.get("content-type", "").split(";")[0].strip().lower()
                    if (not mime or mime == "application/octet-stream") and ".pdf" in media_url.lower():
                        mime = "application/pdf"
                    if not (mime.startswith("image/") or mime == "application/pdf"):
                        continue
                    if mime == "image/svg+xml" or len(file_bytes) < 12000:
                        continue

                    file_hash = hashlib.sha256(file_bytes).hexdigest()
                    if not dry_run and SUPABASE_URL and await ja_processado(sb_client, file_hash):
                        print(f"  [=] Já processado ({file_hash[:10]}), pulando.")
                        continue

                    parsed = analisar_midia_gemini(file_bytes, mime, contexto)
                    if not parsed.get("eh_encarte_de_ofertas") or not parsed.get("ofertas"):
                        print(f"  [-] Ignorado (não é encarte): {media_url[:75]}")
                        continue

                    qtd = len(parsed["ofertas"])
                    print(
                        f"  ✅ Encarte detectado! {qtd} ofertas "
                        f"(validade: {parsed.get('validade_inicio')} a {parsed.get('validade_fim')})"
                    )

                    if not dry_run:
                        salvas = await salvar_no_supabase(sb_client, slug, file_bytes, mime, file_hash, parsed)
                        total_novas += salvas
                except Exception as e:
                    print(f"  [x] Erro ao processar mídia {media_url[:65]}: {e}")

    print(f"\n🏁 Coleta finalizada! Total de novas ofertas salvas: {total_novas}")


def main():
    parser = argparse.ArgumentParser(description="Coletor automático de encartes de Santo Ângelo.")
    parser.add_argument("--dry-run", action="store_true", help="Testa coleta e extração sem gravar no Supabase")
    args = parser.parse_args()
    asyncio.run(executar(dry_run=args.dry_run))


if __name__ == "__main__":
    main()

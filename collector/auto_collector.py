"""
Coletor Automático de Encartes — Ofertas Santo Ângelo (RS)

O que este script faz automaticamente (ex: rodando 2x/dia no GitHub Actions):
  1. Lê collector/sources.json (sites oficiais, agregadores de Santo Ângelo e Instagram via Apify).
  2. Abre cada página com Playwright (Chromium headless), segue links de ofertas/encartes/tabloides
     e coleta imagens grandes + arquivos PDF de encartes.
  3. Deduplica cada arquivo por SHA-256 no Supabase (nunca processa o mesmo encarte duas vezes).
  4. Envia para o Gemini Vision (gemini-3.5-flash-lite), que:
     - Verifica primeiro se o arquivo é REALMENTE um encarte de ofertas (ignora logos/banners institucionais);
     - Extrai validade_inicio, validade_fim (Ofertas do Dia / Pontuais / Semanais) e todos os produtos.
  5. Faz upload do encarte no Supabase Storage e publica as ofertas automaticamente no banco.
"""

import argparse
import asyncio
import hashlib
import json
import os
from datetime import date, timedelta
from pathlib import Path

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
APIFY_TOKEN = os.getenv("APIFY_TOKEN", "")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

PROMPT_AUTO = """
Você é um analisador automático de encartes de supermercados brasileiros (Santo Ângelo - RS).
Data de hoje: {hoje}.

Primeiro avalie se esta imagem ou PDF é REALMENTE um encarte/tabloide/arte de ofertas com produtos e preços.
Se for apenas banner institucional, notícia, foto de fachada, logo, aviso sem preços ou imagem ilegível, retorne:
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
- Leia com máxima atenção o período de validade (ex: "Válido de 10/12 a 13/12", "Somente hoje", "Quarta do Hortifrúti") e preencha validade_inicio e validade_fim no formato YYYY-MM-DD usando o ano atual ({ano}).
- Se disser "somente hoje" ou mencionar apenas 1 dia, coloque validade_inicio igual a validade_fim.
- Converta preços com vírgula para ponto decimal (19,90 -> 19.90).
- Separe preco_normal, preco_clube e preco_atacado (com qtd_minima_atacado).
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


async def extrair_midias_da_pagina(page, min_width: int) -> tuple[list[str], list[str]]:
    """Extrai URLs de imagens grandes, PDFs e sublinks de páginas de ofertas."""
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
        if ".pdf" in low:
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


async def coletar_midias_web(url: str, min_width: int, limit: int, seguir_links: bool = True) -> list[str]:
    """Abre a página com Playwright, opcionalmente visita links de ofertas/encartes e retorna mídias candidatas."""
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
            # Aceita modal de geolocalização (ex.: Rede Vivo / Boa Vista) para carregar ofertas de Santo Ângelo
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

    # Prioriza PDFs primeiro, depois imagens
    pdfs = [u for u in todas if ".pdf" in u.lower()]
    imgs = [u for u in todas if ".pdf" not in u.lower()]
    return (pdfs + imgs)[:limit]


async def coletar_imagens_apify_instagram(username: str, limit: int) -> list[str]:
    """Coleta imagens recentes de um perfil público do Instagram via Apify."""
    if not APIFY_TOKEN:
        print(f"  [!] APIFY_TOKEN não configurado; pulando Instagram @{username}.")
        return []

    endpoint = (
        "https://api.apify.com/v2/acts/apify~instagram-post-scraper/run-sync-get-dataset-items"
        f"?token={APIFY_TOKEN}"
    )
    payload = {"username": [username], "resultsLimit": limit}
    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(endpoint, json=payload)
        resp.raise_for_status()
        posts = resp.json()

    urls: list[str] = []
    for post in posts:
        if post.get("displayUrl"):
            urls.append(post["displayUrl"])
        for child in post.get("childPosts", []):
            if child.get("displayUrl"):
                urls.append(child["displayUrl"])
    return urls[:limit]


def analisar_midia_gemini(file_bytes: bytes, mime_type: str) -> dict:
    hoje = date.today()
    prompt = PROMPT_AUTO.format(hoje=hoje.isoformat(), ano=hoje.year)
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

    total_novas = 0
    async with (
        httpx.AsyncClient(timeout=45, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as web_client,
        httpx.AsyncClient(timeout=45, headers={"User-Agent": "ofertas-santo-angelo-collector/1.0"}) as sb_client,
    ):
        for fonte in config["fontes"]:
            if not fonte.get("ativo"):
                continue

            slug = fonte["mercado_slug"]
            print(f"\n🔎 Coletando: {fonte['nome']} ({slug})")
            try:
                if fonte["tipo"] == "web_images":
                    midia_urls = await coletar_midias_web(
                        fonte["url"],
                        min_w,
                        limit,
                        seguir_links=fonte.get("seguir_links_ofertas", True),
                    )
                elif fonte["tipo"] == "apify_instagram":
                    midia_urls = await coletar_imagens_apify_instagram(fonte["username"], limit)
                else:
                    print(f"  [!] Tipo desconhecido: {fonte['tipo']}")
                    continue
            except Exception as e:
                print(f"  [x] Falha ao coletar URLs: {e}")
                continue

            print(f"  → {len(midia_urls)} mídia(s) candidata(s) encontrada(s).")

            for media_url in midia_urls:
                try:
                    r = await web_client.get(media_url)
                    r.raise_for_status()
                    file_bytes = r.content
                    mime = r.headers.get("content-type", "").split(";")[0].strip().lower()
                    if not mime and ".pdf" in media_url.lower():
                        mime = "application/pdf"
                    if not (mime.startswith("image/") or mime == "application/pdf"):
                        continue
                    if mime == "image/svg+xml" or len(file_bytes) < 12000:
                        continue

                    file_hash = hashlib.sha256(file_bytes).hexdigest()
                    if not dry_run and SUPABASE_URL and await ja_processado(sb_client, file_hash):
                        print(f"  [=] Já processado ({file_hash[:10]}), pulando.")
                        continue

                    parsed = analisar_midia_gemini(file_bytes, mime)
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

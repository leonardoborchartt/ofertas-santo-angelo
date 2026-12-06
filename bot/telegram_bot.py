"""
Bot do Telegram — Ofertas Santo Ângelo (RS)
Encaminhe fotos de encartes do WhatsApp/Instagram direto do celular para o app.

Fluxo:
  1. Você envia uma foto para o bot (com ou sem legenda).
  2. Se não tiver legenda com o mercado, o bot mostra botões com os mercados de Santo Ângelo.
  3. O bot deduplica via SHA-256, sobe a imagem no Supabase Storage, extrai com Gemini Vision
     e salva direto no Supabase (publicando automaticamente itens com confiança >= 85%).
  4. Se houver itens com baixa confiança, oferece botão para aprovar direto no Telegram
     (ou revisar pela aba Importar IA do App Web).
"""

import hashlib
import json
import os
from datetime import date, timedelta
from dotenv import load_dotenv
import httpx
from google import genai
from google.genai import types
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

load_dotenv()

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
SUPABASE_URL = os.environ["SUPABASE_URL"].rstrip("/")
SUPABASE_SERVICE_KEY = os.environ["SUPABASE_SERVICE_KEY"]
ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("TELEGRAM_ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}

MARKETS = [
    ("stok-center", "Stok Center"),
    ("atacadao", "Atacadão"),
    ("boa-vista", "Boa Vista"),
    ("rede-vivo", "Rede Vivo"),
    ("super-ceretta", "Super Ceretta"),
    ("supermercado-mattana", "Mattana"),
    ("supermercado-cripy", "Cripy"),
    ("supermercado-super-lar", "Super Lar"),
    ("supermercados-pague-menos", "Pague Menos"),
    ("supermercado-dido", "Dido"),
]
MARKET_SLUGS = {slug for slug, _ in MARKETS}

# Guarda fotos aguardando escolha do mercado via botão inline: {key: bytes}
PENDING_PHOTOS: dict[str, bytes] = {}

PROMPT_EXTRACAO = """
Você é um extrator especialista em encartes de supermercados brasileiros (RS).
Analise a imagem do encarte e retorne APENAS um JSON válido com a estrutura:
{
  "validade_inicio": "YYYY-MM-DD ou null",
  "validade_fim": "YYYY-MM-DD ou null",
  "ofertas": [
    {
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
    }
  ]
}
Regras:
- Converta preços com vírgula para ponto decimal (ex: 19,90 -> 19.90).
- Se houver preço exclusivo de clube/app/CPF, coloque em preco_clube.
- Se houver preço de atacado ("a partir de X un"), coloque em preco_atacado e qtd_minima_atacado.
- Se algum dado estiver borrado ou ambíguo, defina confianca_ia < 0.80.
"""


def is_admin(user_id: int) -> bool:
    return (not ADMIN_IDS) or (user_id in ADMIN_IDS)


def sb_headers(extra: dict | None = None) -> dict:
    h = {
        "apikey": SUPABASE_SERVICE_KEY,
        "Content-Type": "application/json",
    }
    if SUPABASE_SERVICE_KEY.startswith("eyJ"):
        h["Authorization"] = f"Bearer {SUPABASE_SERVICE_KEY}"
    if extra:
        h.update(extra)
    return h


def calcular_preco_base(item: dict) -> tuple[str | None, float | None]:
    precos = [
        p
        for p in (item.get("preco_normal"), item.get("preco_clube"), item.get("preco_atacado"))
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


async def processar_encarte(img_bytes: bytes, mercado_slug: str) -> tuple[str, str | None]:
    file_hash = hashlib.sha256(img_bytes).hexdigest()

    async with httpx.AsyncClient(timeout=60) as client:
        # 1. Deduplicação
        dup = await client.get(
            f"{SUPABASE_URL}/rest/v1/encartes?arquivo_hash=eq.{file_hash}&select=id",
            headers=sb_headers(),
        )
        dup.raise_for_status()
        if dup.json():
            return "⚠️ Este encarte já foi processado anteriormente (duplicado ignorado).", None

        # 2. Buscar ID do mercado
        m_resp = await client.get(
            f"{SUPABASE_URL}/rest/v1/mercados?slug=eq.{mercado_slug}&select=id,nome",
            headers=sb_headers(),
        )
        m_resp.raise_for_status()
        mercados = m_resp.json()
        if not mercados:
            return f"❌ Mercado `{mercado_slug}` não encontrado no Supabase. Rode `sql/seed-e-rls.sql`.", None
        mercado_id = mercados[0]["id"]
        mercado_nome = mercados[0]["nome"]

        # 3. Upload da imagem no Supabase Storage (bucket 'encartes')
        storage_path = f"{mercado_slug}/{file_hash[:16]}.jpg"
        up_headers = {
            "apikey": SUPABASE_SERVICE_KEY,
            "Content-Type": "image/jpeg",
            "x-upsert": "true",
        }
        if SUPABASE_SERVICE_KEY.startswith("eyJ"):
            up_headers["Authorization"] = f"Bearer {SUPABASE_SERVICE_KEY}"
        up = await client.post(
            f"{SUPABASE_URL}/storage/v1/object/encartes/{storage_path}",
            headers=up_headers,
            content=img_bytes,
        )
        up.raise_for_status()
        arquivo_url = f"{SUPABASE_URL}/storage/v1/object/public/encartes/{storage_path}"

        # 4. Extração com Gemini Vision
        g_client = genai.Client(api_key=GEMINI_API_KEY)
        response = g_client.models.generate_content(
            model=GEMINI_MODEL,
            contents=[
                PROMPT_EXTRACAO,
                types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )
        parsed = json.loads(response.text)
        hoje = date.today().isoformat()
        val_ini = parsed.get("validade_inicio") or hoje
        val_fim = parsed.get("validade_fim") or (date.today() + timedelta(days=3)).isoformat()
        itens = parsed.get("ofertas") or []

        # 5. Salvar encarte
        e_resp = await client.post(
            f"{SUPABASE_URL}/rest/v1/encartes",
            headers=sb_headers({"Prefer": "return=representation"}),
            json={
                "mercado_id": mercado_id,
                "arquivo_url": arquivo_url,
                "arquivo_hash": file_hash,
                "data_publicacao": hoje,
                "validade_inicio": val_ini,
                "validade_fim": val_fim,
                "status": "publicado",
                "raw_ai_json": parsed,
            },
        )
        e_resp.raise_for_status()
        encarte_id = e_resp.json()[0]["id"]

        # 6. Salvar ofertas
        publicadas = 0
        revisao = 0
        payload = []
        for item in itens:
            conf = float(item.get("confianca_ia") or 0.0)
            status = "publicado" if conf >= 0.85 else "revisao"
            if status == "publicado":
                publicadas += 1
            else:
                revisao += 1
            u_base, p_base = calcular_preco_base(item)
            payload.append({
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
                "status": status,
            })

        if payload:
            o_resp = await client.post(
                f"{SUPABASE_URL}/rest/v1/ofertas",
                headers=sb_headers(),
                json=payload,
            )
            o_resp.raise_for_status()

        resumo = (
            f"✅ *{mercado_nome}* processado!\n"
            f"• Total extraído: *{len(payload)}* ofertas\n"
            f"• Publicadas automaticamente: *{publicadas}*\n"
            f"• Aguardando revisão (<85%): *{revisao}*\n"
            f"• Validade: {val_ini} até {val_fim}"
        )
        return resumo, (encarte_id if revisao > 0 else None)


# ---------- Handlers Telegram ----------
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_admin(uid):
        await update.message.reply_text("⛔ Acesso restrito ao administrador.")
        return
    await update.message.reply_text(
        f"👋 Olá! Bot *Ofertas Santo Ângelo* ativo.\n"
        f"Seu Telegram ID: `{uid}`\n\n"
        f"📸 *Como usar:* basta encaminhar ou enviar a foto de um encarte aqui. "
        f"Você pode escrever o slug do mercado na legenda (ex: `stok-center`) ou tocar no botão do mercado logo após enviar.\n"
        f"Use /mercados para ver a lista de slugs.",
        parse_mode="Markdown",
    )


async def cmd_mercados(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    linhas = "\n".join(f"• `{slug}` — {nome}" for slug, nome in MARKETS)
    await update.message.reply_text(f"🏪 *Mercados cadastrados:*\n{linhas}", parse_mode="Markdown")


async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Acesso restrito.")
        return

    photo = update.message.photo[-1]
    tg_file = await photo.get_file()
    img_bytes = bytes(await tg_file.download_as_bytearray())
    caption = (update.message.caption or "").strip().lower()

    if caption in MARKET_SLUGS:
        msg = await update.message.reply_text(f"⏳ Extraindo encarte de `{caption}` com Gemini...", parse_mode="Markdown")
        try:
            resumo, encarte_pendente = await processar_encarte(img_bytes, caption)
            kb = None
            if encarte_pendente:
                kb = InlineKeyboardMarkup([[
                    InlineKeyboardButton("✅ Aprovar itens pendentes", callback_data=f"approve:{encarte_pendente}")
                ]])
            await msg.edit_text(resumo, parse_mode="Markdown", reply_markup=kb)
        except Exception as e:
            await msg.edit_text(f"❌ Erro ao processar: {e}")
        return

    # Sem legenda válida: pede escolha por botões inline
    photo_key = f"{update.effective_chat.id}_{update.message.message_id}"
    PENDING_PHOTOS[photo_key] = img_bytes

    rows = []
    for i in range(0, len(MARKETS), 2):
        row = [
            InlineKeyboardButton(nome, callback_data=f"mkt:{slug}:{photo_key}")
            for slug, nome in MARKETS[i : i + 2]
        ]
        rows.append(row)

    await update.message.reply_text(
        "🏪 De qual mercado de Santo Ângelo é este encarte?",
        reply_markup=InlineKeyboardMarkup(rows),
    )


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_admin(query.from_user.id):
        return

    data = query.data
    if data.startswith("mkt:"):
        _, slug, photo_key = data.split(":", 2)
        img_bytes = PENDING_PHOTOS.pop(photo_key, None)
        if not img_bytes:
            await query.edit_message_text("⚠️ Foto expirada da memória. Envie novamente.")
            return
        await query.edit_message_text(f"⏳ Extraindo encarte de `{slug}` com Gemini...", parse_mode="Markdown")
        try:
            resumo, encarte_pendente = await processar_encarte(img_bytes, slug)
            kb = None
            if encarte_pendente:
                kb = InlineKeyboardMarkup([[
                    InlineKeyboardButton("✅ Aprovar itens pendentes", callback_data=f"approve:{encarte_pendente}")
                ]])
            await query.edit_message_text(resumo, parse_mode="Markdown", reply_markup=kb)
        except Exception as e:
            await query.edit_message_text(f"❌ Erro ao processar: {e}")

    elif data.startswith("approve:"):
        encarte_id = data.split(":", 1)[1]
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.patch(
                f"{SUPABASE_URL}/rest/v1/ofertas?encarte_id=eq.{encarte_id}&status=eq.revisao",
                headers=sb_headers(),
                json={"status": "publicado"},
            )
            resp.raise_for_status()
        await query.edit_message_text(
            query.message.text + "\n\n🎉 *Itens pendentes aprovados e publicados no app!*",
            parse_mode="Markdown",
        )


def main():
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("mercados", cmd_mercados))
    app.add_handler(MessageHandler(filters.PHOTO, on_photo))
    app.add_handler(CallbackQueryHandler(on_callback))
    print("🤖 Bot Ofertas Santo Ângelo rodando...")
    app.run_polling()


if __name__ == "__main__":
    main()

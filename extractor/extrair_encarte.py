"""
Extrator CLI de encartes de supermercados (Santo Ângelo - RS) usando Gemini Vision.

Uso:
  set GEMINI_API_KEY=sua_chave_aqui
  python extrair_encarte.py caminho/do/encarte.jpg --mercado stok-center
"""

import argparse
import hashlib
import json
import mimetypes
import os
from pathlib import Path
from google import genai
from google.genai import types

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
- Se algum número ou nome estiver borrado ou ambíguo, defina confianca_ia < 0.80.
"""


def calcular_hash_arquivo(caminho: Path) -> str:
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


def enriquecer_oferta(mercado_slug: str, validade_inicio: str | None, validade_fim: str | None, item: dict) -> dict:
    precos = [p for p in (item.get("preco_normal"), item.get("preco_clube"), item.get("preco_atacado")) if isinstance(p, (int, float)) and p > 0]
    menor_preco = min(precos) if precos else None

    qtd = item.get("quantidade")
    unidade = (item.get("unidade") or "").lower()
    unidade_base = None
    preco_base = None

    if menor_preco and qtd and unidade:
        if unidade == "g":
            fator, unidade_base = qtd / 1000.0, "kg"
        elif unidade == "kg":
            fator, unidade_base = float(qtd), "kg"
        elif unidade == "ml":
            fator, unidade_base = qtd / 1000.0, "l"
        elif unidade == "l":
            fator, unidade_base = float(qtd), "l"
        else:
            fator, unidade_base = float(qtd), "un"

        if fator > 0:
            preco_base = round(menor_preco / fator, 2)

    confianca = float(item.get("confianca_ia") or 0.0)
    return {
        "mercado_slug": mercado_slug,
        **item,
        "validade_inicio": item.get("validade_inicio") or validade_inicio,
        "validade_fim": item.get("validade_fim") or validade_fim,
        "menor_preco_efetivo": menor_preco,
        "unidade_base": unidade_base,
        "preco_por_unidade_base": preco_base,
        "status": "publicado" if confianca >= 0.85 else "revisao",
    }


def extrair_encarte(caminho_imagem: Path, mercado_slug: str, modelo: str = "gemini-3.5-flash-lite") -> dict:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("Defina a variável de ambiente GEMINI_API_KEY antes de executar.")

    mime_type, _ = mimetypes.guess_type(str(caminho_imagem))
    mime_type = mime_type or "image/jpeg"
    bytes_img = caminho_imagem.read_bytes()

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=modelo,
        contents=[
            PROMPT_EXTRACAO,
            types.Part.from_bytes(data=bytes_img, mime_type=mime_type),
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.1,
        ),
    )

    dados_brutos = json.loads(response.text)
    ofertas = [
        enriquecer_oferta(
            mercado_slug,
            dados_brutos.get("validade_inicio"),
            dados_brutos.get("validade_fim"),
            item,
        )
        for item in dados_brutos.get("ofertas", [])
    ]

    return {
        "mercado_slug": mercado_slug,
        "arquivo": caminho_imagem.name,
        "arquivo_hash": calcular_hash_arquivo(caminho_imagem),
        "validade_inicio": dados_brutos.get("validade_inicio"),
        "validade_fim": dados_brutos.get("validade_fim"),
        "total_ofertas": len(ofertas),
        "ofertas": ofertas,
    }


def main():
    parser = argparse.ArgumentParser(description="Extrai ofertas de um encarte de supermercado via Gemini Vision.")
    parser.add_argument("imagem", type=Path, help="Caminho para a imagem do encarte (JPG/PNG/WebP)")
    parser.add_argument("--mercado", required=True, help="Slug do mercado (ex: stok-center, boa-vista, atacadao)")
    parser.add_argument("--modelo", default="gemini-3.5-flash-lite", help="Modelo Gemini (padrão: gemini-3.5-flash-lite)")
    parser.add_argument("--saida", type=Path, help="Arquivo JSON de saída (opcional)")
    args = parser.parse_args()

    resultado = extrair_encarte(args.imagem, args.mercado, args.modelo)
    texto_json = json.dumps(resultado, ensure_ascii=False, indent=2)

    if args.saida:
        args.saida.write_text(texto_json, encoding="utf-8")
        print(f"Salvo em {args.saida} ({resultado['total_ofertas']} ofertas).")
    else:
        print(texto_json)


if __name__ == "__main__":
    main()

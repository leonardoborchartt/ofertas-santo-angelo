const MARKETS = [
  { slug: "stok-center", nome: "Stok Center", bairro: "Sossego / Centro", camada: "1 + 2 (Site PDF + Instagram)" },
  { slug: "atacadao", nome: "Atacadão", bairro: "Boa Esperança", camada: "1 + 2 (WhatsApp + Instagram)" },
  { slug: "zat-atacadista", nome: "Zat Atacadista", bairro: "Vila Oliveira", camada: "2 + 3 (WhatsApp + Instagram)" },
  { slug: "boa-vista", nome: "Boa Vista Supermercados", bairro: "Centro", camada: "1 + 2 (Site + WhatsApp)" },
  { slug: "rede-vivo", nome: "Rede Vivo Supermercados", bairro: "Centro", camada: "1 + 2 (Site PDF + Clube)" },
  { slug: "super-ceretta", nome: "Super Ceretta", bairro: "Centro / Cohab", camada: "3 (Redes Sociais)" },
  { slug: "supermercado-mattana", nome: "Supermercado Mattana", bairro: "Hortência", camada: "3 (Redes Sociais)" },
  { slug: "supermercado-cripy", nome: "Supermercado Cripy", bairro: "Centro / Oliveira", camada: "3 (Redes Sociais)" },
  { slug: "supermercado-super-lar", nome: "Supermercado Super Lar", bairro: "Pippi", camada: "3 (Redes Sociais)" },
  { slug: "weinert-supermercados", nome: "Weinert Supermercados", bairro: "Centro / Pippi / Sossego", camada: "3 (Instagram Stories / Feed)" },
  { slug: "supermercado-dido", nome: "Supermercado e Açougue Dido", bairro: "Centro", camada: "3 (Redes Sociais)" }
];

const CATEGORIES = [
  "Todas", "Açougue", "Hortifrúti", "Mercearia", "Bebidas",
  "Laticínios", "Limpeza", "Higiene", "Padaria", "Outros"
];

const STORAGE_OFFERS = "osa_offers_v1";
const STORAGE_LIST = "osa_shopping_list_v1";
const STORAGE_SB = "osa_supabase_v1";

const STATUS_FILTERS = [
  { id: "todos", label: "Todas ativas" },
  { id: "hoje", label: "🔥 Ofertas do Dia (Só Hoje / Termina Hoje)" },
  { id: "pontual", label: "📅 Pontuais (2 a 4 dias)" },
  { id: "semanal", label: "🗓️ Semanais (5 a 8 dias)" },
  { id: "em_breve", label: "🔜 Começam em Breve" }
];

let offers = [];
let shoppingListIds = [];
let draftOffers = [];
let selectedFiles = [];
let activeCategory = "Todas";
let activeStatusFilter = "todos";

// ---------- Helpers ----------
const $ = (id) => document.getElementById(id);
const todayISO = () => new Date().toISOString().slice(0, 10);
const marketName = (slug) => MARKETS.find(m => m.slug === slug)?.nome || slug;
const fmtMoney = (v) => (typeof v === "number" && !Number.isNaN(v)) ? `R$ ${v.toFixed(2).replace(".", ",")}` : "—";

function addDaysISO(days) {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

function calcDerived(item) {
  const prices = [item.preco_normal, item.preco_clube, item.preco_atacado]
    .map(Number)
    .filter(v => !Number.isNaN(v) && v > 0);
  const menor = prices.length ? Math.min(...prices) : null;

  let unidade_base = null;
  let preco_por_unidade_base = null;
  const qtd = Number(item.quantidade);
  const u = (item.unidade || "").toLowerCase().trim();

  if (menor && qtd > 0 && u) {
    let fator = qtd;
    if (u === "g") { fator = qtd / 1000; unidade_base = "kg"; }
    else if (u === "kg") { fator = qtd; unidade_base = "kg"; }
    else if (u === "ml") { fator = qtd / 1000; unidade_base = "l"; }
    else if (u === "l") { fator = qtd; unidade_base = "l"; }
    else { fator = qtd; unidade_base = "un"; }
    if (fator > 0) preco_por_unidade_base = Number((menor / fator).toFixed(2));
  }

  return {
    ...item,
    id: item.id || crypto.randomUUID(),
    menor_preco_efetivo: menor,
    unidade_base,
    preco_por_unidade_base,
    criado_em: item.criado_em || new Date().toISOString()
  };
}

function diffDaysInclusive(iniISO, fimISO) {
  if (!iniISO || !fimISO) return null;
  const a = new Date(iniISO + "T00:00:00");
  const b = new Date(fimISO + "T00:00:00");
  const diff = Math.round((b - a) / 86400000) + 1;
  return diff > 0 ? diff : null;
}

function getTemporalInfo(o) {
  const today = todayISO();
  const ini = o.validade_inicio;
  const fim = o.validade_fim;
  const dias = diffDaysInclusive(ini, fim);

  if (fim && fim < today) {
    return { code: "vencida", label: "Vencida", badgeClass: "badge-warn", dias };
  }
  if (ini && ini > today) {
    const iniFmt = ini.split("-").reverse().slice(0, 2).join("/");
    return { code: "em_breve", label: `🔜 Começa ${iniFmt}`, badgeClass: "badge-breve", dias };
  }
  if (ini === today && fim === today) {
    return { code: "so_hoje", label: "🔥 Só Hoje", badgeClass: "badge-hoje", dias: 1 };
  }
  if (fim === today) {
    return { code: "termina_hoje", label: "⏰ Termina Hoje", badgeClass: "badge-hoje", dias };
  }
  if (dias && dias <= 4) {
    return { code: "pontual", label: `📅 Pontual (${dias}d)`, badgeClass: "badge-pontual", dias };
  }
  if (dias && dias <= 8) {
    return { code: "semanal", label: `🗓️ Semanal (${dias}d)`, badgeClass: "badge-semanal", dias };
  }
  return { code: "prolongada", label: "📦 Oferta Ativa", badgeClass: "badge-breve", dias };
}

function fmtShortDate(iso) {
  if (!iso) return "?";
  const parts = iso.split("-");
  return `${parts[2]}/${parts[1]}`;
}

function isOfferActive(o) {
  if (!o.validade_fim) return true;
  return o.validade_fim >= todayISO();
}

function normalizeProductKey(o) {
  const base = (o.nome_bruto || "")
    .toLowerCase()
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z0-9\s]/g, " ")
    .split(/\s+/)
    .filter(w => w.length > 2 && !["pct", "emb", "com", "para", "tradicional"].includes(w))
    .slice(0, 3)
    .join(" ");
  return `${base}|${o.unidade_base || ""}`;
}

// ---------- Persistence ----------
function saveState() {
  localStorage.setItem(STORAGE_OFFERS, JSON.stringify(offers));
  localStorage.setItem(STORAGE_LIST, JSON.stringify(shoppingListIds));
}

function loadState() {
  try {
    offers = JSON.parse(localStorage.getItem(STORAGE_OFFERS) || "[]");
    shoppingListIds = JSON.parse(localStorage.getItem(STORAGE_LIST) || "[]");
  } catch {
    offers = [];
    shoppingListIds = [];
  }
  if (!offers.length) seedDemoOffers(false);
}

function seedDemoOffers(notify = true) {
  const hoje = todayISO();
  const demo = [
    { mercado_slug: "stok-center", nome_bruto: "Arroz Parboilizado Tio João 5kg", marca: "Tio João", categoria: "Mercearia", quantidade: 5, unidade: "kg", preco_normal: 28.90, preco_clube: 26.49, preco_atacado: null, qtd_minima_atacado: null, validade_inicio: hoje, validade_fim: addDaysISO(3), observacao: "Clube Stok (encarte 4 dias)" },
    { mercado_slug: "atacadao", nome_bruto: "Arroz Parboilizado Tio João 5kg", marca: "Tio João", categoria: "Mercearia", quantidade: 5, unidade: "kg", preco_normal: 27.90, preco_clube: null, preco_atacado: 25.90, qtd_minima_atacado: 3, validade_inicio: hoje, validade_fim: addDaysISO(6), observacao: "Encarte semanal (a partir de 3 pct)" },
    { mercado_slug: "boa-vista", nome_bruto: "Costela Bovina Minga", marca: null, categoria: "Açougue", quantidade: 1, unidade: "kg", preco_normal: 24.90, preco_clube: null, preco_atacado: null, qtd_minima_atacado: null, validade_inicio: hoje, validade_fim: hoje, observacao: "Oferta Relâmpago do Dia" },
    { mercado_slug: "rede-vivo", nome_bruto: "Café Melitta Tradicional 500g", marca: "Melitta", categoria: "Mercearia", quantidade: 500, unidade: "g", preco_normal: 21.90, preco_clube: 19.49, preco_atacado: null, qtd_minima_atacado: null, validade_inicio: addDaysISO(-2), validade_fim: hoje, observacao: "Último dia no Clube Rede Vivo" },
    { mercado_slug: "stok-center", nome_bruto: "Leite UHT Integral Tirol 1L", marca: "Tirol", categoria: "Laticínios", quantidade: 1, unidade: "l", preco_normal: 4.59, preco_clube: null, preco_atacado: 4.19, qtd_minima_atacado: 12, validade_inicio: hoje, validade_fim: addDaysISO(2), observacao: "Pontual 3 dias · Caixa c/ 12" },
    { mercado_slug: "boa-vista", nome_bruto: "Cerveja Polar Latão 473ml", marca: "Polar", categoria: "Bebidas", quantidade: 473, unidade: "ml", preco_normal: 4.19, preco_clube: 3.79, preco_atacado: null, qtd_minima_atacado: null, validade_inicio: addDaysISO(1), validade_fim: addDaysISO(4), observacao: "Prévia: encarte de amanhã" },
    { mercado_slug: "super-ceretta", nome_bruto: "Tomate Longa Vida", marca: null, categoria: "Hortifrúti", quantidade: 1, unidade: "kg", preco_normal: 5.99, preco_clube: null, preco_atacado: null, qtd_minima_atacado: null, validade_inicio: hoje, validade_fim: hoje, observacao: "Hortifrúti do Dia" }
  ].map(calcDerived);

  offers = demo;
  saveState();
  renderAll();
  if (notify) alert("Ofertas de exemplo de Santo Ângelo carregadas!");
}

// ---------- Rendering ----------
function renderSelectors() {
  const qMarket = $("qMarket");
  const impMarket = $("impMarket");
  const opts = MARKETS.map(m => `<option value="${m.slug}">${m.nome}</option>`).join("");
  qMarket.innerHTML = `<option value="">Todos os mercados</option>` + opts;
  impMarket.innerHTML = opts;

  $("statusChips").innerHTML = STATUS_FILTERS.map(s =>
    `<button class="status-chip ${s.id === activeStatusFilter ? "active" : ""}" data-status="${s.id}">${s.label}</button>`
  ).join("");

  $("catChips").innerHTML = CATEGORIES.map(c =>
    `<button class="chip ${c === activeCategory ? "active" : ""}" data-cat="${c}">${c}</button>`
  ).join("");
}

function renderComparator() {
  const q = $("qSearch").value.trim().toLowerCase();
  const market = $("qMarket").value;
  const sort = $("qSort").value;
  const showExpired = $("showExpired").checked;

  const activeAll = offers.filter(isOfferActive);
  $("countOfertas").textContent = activeAll.length;

  // Stats (Ofertas do Dia + Pontuais + Semanais)
  const hojeCount = activeAll.filter(o => ["so_hoje", "termina_hoje"].includes(getTemporalInfo(o).code)).length;
  const pontualCount = activeAll.filter(o => getTemporalInfo(o).code === "pontual").length;
  const semanalCount = activeAll.filter(o => getTemporalInfo(o).code === "semanal").length;
  $("statsRow").innerHTML = `
    <div class="stat-card"><span>🔥 Ofertas do Dia (Só Hoje / Termina Hoje)</span><strong style="color:#fca5a5;">${hojeCount}</strong></div>
    <div class="stat-card"><span>📅 Pontuais (2 a 4 dias)</span><strong style="color:#d8b4fe;">${pontualCount}</strong></div>
    <div class="stat-card"><span>🗓️ Semanais (5 a 8 dias)</span><strong style="color:#7dd3fc;">${semanalCount}</strong></div>
    <div class="stat-card"><span>Total ativas em Santo Ângelo</span><strong>${activeAll.length}</strong></div>
  `;

  // Compute lowest price per normalized product key among active offers
  const minByKey = new Map();
  for (const o of activeAll) {
    const key = normalizeProductKey(o);
    const val = o.preco_por_unidade_base ?? o.menor_preco_efetivo;
    if (!val) continue;
    const prev = minByKey.get(key);
    if (!prev) minByKey.set(key, { min: val, count: 1 });
    else minByKey.set(key, { min: Math.min(prev.min, val), count: prev.count + 1 });
  }

  let list = offers.filter(o => {
    const t = getTemporalInfo(o);
    if (!showExpired && t.code === "vencida") return false;
    if (activeStatusFilter === "hoje" && !["so_hoje", "termina_hoje"].includes(t.code)) return false;
    if (activeStatusFilter === "pontual" && t.code !== "pontual") return false;
    if (activeStatusFilter === "semanal" && t.code !== "semanal") return false;
    if (activeStatusFilter === "em_breve" && t.code !== "em_breve") return false;
    if (market && o.mercado_slug !== market) return false;
    if (activeCategory !== "Todas" && o.categoria !== activeCategory) return false;
    if (q) {
      const hay = `${o.nome_bruto} ${o.marca || ""} ${marketName(o.mercado_slug)} ${o.categoria}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (sort === "menor_preco") {
    list.sort((a, b) => (a.menor_preco_efetivo ?? 999999) - (b.menor_preco_efetivo ?? 999999));
  } else if (sort === "menor_base") {
    list.sort((a, b) => (a.preco_por_unidade_base ?? 999999) - (b.preco_por_unidade_base ?? 999999));
  } else {
    list.sort((a, b) => (b.criado_em || "").localeCompare(a.criado_em || ""));
  }

  $("resultCount").textContent = `${list.length} oferta(s) exibida(s)`;

  if (!list.length) {
    $("offersGrid").innerHTML = `<div class="empty-state" style="grid-column:1/-1;">Nenhuma oferta encontrada. Tente limpar os filtros ou importe um encarte na aba <strong>Importar IA</strong>.</div>`;
    return;
  }

  $("offersGrid").innerHTML = list.map(o => {
    const key = normalizeProductKey(o);
    const cmp = minByKey.get(key);
    const val = o.preco_por_unidade_base ?? o.menor_preco_efetivo;
    const isBest = cmp && cmp.count > 1 && val === cmp.min;
    const inList = shoppingListIds.includes(o.id);
    const tInfo = getTemporalInfo(o);

    const badges = [];
    badges.push(`<span class="badge ${tInfo.badgeClass}">${tInfo.label}</span>`);
    if (isBest) badges.push(`<span class="badge badge-best">Menor preço da cidade</span>`);
    if (o.preco_clube) badges.push(`<span class="badge badge-clube">Clube: ${fmtMoney(o.preco_clube)}</span>`);
    if (o.preco_atacado) badges.push(`<span class="badge badge-clube">Atacado (${o.qtd_minima_atacado || "?"}+): ${fmtMoney(o.preco_atacado)}</span>`);

    const periodoTxt = (o.validade_inicio && o.validade_fim)
      ? (o.validade_inicio === o.validade_fim ? `Somente ${fmtShortDate(o.validade_fim)}` : `${fmtShortDate(o.validade_inicio)} até ${fmtShortDate(o.validade_fim)}`)
      : (o.validade_fim ? `Até ${fmtShortDate(o.validade_fim)}` : "Sem validade");

    return `
      <article class="offer-card ${isBest ? "best-deal" : ""}">
        <div>
          <div class="offer-top">
            <span class="market-tag">${marketName(o.mercado_slug)}</span>
            <span class="cat-tag">${o.categoria || "Outros"}</span>
          </div>
          <h3 class="offer-title">${o.nome_bruto}</h3>
          <div class="offer-meta">
            ${o.marca ? o.marca + " · " : ""}${o.quantidade || ""}${o.unidade || ""} ${o.observacao ? "· " + o.observacao : ""}
          </div>
        </div>

        <div class="price-box">
          <div>
            <span class="price-main">${fmtMoney(o.menor_preco_efetivo)}</span>
            ${o.preco_por_unidade_base ? `<span class="price-unit">(${fmtMoney(o.preco_por_unidade_base)}/${o.unidade_base})</span>` : ""}
          </div>
          ${o.preco_normal && o.menor_preco_efetivo < o.preco_normal ? `<div class="offer-meta">Normal: ${fmtMoney(o.preco_normal)}</div>` : ""}
          <div class="badges">${badges.join("")}</div>
        </div>

        <div class="offer-footer">
          <span>${periodoTxt}</span>
          <button class="btn btn-sm ${inList ? "btn-secondary" : "btn-primary"}" data-toggle-list="${o.id}">
            ${inList ? "Na lista ✓" : "+ Lista"}
          </button>
        </div>
      </article>
    `;
  }).join("");
}

function renderShoppingList() {
  const items = shoppingListIds.map(id => offers.find(o => o.id === id)).filter(Boolean);
  $("countLista").textContent = items.length;

  if (!items.length) {
    $("shoppingListContainer").innerHTML = `<div class="empty-state">Sua lista está vazia. Clique em <strong>+ Lista</strong> nas ofertas para montar sua compra comparada por mercado.</div>`;
    return;
  }

  const byMarket = {};
  let grandTotal = 0;
  for (const item of items) {
    const slug = item.mercado_slug;
    if (!byMarket[slug]) byMarket[slug] = [];
    byMarket[slug].push(item);
    grandTotal += item.menor_preco_efetivo || 0;
  }

  const cards = Object.entries(byMarket).map(([slug, list]) => {
    const subtotal = list.reduce((acc, i) => acc + (i.menor_preco_efetivo || 0), 0);
    return `
      <div class="list-group-card">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
          <strong>${marketName(slug)}</strong>
          <span style="color:#86efac; font-weight:700;">Subtotal: ${fmtMoney(subtotal)}</span>
        </div>
        ${list.map(i => `
          <div class="list-item">
            <div>
              <strong>${i.nome_bruto}</strong>
              <div class="offer-meta">${i.observacao || ""}</div>
            </div>
            <div style="display:flex; align-items:center; gap:10px;">
              <strong style="color:#86efac;">${fmtMoney(i.menor_preco_efetivo)}</strong>
              <button class="btn btn-danger btn-sm" data-toggle-list="${i.id}">Remover</button>
            </div>
          </div>
        `).join("")}
      </div>
    `;
  }).join("");

  $("shoppingListContainer").innerHTML = `
    <div class="stat-card" style="margin-bottom:14px; display:flex; justify-content:space-between; align-items:center;">
      <span>Total estimado (${items.length} itens em ${Object.keys(byMarket).length} mercado(s))</span>
      <strong style="color:#86efac;">${fmtMoney(grandTotal)}</strong>
    </div>
    ${cards}
  `;
}

function renderMarketsTab() {
  const activeAll = offers.filter(isOfferActive);
  $("marketsTbody").innerHTML = MARKETS.map(m => {
    const count = activeAll.filter(o => o.mercado_slug === m.slug).length;
    return `
      <tr>
        <td><strong>${m.nome}</strong></td>
        <td>${m.bairro}</td>
        <td style="color:var(--muted);">${m.camada}</td>
        <td><strong>${count}</strong></td>
      </tr>
    `;
  }).join("");
}

function renderDraftTable() {
  if (!draftOffers.length) {
    $("draftTbody").innerHTML = `<tr><td colspan="8" style="text-align:center; padding:28px; color:var(--muted);">Envie uma ou mais imagens de encarte ao lado para revisar antes de publicar.</td></tr>`;
    return;
  }

  $("draftTbody").innerHTML = draftOffers.map((o, idx) => {
    const pct = Math.round((o.confianca_ia || 0) * 100);
    const badge = pct >= 85
      ? `<span class="badge badge-best">${pct}%</span>`
      : `<span class="badge badge-warn">${pct}%</span>`;
    return `
      <tr>
        <td><input type="text" value="${(o.nome_bruto || "").replace(/"/g, "&quot;")}" data-draft="${idx}" data-field="nome_bruto" /></td>
        <td>${o.categoria || "Outros"}</td>
        <td><input type="number" step="0.01" value="${o.preco_normal ?? ""}" data-draft="${idx}" data-field="preco_normal" /></td>
        <td><input type="number" step="0.01" value="${o.preco_clube ?? ""}" data-draft="${idx}" data-field="preco_clube" /></td>
        <td><input type="number" step="0.01" value="${o.preco_atacado ?? ""}" data-draft="${idx}" data-field="preco_atacado" /></td>
        <td><input type="date" value="${o.validade_fim ?? ""}" data-draft="${idx}" data-field="validade_fim" /></td>
        <td>${badge}</td>
        <td><button class="btn btn-danger btn-sm" data-del-draft="${idx}">✕</button></td>
      </tr>
    `;
  }).join("");
}

function renderAll() {
  renderComparator();
  renderShoppingList();
  renderMarketsTab();
}

// ---------- Gemini Multi-Image Extractor ----------
async function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result.split(",")[1]);
    r.onerror = reject;
    r.readAsDataURL(file);
  });
}

async function runGeminiExtraction() {
  const apiKey = $("impApiKey").value.trim();
  const model = ($("impModel").value || "gemini-3.5-flash-lite").trim();
  const mercado = $("impMarket").value;

  if (!apiKey) { $("impStatus").textContent = "Informe sua chave da API Gemini."; return; }
  if (!selectedFiles.length) { $("impStatus").textContent = "Selecione pelo menos 1 imagem de encarte."; return; }

  localStorage.setItem("gemini_api_key", apiKey);
  $("btnRunAI").disabled = true;

  const prompt = `Você é um extrator especialista em encartes de supermercados brasileiros (RS).
Analise a imagem do encarte e retorne APENAS um JSON válido neste formato exato:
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
- Se algum dado estiver borrado ou duvidoso, coloque confianca_ia < 0.80.`;

  let totalAdded = 0;
  try {
    for (let i = 0; i < selectedFiles.length; i++) {
      const file = selectedFiles[i];
      $("impStatus").textContent = `Processando imagem ${i + 1} de ${selectedFiles.length} (${file.name})...`;
      const base64 = await fileToBase64(file);

      const resp = await fetch(
        `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent?key=${encodeURIComponent(apiKey)}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            contents: [{
              parts: [
                { text: prompt },
                { inline_data: { mime_type: file.type || "image/jpeg", data: base64 } }
              ]
            }],
            generationConfig: { responseMimeType: "application/json", temperature: 0.1 }
          })
        }
      );

      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error?.message || "Erro na API Gemini");

      const parsed = JSON.parse(data.candidates?.[0]?.content?.parts?.[0]?.text || "{}");
      const items = (parsed.ofertas || []).map(item => calcDerived({
        mercado_slug: mercado,
        ...item,
        validade_inicio: item.validade_inicio || parsed.validade_inicio || todayISO(),
        validade_fim: item.validade_fim || parsed.validade_fim || addDaysISO(3)
      }));

      draftOffers.push(...items);
      totalAdded += items.length;
      renderDraftTable();
    }

    $("impStatus").textContent = `Pronto! ${totalAdded} oferta(s) extraída(s). Revise ao lado e clique em "Publicar no Comparador".`;
  } catch (err) {
    $("impStatus").textContent = `Erro: ${err.message}`;
  } finally {
    $("btnRunAI").disabled = false;
  }
}

// ---------- Events ----------
document.addEventListener("click", (e) => {
  const tab = e.target.closest(".nav-tab");
  if (tab) {
    document.querySelectorAll(".nav-tab").forEach(b => b.classList.remove("active"));
    document.querySelectorAll(".view").forEach(v => v.classList.remove("active"));
    tab.classList.add("active");
    $(`view-${tab.dataset.view}`).classList.add("active");
    return;
  }

  const statusChip = e.target.closest(".status-chip");
  if (statusChip) {
    activeStatusFilter = statusChip.dataset.status;
    document.querySelectorAll(".status-chip").forEach(c => c.classList.toggle("active", c.dataset.status === activeStatusFilter));
    renderComparator();
    return;
  }

  const chip = e.target.closest(".chip");
  if (chip) {
    activeCategory = chip.dataset.cat;
    document.querySelectorAll(".chip").forEach(c => c.classList.toggle("active", c.dataset.cat === activeCategory));
    renderComparator();
    return;
  }

  const toggleBtn = e.target.closest("[data-toggle-list]");
  if (toggleBtn) {
    const id = toggleBtn.dataset.toggleList;
    if (shoppingListIds.includes(id)) shoppingListIds = shoppingListIds.filter(x => x !== id);
    else shoppingListIds.push(id);
    saveState();
    renderComparator();
    renderShoppingList();
    return;
  }

  const delDraft = e.target.closest("[data-del-draft]");
  if (delDraft) {
    draftOffers.splice(Number(delDraft.dataset.delDraft), 1);
    renderDraftTable();
  }
});

document.addEventListener("input", (e) => {
  if (e.target.dataset.draft !== undefined) {
    const idx = Number(e.target.dataset.draft);
    const field = e.target.dataset.field;
    const val = e.target.type === "number" ? (e.target.value === "" ? null : Number(e.target.value)) : e.target.value;
    draftOffers[idx][field] = val;
    draftOffers[idx] = calcDerived(draftOffers[idx]);
  }
});

["qSearch", "qMarket", "qSort", "showExpired"].forEach(id => {
  $(id).addEventListener("input", renderComparator);
  $(id).addEventListener("change", renderComparator);
});

// Dropzone multi-file
const dz = $("impDropzone");
dz.addEventListener("click", () => $("impFiles").click());
dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
dz.addEventListener("drop", (e) => {
  e.preventDefault();
  dz.classList.remove("dragover");
  handleSelectedFiles(Array.from(e.dataTransfer.files));
});
$("impFiles").addEventListener("change", () => handleSelectedFiles(Array.from($("impFiles").files)));

function handleSelectedFiles(files) {
  selectedFiles = files.filter(f => f.type.startsWith("image/"));
  $("impThumbs").innerHTML = "";
  selectedFiles.forEach(f => {
    const img = document.createElement("img");
    img.src = URL.createObjectURL(f);
    $("impThumbs").appendChild(img);
  });
  $("impStatus").textContent = `${selectedFiles.length} imagem(ns) pronta(s) para extração.`;
}

$("btnRunAI").addEventListener("click", runGeminiExtraction);

$("btnDiscardDraft").addEventListener("click", () => {
  draftOffers = [];
  renderDraftTable();
});

$("btnPublishDraft").addEventListener("click", async () => {
  if (!draftOffers.length) return;
  const ready = draftOffers.map(calcDerived);
  const cfg = getSbConfig();
  const token = sessionStorage.getItem("osa_sb_token");

  if (cfg.url && cfg.key && token) {
    $("impStatus").textContent = "Publicando ofertas na nuvem (Supabase)...";
    try {
      await publishDraftToSupabase(cfg, token, ready);
      await syncFromSupabase(false);
      draftOffers = [];
      renderDraftTable();
      $("impStatus").textContent = `Publicado no Supabase com sucesso (${ready.length} ofertas)!`;
      return;
    } catch (err) {
      $("impStatus").textContent = `Erro ao publicar no Supabase: ${err.message} (salvo localmente)`;
    }
  }

  offers = [...ready, ...offers];
  draftOffers = [];
  saveState();
  renderDraftTable();
  renderAll();
  if (!$("impStatus").textContent.startsWith("Erro")) {
    $("impStatus").textContent = "Ofertas publicadas no Comparador (base local)!";
  }
});

$("btnLoadPendingSb").addEventListener("click", async () => {
  const cfg = getSbConfig();
  const token = sessionStorage.getItem("osa_sb_token");
  if (!cfg.url || !cfg.key || !token) {
    $("impStatus").textContent = "Faça login como Admin na aba Mercados & Dados para revisar pendências do Bot.";
    return;
  }
  $("impStatus").textContent = "Carregando ofertas pendentes de revisão do Supabase...";
  try {
    const resp = await fetch(`${cfg.url}/rest/v1/ofertas?status=eq.revisao&select=*,mercados(slug)&order=criado_em.desc`, {
      headers: { apikey: cfg.key, Authorization: `Bearer ${token}` }
    });
    const rows = await resp.json();
    if (!resp.ok) throw new Error(rows.message || "Falha ao buscar pendências");
    draftOffers = rows.map(r => calcDerived({
      ...r,
      mercado_slug: r.mercados?.slug || "outro",
      supabase_id: r.id
    }));
    renderDraftTable();
    $("impStatus").textContent = `${draftOffers.length} oferta(s) pendente(s) carregada(s) para revisão.`;
  } catch (err) {
    $("impStatus").textContent = `Erro: ${err.message}`;
  }
});

$("btnCopyList").addEventListener("click", async () => {
  const items = shoppingListIds.map(id => offers.find(o => o.id === id)).filter(Boolean);
  if (!items.length) return;
  const byMarket = {};
  items.forEach(i => {
    const m = marketName(i.mercado_slug);
    if (!byMarket[m]) byMarket[m] = [];
    byMarket[m].push(`- ${i.nome_bruto}: ${fmtMoney(i.menor_preco_efetivo)}`);
  });
  const text = "🛒 *Lista de Ofertas — Santo Ângelo*\n\n" +
    Object.entries(byMarket).map(([m, lines]) => `*${m}*\n${lines.join("\n")}`).join("\n\n");
  await navigator.clipboard.writeText(text);
  alert("Lista copiada! Agora é só colar no WhatsApp.");
});

$("btnClearList").addEventListener("click", () => {
  shoppingListIds = [];
  saveState();
  renderComparator();
  renderShoppingList();
});

$("btnSeedDemo").addEventListener("click", () => seedDemoOffers(true));

$("btnExportBackup").addEventListener("click", () => {
  const blob = new Blob([JSON.stringify(offers, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `ofertas-santo-angelo-backup-${todayISO()}.json`;
  a.click();
});

$("inputImportBackup").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  if (!f) return;
  try {
    const parsed = JSON.parse(await f.text());
    if (!Array.isArray(parsed)) throw new Error("Arquivo inválido");
    offers = parsed.map(calcDerived);
    saveState();
    renderAll();
    alert(`Backup restaurado (${offers.length} ofertas).`);
  } catch (err) {
    alert("Erro ao importar: " + err.message);
  }
});

$("btnClearOffers").addEventListener("click", () => {
  if (!confirm("Apagar todas as ofertas salvas localmente?")) return;
  offers = [];
  shoppingListIds = [];
  saveState();
  renderAll();
});

// Supabase optional sync & admin auth
function getSbConfig() {
  const pub = window.OSA_PUBLIC_CONFIG || {};
  let local = {};
  try {
    local = JSON.parse(localStorage.getItem(STORAGE_SB) || "{}");
  } catch {}
  return {
    url: (local.url || pub.supabaseUrl || "").trim().replace(/\/$/, ""),
    key: (local.key || pub.supabaseAnonKey || "").trim()
  };
}

async function syncFromSupabase(showStatus = true) {
  const cfg = getSbConfig();
  if (!cfg.url || !cfg.key) {
    if (showStatus) $("sbStatus").textContent = "Salve a URL e Anon Key do Supabase primeiro.";
    return false;
  }
  if (showStatus) $("sbStatus").textContent = "Buscando ofertas em vw_ofertas_ativas...";
  try {
    const resp = await fetch(`${cfg.url}/rest/v1/vw_ofertas_ativas?select=*`, {
      headers: { apikey: cfg.key, Authorization: `Bearer ${cfg.key}` }
    });
    const rows = await resp.json();
    if (!resp.ok) throw new Error(rows.message || "Falha ao consultar Supabase");
    offers = rows.map(calcDerived);
    saveState();
    renderAll();
    if (showStatus) $("sbStatus").textContent = `Sincronizado! ${offers.length} oferta(s) carregadas da nuvem.`;
    return true;
  } catch (err) {
    if (showStatus) $("sbStatus").textContent = `Erro: ${err.message}`;
    return false;
  }
}

async function publishDraftToSupabase(cfg, token, items) {
  const headers = {
    apikey: cfg.key,
    Authorization: `Bearer ${token}`,
    "Content-Type": "application/json",
    Prefer: "return=representation"
  };

  // Se forem itens vindos da fila de revisão (já têm supabase_id), apenas atualiza e aprova
  const existing = items.filter(i => i.supabase_id);
  const fresh = items.filter(i => !i.supabase_id);

  for (const item of existing) {
    const res = await fetch(`${cfg.url}/rest/v1/ofertas?id=eq.${item.supabase_id}`, {
      method: "PATCH",
      headers,
      body: JSON.stringify({
        nome_bruto: item.nome_bruto,
        preco_normal: item.preco_normal,
        preco_clube: item.preco_clube,
        preco_atacado: item.preco_atacado,
        validade_fim: item.validade_fim || null,
        unidade_base: item.unidade_base,
        preco_por_unidade_base: item.preco_por_unidade_base,
        status: "publicado"
      })
    });
    if (!res.ok) throw new Error("Falha ao aprovar oferta pendente");
  }

  if (!fresh.length) return;

  // Agrupa novos itens por mercado_slug
  const bySlug = {};
  for (const it of fresh) {
    if (!bySlug[it.mercado_slug]) bySlug[it.mercado_slug] = [];
    bySlug[it.mercado_slug].push(it);
  }

  for (const [slug, group] of Object.entries(bySlug)) {
    const mResp = await fetch(`${cfg.url}/rest/v1/mercados?slug=eq.${encodeURIComponent(slug)}&select=id`, { headers });
    const mRows = await mResp.json();
    if (!mRows.length) throw new Error(`Mercado '${slug}' não encontrado no Supabase. Rode sql/seed-e-rls.sql.`);
    const mercadoId = mRows[0].id;

    // Cria registro de encarte
    const hash = `web-${slug}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const eResp = await fetch(`${cfg.url}/rest/v1/encartes`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        mercado_id: mercadoId,
        arquivo_url: "upload-web-admin",
        arquivo_hash: hash,
        data_publicacao: todayISO(),
        validade_inicio: group[0].validade_inicio || todayISO(),
        validade_fim: group[0].validade_fim || null,
        status: "publicado"
      })
    });
    const eRows = await eResp.json();
    if (!eResp.ok) throw new Error(eRows.message || "Falha ao criar encarte");
    const encarteId = eRows[0].id;

    const payload = group.map(o => ({
      encarte_id: encarteId,
      mercado_id: mercadoId,
      nome_bruto: o.nome_bruto,
      marca: o.marca || null,
      categoria: o.categoria || "Outros",
      quantidade: o.quantidade || null,
      unidade: o.unidade || null,
      preco_normal: o.preco_normal ?? null,
      preco_clube: o.preco_clube ?? null,
      preco_atacado: o.preco_atacado ?? null,
      qtd_minima_atacado: o.qtd_minima_atacado ?? null,
      unidade_base: o.unidade_base || null,
      preco_por_unidade_base: o.preco_por_unidade_base ?? null,
      validade_inicio: o.validade_inicio || null,
      validade_fim: o.validade_fim || null,
      observacao: o.observacao || null,
      confianca_ia: o.confianca_ia ?? 1.0,
      status: "publicado"
    }));

    const oResp = await fetch(`${cfg.url}/rest/v1/ofertas`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload)
    });
    if (!oResp.ok) {
      const err = await oResp.json();
      throw new Error(err.message || "Falha ao inserir ofertas");
    }
  }
}

$("btnSaveSb").addEventListener("click", () => {
  localStorage.setItem(STORAGE_SB, JSON.stringify({
    url: $("sbUrl").value.trim().replace(/\/$/, ""),
    key: $("sbKey").value.trim()
  }));
  $("sbStatus").textContent = "Credenciais do Supabase salvas no navegador.";
});

$("btnSyncSb").addEventListener("click", () => syncFromSupabase(true));

$("btnSbLogin").addEventListener("click", async () => {
  const cfg = getSbConfig();
  const email = $("sbEmail").value.trim();
  const password = $("sbPass").value;
  if (!cfg.url || !cfg.key) { $("sbStatus").textContent = "Salve URL e Anon Key do Supabase primeiro."; return; }
  if (!email || !password) { $("sbStatus").textContent = "Informe e-mail e senha do Admin."; return; }
  $("sbStatus").textContent = "Autenticando admin...";
  try {
    const resp = await fetch(`${cfg.url}/auth/v1/token?grant_type=password`, {
      method: "POST",
      headers: { apikey: cfg.key, "Content-Type": "application/json" },
      body: JSON.stringify({ email, password })
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error_description || data.msg || "Falha no login");
    sessionStorage.setItem("osa_sb_token", data.access_token);
    $("sbPass").value = "";
    $("sbStatus").textContent = `Admin conectado (${email}). Agora "Publicar no Comparador" envia direto para o Supabase!`;
  } catch (err) {
    $("sbStatus").textContent = `Erro no login: ${err.message}`;
  }
});

$("btnSbLogout").addEventListener("click", () => {
  sessionStorage.removeItem("osa_sb_token");
  $("sbStatus").textContent = "Sessão admin encerrada.";
});

// ---------- Init ----------
const pubCfg = window.OSA_PUBLIC_CONFIG || {};
const isAdminParam = new URLSearchParams(window.location.search).get("admin") === "1";
if (pubCfg.publicMode && !isAdminParam) {
  document.querySelectorAll(".admin-only").forEach(el => { el.style.display = "none"; });
}

$("impApiKey").value = localStorage.getItem("gemini_api_key") || "";
const initSb = getSbConfig();
$("sbUrl").value = initSb.url || "";
$("sbKey").value = initSb.key || "";

renderSelectors();
loadState();
renderAll();
if (initSb.url && initSb.key) {
  syncFromSupabase(false);
}

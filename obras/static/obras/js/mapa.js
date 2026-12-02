/* Mapa das obras (MapLibre GL). Só apresentação: os dados e as categorias vêm prontos do
   servidor (bloco JSON #obras-dados, trocado pelo HTMX a cada filtro). Sem JS, a lista e os
   indicadores continuam funcionando; sem internet, falta só o fundo (ruas e nomes). */
import * as maplibregl from "../vendor/maplibre/maplibre-gl.mjs";

// Fundo vetorial gratuito e sem chave. Se não carregar, o mapa usa um fundo liso.
const ESTILO_FUNDO = "https://tiles.openfreemap.org/styles/positron";
const LIMITES_PR = [[-54.62, -26.72], [-48.02, -22.52]];
const ORDEM = ["parada", "atrasada", "sem_inicio", "em_execucao", "cadastrada", "concluida", "cancelada", "outra"];
const ROTULOS = {
  parada: ["parada", "paradas"], atrasada: ["atrasada", "atrasadas"], sem_inicio: ["sem início", "sem início"],
  em_execucao: ["em execução", "em execução"], cadastrada: ["cadastrada", "cadastradas"],
  concluida: ["concluída", "concluídas"], cancelada: ["cancelada", "canceladas"], outra: ["outra situação", "outras situações"],
};
// Faixas dos municípios em ardósia: a cor fica reservada às situações das obras.
const FAIXAS = ["#e2e8f0", "#cbd5e1", "#94a3b8", "#64748b"];
const SEM_OBRA = "#f8fafc";
// Com menos faixas, os tons se espalham pela rampa em vez de ficar só nos escuros.
const TONS = { 1: [2], 2: [1, 3], 3: [0, 2, 3], 4: [0, 1, 2, 3] };
const tons = (k) => (TONS[k] || []).map((i) => FAIXAS[i]);
// Sem mouse (celular, tablet): o primeiro toque mostra os números, o segundo filtra.
const TOQUE = window.matchMedia("(hover: none)").matches;
const MOVIMENTO = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 600;
const PT = {
  "NavigationControl.ZoomIn": "Aproximar", "NavigationControl.ZoomOut": "Afastar",
  "NavigationControl.ResetBearing": "Voltar ao norte", "FullscreenControl.Enter": "Tela cheia",
  "FullscreenControl.Exit": "Sair da tela cheia", "AttributionControl.ToggleAttribution": "Créditos do mapa",
  "Popup.Close": "Fechar", "Map.Title": "Mapa",
  "CooperativeGesturesHandler.WindowsHelpText": "Use Ctrl + rolagem para aproximar o mapa",
  "CooperativeGesturesHandler.MacHelpText": "Use ⌘ + rolagem para aproximar o mapa",
  "CooperativeGesturesHandler.MobileHelpText": "Use dois dedos para mover o mapa",
};

let mapa, malha, dados, limitesMunicipio = {}, nomes = {};
let metrica = "n";             // colorir municípios por quantidade ("n") ou valor previsto ("v")
const ocultas = new Set();     // situações escondidas pela legenda (só no mapa)
let emFoco = null;             // município sob o mouse (no mapa ou no ranking)
let painel, legenda, dica, balao;
const marcadores = new Map();  // grupos desenhados como HTML (anel por situação)
const resumos = {};

/* ---------- utilidades ---------- */

const numero = (n) => Number(n).toLocaleString("pt-BR");
const plural = (n, c) => ROTULOS[c][n === 1 ? 0 : 1];
const maiuscula = (t) => t.charAt(0).toUpperCase() + t.slice(1);

function reais(v) {
  if (!v) return "R$ 0";
  for (const [limite, sufixo] of [[1e9, "bi"], [1e6, "mi"], [1e3, "mil"]]) {
    if (Math.abs(v) >= limite) return "R$ " + (v / limite).toLocaleString("pt-BR", { maximumFractionDigits: 1 }) + " " + sufixo;
  }
  return "R$ " + numero(Math.round(v));
}

function escapar(texto) {
  const d = document.createElement("div");
  d.textContent = texto;
  return d.innerHTML;
}

// As cores do Tailwind 4 são oklch(); o MapLibre recebe rgb, então convertemos pelo canvas.
const tinta = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
function cor(variavel) {
  const valor = getComputedStyle(document.documentElement).getPropertyValue(variavel).trim() || "#94a3b8";
  tinta.clearRect(0, 0, 1, 1);
  tinta.fillStyle = valor;
  tinta.fillRect(0, 0, 1, 1);
  const [r, g, b] = tinta.getImageData(0, 0, 1, 1).data;
  return `rgb(${r}, ${g}, ${b})`;
}

function lerDados() {
  const el = document.getElementById("obras-dados");
  return el ? JSON.parse(el.textContent) : null;
}

function caixa(coords, limites = [[180, 90], [-180, -90]]) {
  for (const c of coords) {
    if (typeof c[0] === "number") {
      limites[0][0] = Math.min(limites[0][0], c[0]); limites[0][1] = Math.min(limites[0][1], c[1]);
      limites[1][0] = Math.max(limites[1][0], c[0]); limites[1][1] = Math.max(limites[1][1], c[1]);
    } else caixa(c, limites);
  }
  return limites;
}

/* ---------- dados para o mapa ---------- */

// Obras no mesmo ponto (em geral, centro do município) se abrem numa espiral de ~55 m por
// volta: dá para clicar em cada uma de perto; de longe continuam agrupadas.
function pontosGeoJSON() {
  const porLugar = new Map();
  const features = [];
  dados.pontos.forEach((p) => {
    if (ocultas.has(p.c)) return;
    const chave = p.lat + "," + p.lon;
    const i = porLugar.get(chave) || 0;
    porLugar.set(chave, i + 1);
    let { lat, lon } = p;
    if (i) {
      const raio = 0.0005 * Math.sqrt(i), angulo = i * 2.39996;  // ângulo de ouro
      lat += raio * Math.sin(angulo);
      lon += (raio * Math.cos(angulo)) / Math.cos((lat * Math.PI) / 180);
    }
    features.push({ type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] }, properties: { id: p.id, c: p.c, a: p.a ? 1 : 0 } });
  });
  return { type: "FeatureCollection", features };
}

// Contagem e valor do município só com as situações visíveis.
function doMunicipio(cod) {
  const m = dados.municipios[String(cod)];
  const r = { n: 0, v: 0, c: {} };
  if (!m) return r;
  for (const c of ORDEM) {
    if (!m.c[c] || ocultas.has(c)) continue;
    r.c[c] = m.c[c];
    r.n += m.c[c];
    r.v += m.v[c] || 0;
  }
  return r;
}

// Limites "redondos" das faixas, pelos quartis dos municípios com obra.
function limitesFaixas(valores) {
  const v = valores.filter((x) => x > 0).sort((a, b) => a - b);
  if (!v.length) return [];
  const redondo = (x, arredondar = Math.round) => {
    if (metrica === "n") return Math.max(1, Math.round(x));
    const base = 10 ** Math.floor(Math.log10(x));
    return arredondar(x / base) * base;
  };
  // A 1ª faixa arredonda para baixo: R$ 160 viraria R$ 200 e ficaria com a cor do zero.
  const limites = [redondo(v[0], Math.floor)];
  for (const q of [0.5, 0.8, 0.95]) {
    const x = redondo(v[Math.min(v.length - 1, Math.floor(q * v.length))]);
    if (x > limites[limites.length - 1]) limites.push(x);
  }
  return limites;
}

/* ---------- camadas ---------- */

function estiloOffline() {
  return { version: 8, sources: {}, layers: [{ id: "fundo", type: "background", paint: { "background-color": "#eef1f4" } }] };
}

async function estiloFundo() {
  const parar = new AbortController();
  // O prazo vale até o corpo chegar: um servidor que manda o cabeçalho e trava não segura o mapa.
  const prazo = setTimeout(() => parar.abort(), 6000);
  try {
    const r = await fetch(ESTILO_FUNDO, { signal: parar.signal });
    if (!r.ok) throw new Error(r.status);
    const estilo = await r.json();
    // Sem escudos de rodovia, aeroportos e nomes de estados vizinhos: tiram atenção das obras.
    estilo.layers = estilo.layers.filter((l) => !/shield|airport|label_state/.test(l.id));
    return estilo;
  } catch {
    return estiloOffline();
  } finally {
    clearTimeout(prazo);
  }
}

function primeiraCamadaDeTexto() {
  return mapa.getStyle().layers.find((l) => l.type === "symbol")?.id;
}

function adicionarCamadas() {
  const antes = primeiraCamadaDeTexto();  // municípios ficam por baixo dos nomes de cidades
  mapa.addSource("veu", {
    type: "geojson",
    data: { type: "Feature", geometry: { type: "Polygon", coordinates: [[[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]]] } },
  });
  // Esmaece o entorno; o Paraná aparece por cima, com as faixas.
  mapa.addLayer({ id: "veu", type: "fill", source: "veu", paint: { "fill-color": "#f1f5f9", "fill-opacity": 0.6 } }, antes);
  mapa.addSource("municipios", { type: "geojson", data: malha, promoteId: "cod_ibge" });
  mapa.addLayer({
    id: "municipios", type: "fill", source: "municipios",
    // De perto, as faixas clareiam para as ruas aparecerem; o município filtrado vira só um véu.
    paint: {
      "fill-color": SEM_OBRA,
      "fill-opacity": ["interpolate", ["linear"], ["zoom"],
        8, ["case", ["boolean", ["feature-state", "ativo"], false], 0.35, ["boolean", ["feature-state", "foco"], false], 0.95, 0.78],
        12, ["case", ["boolean", ["feature-state", "ativo"], false], 0.15, ["boolean", ["feature-state", "foco"], false], 0.6, 0.4]],
    },
  }, antes);
  mapa.addLayer({
    id: "municipios-limite", type: "line", source: "municipios",
    // Malha em cinza claro: onde ela acaba é a divisa do estado.
    paint: { "line-color": "#cbd5e1", "line-width": ["interpolate", ["linear"], ["zoom"], 6, 0.5, 10, 1.2] },
  }, antes);
  mapa.addLayer({
    id: "municipio-destaque", type: "line", source: "municipios",
    paint: {
      "line-color": cor("--color-ink-900"),
      "line-width": ["case", ["boolean", ["feature-state", "ativo"], false], 2.5, ["boolean", ["feature-state", "foco"], false], 1.75, 0],
    },
  }, antes);

  // Obras: grupos calculados pelo MapLibre, com a contagem de cada situação dentro do grupo.
  const propriedades = {};
  ORDEM.forEach((c) => { propriedades[c] = ["+", ["case", ["==", ["get", "c"], c], 1, 0]]; });
  mapa.addSource("obras", { type: "geojson", data: pontosGeoJSON(), cluster: true, clusterRadius: 44, clusterMaxZoom: 14, clusterProperties: propriedades });

  const coresCat = ["match", ["get", "c"]];
  ORDEM.forEach((c) => coresCat.push(c, cor("--color-cat-" + c)));
  coresCat.push(cor("--color-cat-outra"));
  const ehParada = ["==", ["get", "c"], "parada"];
  // O zoom tem de ficar no topo da expressão; a situação decide dentro de cada parada.
  const raio = (parada, outra) => ["interpolate", ["linear"], ["zoom"],
    6, ["case", ehParada, parada, outra], 10, ["case", ehParada, parada + 2, outra + 2], 15, ["case", ehParada, parada + 4, outra + 4]];
  const soltos = ["!", ["has", "point_count"]];
  mapa.addLayer({
    id: "obras", type: "circle", source: "obras", filter: soltos,
    paint: {
      "circle-color": coresCat,
      // Parada tem segunda codificação além da cor: maior e com contorno escuro.
      "circle-radius": raio(6.5, 5),
      "circle-stroke-color": ["case", ehParada, cor("--color-ink-900"), ["==", ["get", "c"], "cancelada"], cor("--color-ink-700"), "#ffffff"],
      "circle-stroke-width": ["case", ehParada, 2.25, ["==", ["get", "c"], "cancelada"], 2, 1.5],
    },
  });
  // Local aproximado: miolo branco, como na legenda.
  mapa.addLayer({
    id: "obras-aprox", type: "circle", source: "obras", filter: ["all", soltos, ["==", ["get", "a"], 1]],
    paint: { "circle-color": "#ffffff", "circle-radius": ["interpolate", ["linear"], ["zoom"], 6, 1.6, 15, 2.8] },
  });
  mapa.addLayer({
    id: "obra-foco", type: "circle", source: "obras", filter: ["==", ["get", "id"], ""],
    paint: { "circle-color": "rgba(0,0,0,0)", "circle-radius": raio(11, 9.5), "circle-stroke-color": cor("--color-ink-900"), "circle-stroke-width": 2 },
  });
}

function pintarMunicipios() {
  if (!mapa.getSource("municipios")) return;
  mapa.removeFeatureState({ source: "municipios" });
  const valores = [];
  for (const f of malha.features) {
    const cod = f.properties.cod_ibge;
    const m = doMunicipio(cod);
    const valor = metrica === "n" ? m.n : m.v;
    valores.push(valor);
    mapa.setFeatureState({ source: "municipios", id: cod }, { valor, ativo: cod === dados.municipio_ativo_cod });
  }
  const limites = limitesFaixas(valores);
  const expressao = ["step", ["coalesce", ["feature-state", "valor"], 0], SEM_OBRA];
  const cores = tons(limites.length);
  limites.forEach((l, i) => expressao.push(l, cores[i]));
  mapa.setPaintProperty("municipios", "fill-color", limites.length ? expressao : SEM_OBRA);
  legenda.desenharEscala(limites);
  if (emFoco) focar(emFoco);
}

/* ---------- grupos (HTML) ---------- */

function anel(props, total) {
  let inicio = 0;
  const partes = [];
  ORDEM.forEach((c) => {
    if (!props[c]) return;
    const fim = inicio + (100 * props[c]) / total;
    partes.push(`var(--color-cat-${c}) ${inicio.toFixed(2)}% ${fim.toFixed(2)}%`);
    inicio = fim;
  });
  return `conic-gradient(${partes.join(", ")})`;
}

function frase(contagens) {
  return ORDEM.filter((c) => contagens[c]).map((c) => numero(contagens[c]) + " " + plural(contagens[c], c)).join(", ");
}

function criarGrupo(f) {
  const p = f.properties, n = p.point_count;
  const tamanho = n < 10 ? 36 : n < 100 ? 42 : 50;
  const el = document.createElement("button");
  el.type = "button";
  el.className = "fiscal-grupo";
  el.style.width = el.style.height = tamanho + "px";
  el.setAttribute("aria-label", `Grupo de ${numero(n)} obras: ${frase(p)}. Aproximar.`);
  el.innerHTML = `<span class="fiscal-grupo__anel" style="background:${anel(p, n)}"><span class="fiscal-grupo__n">${numero(n)}</span></span>`;
  el.addEventListener("click", async (e) => {
    e.stopPropagation();
    const zoom = await mapa.getSource("obras").getClusterExpansionZoom(p.cluster_id);
    mapa.easeTo({ center: f.geometry.coordinates, zoom: Math.min(zoom, 17), duration: MOVIMENTO });
  });
  el.addEventListener("mouseenter", () => painel.mostrarGrupo(p));
  el.addEventListener("mouseleave", () => painel.mostrarPadrao());
  return new maplibregl.Marker({ element: el }).setLngLat(f.geometry.coordinates);
}

function atualizarGrupos() {
  if (!mapa.getSource("obras") || !mapa.isSourceLoaded("obras")) return;
  const vistos = new Set();
  for (const f of mapa.querySourceFeatures("obras")) {
    if (!f.properties.cluster) continue;
    const id = f.properties.cluster_id;
    if (vistos.has(id)) continue;
    vistos.add(id);
    if (!marcadores.has(id)) marcadores.set(id, criarGrupo(f).addTo(mapa));
  }
  for (const [id, m] of marcadores) {
    if (!vistos.has(id)) { m.remove(); marcadores.delete(id); }
  }
}

function limparGrupos() {
  for (const m of marcadores.values()) m.remove();
  marcadores.clear();
}

/* ---------- painel do município (canto superior esquerdo) ---------- */

function barra(contagens, total) {
  return `<span class="fiscal-barra" aria-hidden="true">${ORDEM.filter((c) => contagens[c])
    .map((c) => `<span data-c="${c}" style="width:${((100 * contagens[c]) / total).toFixed(2)}%;background:var(--color-cat-${c})"></span>`).join("")}</span>`;
}

function listaContagens(contagens) {
  return `<ul class="fiscal-contagens">${ORDEM.filter((c) => contagens[c]).map((c) =>
    `<li><span class="fiscal-cor fiscal-cor--${c}" aria-hidden="true"></span><span>${escapar(maiuscula(plural(contagens[c], c)))}</span><span class="tabular-nums font-medium text-ink-900">${numero(contagens[c])}</span></li>`).join("")}</ul>`;
}

class Painel {
  onAdd() {
    this.el = document.createElement("div");
    this.el.className = "maplibregl-ctrl fiscal-painel";
    this.el.addEventListener("click", (e) => {
      if (e.target.closest("[data-voltar]")) trocarMunicipio("");
      const filtrar = e.target.closest("[data-filtrar]");
      if (filtrar) trocarMunicipio(filtrar.dataset.filtrar);
    });
    return this.el;
  }
  onRemove() { this.el.remove(); }

  mostrarPadrao() {
    if (dados.municipio_ativo_cod) return this.mostrarMunicipio(dados.municipio_ativo_cod);
    const visiveis = dados.pontos.filter((p) => !ocultas.has(p.c)).length;
    const comObra = Object.keys(dados.municipios).filter((cod) => doMunicipio(cod).n).length;
    const total = {};
    dados.pontos.forEach((p) => { if (!ocultas.has(p.c)) total[p.c] = (total[p.c] || 0) + 1; });
    this.el.innerHTML = `<p class="fiscal-painel__titulo">Paraná</p>
      <p class="mt-0.5 text-ink-600">${numero(visiveis)} ${visiveis === 1 ? "obra" : "obras"} no mapa, em ${numero(comObra)} ${comObra === 1 ? "município" : "municípios"}</p>
      ${visiveis ? `<div class="mt-2">${barra(total, visiveis)}</div>` : ""}
      <p class="mt-2 text-xs text-ink-500">${TOQUE ? "Toque" : "Passe o mouse"} num município para ver os números dele.</p>`;
  }

  mostrarMunicipio(cod) {
    const m = doMunicipio(cod);
    const ativo = cod === dados.municipio_ativo_cod;
    const nome = nomes[cod] || "Município";
    this.el.innerHTML = `<div class="flex items-start justify-between gap-2"><p class="fiscal-painel__titulo">${escapar(nome)}</p>${ativo ? '<span class="shrink-0 rounded-full bg-ink-900 px-2 py-0.5 text-xs font-medium text-white">Filtrado</span>' : ""}</div>
      ${m.n ? `<p class="mt-0.5 text-ink-600"><span class="font-semibold text-ink-900 tabular-nums">${numero(m.n)}</span> ${m.n === 1 ? "obra mostrada" : "obras mostradas"}, <span class="tabular-nums">${reais(m.v)}</span> previstos</p>
        <div class="mt-2">${barra(m.c, m.n)}</div><div class="mt-2">${listaContagens(m.c)}</div>`
        : '<p class="mt-0.5 text-ink-600">Nenhuma obra com estes filtros.</p>'}
      ${ativo ? '<button type="button" data-voltar class="mt-3 w-full rounded-button border border-ink-300 bg-white px-3 py-1.5 text-sm font-medium text-ink-800 hover:bg-ink-50 focus-ring">Voltar ao Paraná</button>'
        : !m.n ? ""
        : TOQUE ? `<button type="button" data-filtrar="${cod}" class="mt-3 w-full rounded-button bg-ink-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-ink-800 focus-ring">Ver só este município</button>`
        : '<p class="mt-2 text-xs text-ink-500">Clique para ver só este município.</p>'}`;
  }

  mostrarGrupo(p) {
    const n = p.point_count;
    this.el.innerHTML = `<p class="fiscal-painel__titulo">${numero(n)} obras próximas</p>
      <div class="mt-2">${barra(p, n)}</div><div class="mt-2">${listaContagens(p)}</div>
      <p class="mt-2 text-xs text-ink-500">Clique no grupo para aproximar.</p>`;
  }
}

/* ---------- legenda (canto inferior direito) ---------- */

const SETA = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="size-4 text-ink-500" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';

class Legenda {
  onAdd() {
    this.el = document.createElement("div");
    this.el.className = "maplibregl-ctrl fiscal-painel fiscal-legenda";
    const aberta = window.matchMedia("(min-width: 40rem)").matches;
    this.el.innerHTML = `<details${aberta ? " open" : ""}><summary>Legenda ${SETA}</summary>
      <div class="mt-2 space-y-3">
        <div><p class="mb-1 text-xs text-ink-500">Situação (clique para mostrar ou ocultar)</p><div data-situacoes></div>
          <p class="mt-1 flex items-center gap-2.5 text-ink-700"><span class="fiscal-cor fiscal-cor--aprox mx-0.5" aria-hidden="true"></span>Local aproximado (centro do município)</p></div>
        <div><p class="mb-1.5 text-xs text-ink-500">Municípios coloridos por</p>
          <div class="fiscal-segmentado" role="group" aria-label="Colorir municípios por">
            <button type="button" data-metrica="n" aria-pressed="true">Nº de obras</button>
            <button type="button" data-metrica="v" aria-pressed="false">Valor previsto</button>
          </div>
          <div class="fiscal-escala mt-2" data-escala></div></div>
      </div></details>`;
    this.el.addEventListener("click", (e) => {
      const item = e.target.closest("[data-situacao]");
      if (item) {
        const c = item.dataset.situacao;
        ocultas.has(c) ? ocultas.delete(c) : ocultas.add(c);
        redesenhar();
        this.el.querySelector(`[data-situacao="${c}"]`)?.focus();
        return;
      }
      const botao = e.target.closest("[data-metrica]");
      if (botao && botao.dataset.metrica !== metrica) {
        metrica = botao.dataset.metrica;
        this.el.querySelectorAll("[data-metrica]").forEach((b) => b.setAttribute("aria-pressed", String(b === botao)));
        pintarMunicipios();
      }
    });
    return this.el;
  }
  onRemove() { this.el.remove(); }

  desenharSituacoes(itens) {
    this.el.querySelector("[data-situacoes]").innerHTML = itens.length ? itens.map((i) => {
      const visivel = !ocultas.has(i.c);
      return `<button type="button" class="fiscal-legenda__item focus-ring" data-situacao="${escapar(i.c)}" aria-pressed="${visivel}">
        <span class="fiscal-cor ${visivel ? "fiscal-cor--" + escapar(i.c) : "fiscal-cor--oculta"}" aria-hidden="true"></span>
        <span class="fiscal-legenda__rotulo">${escapar(i.rotulo)}</span><span class="tabular-nums font-medium">${numero(i.n)}</span></button>`;
    }).join("") : '<p class="text-ink-600">Nenhuma obra com estes filtros.</p>';
  }

  desenharEscala(limites) {
    const cores = tons(limites.length);
    // Quantidade: faixas fechadas ("3–5"). Valor: só o piso de cada faixa ("300 mil"), que cabe.
    const faixas = [`<span style="--fiscal-faixa:${SEM_OBRA}">0</span>`].concat(limites.map((l, i) => {
      const proximo = limites[i + 1];
      let texto;
      if (metrica === "v") texto = reais(l).replace("R$ ", "") + (proximo === undefined ? "+" : "");
      else if (proximo === undefined) texto = numero(l) + "+";
      else texto = proximo - l === 1 ? numero(l) : numero(l) + "–" + numero(proximo - 1);
      return `<span style="--fiscal-faixa:${cores[i]}">${texto}</span>`;
    }));
    this.el.querySelector("[data-escala]").innerHTML = faixas.join("");
  }
}

/* ---------- botão "enquadrar" (junto do zoom) ---------- */

class Enquadrar {
  onAdd() {
    this.el = document.createElement("div");
    this.el.className = "maplibregl-ctrl maplibregl-ctrl-group";
    this.el.innerHTML = '<button type="button" class="fiscal-enquadrar" title="Enquadrar as obras mostradas" aria-label="Enquadrar as obras mostradas"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/></svg></button>';
    this.el.querySelector("button").addEventListener("click", () => enquadrar(MOVIMENTO));
    return this.el;
  }
  onRemove() { this.el.remove(); }
}

/* ---------- interação ---------- */

function focar(cod) {
  if (emFoco && emFoco !== cod) mapa.setFeatureState({ source: "municipios", id: emFoco }, { foco: false });
  emFoco = cod;
  if (cod) {
    mapa.setFeatureState({ source: "municipios", id: cod }, { foco: true });
    painel.mostrarMunicipio(cod);
  } else painel.mostrarPadrao();
  document.querySelectorAll("#mapa-lateral [data-municipio]").forEach((li) => {
    li.querySelector("a")?.classList.toggle("bg-ink-50", li.dataset.municipio === String(cod));
  });
}

function trocarMunicipio(codigo) {
  const campo = document.querySelector("#filtros-obras [name=municipio]");
  if (!campo) return;
  campo.value = String(codigo);
  campo.dispatchEvent(new Event("change", { bubbles: true }));  // o HTMX filtra no "change" e a caixa do filtro se atualiza
}

// Cada abertura do balão ganha um número; resposta de uma abertura anterior (outra obra, ou
// balão já fechado) é descartada em vez de aparecer no balão de agora.
let aberturaBalao = 0;

function carregarResumo(id) {
  const abertura = ++aberturaBalao;
  if (resumos[id]) { balao.setHTML(resumos[id]); return; }
  const atual = () => abertura === aberturaBalao && balao.isOpen();
  fetch(dados.url_resumo.replace("__ID__", encodeURIComponent(id)), { headers: { "HX-Request": "true" } })
    .then((r) => { if (!r.ok) throw new Error(r.status); return r.text(); })
    .then((html) => { resumos[id] = html; if (atual()) balao.setHTML(html); })
    .catch(() => { if (atual()) balao.setHTML('<p class="text-ink-600">Não foi possível carregar o resumo. Clique na obra de novo.</p>'); });
}

function ligarEventos() {
  dica = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 12, className: "fiscal-dica", maxWidth: "16rem" });
  // Sem closeOnClick: o MapLibre fecharia o balão recém-aberto ao clicar de uma obra em outra
  // (o fechamento da obra anterior roda no mesmo clique). O clique fora de obra fecha abaixo.
  balao = new maplibregl.Popup({ offset: 12, maxWidth: "20rem", focusAfterOpen: true, closeOnClick: false });
  balao.on("close", () => { aberturaBalao++; });

  mapa.on("mousemove", (e) => {
    // No toque o navegador simula um mousemove antes do clique; aqui só o clique conta.
    if (TOQUE) return;
    // Sobre um grupo (HTML), quem fala é o grupo: o evento também chega ao mapa por baixo.
    if (e.originalEvent.target.closest?.(".fiscal-grupo")) return;
    const obra = mapa.queryRenderedFeatures(e.point, { layers: ["obras"] })[0];
    if (obra) {
      const p = obra.properties;
      mapa.getCanvas().style.cursor = "pointer";
      mapa.setFilter("obra-foco", ["==", ["get", "id"], p.id]);
      const rotulo = (dados.legenda.find((i) => i.c === p.c) || {}).rotulo || p.c;
      dica.setLngLat(obra.geometry.coordinates)
        .setHTML(`<span class="font-medium text-ink-900">${escapar(rotulo)}</span>${p.a ? " · local aproximado" : ""}<br><span class="text-ink-500">Clique para ver o resumo</span>`)
        .addTo(mapa);
      return;
    }
    dica.remove();
    mapa.setFilter("obra-foco", ["==", ["get", "id"], ""]);
    const municipio = mapa.queryRenderedFeatures(e.point, { layers: ["municipios"] })[0];
    // Só município com obra visível é clicável: filtrar um vazio não leva a nada.
    mapa.getCanvas().style.cursor = municipio && doMunicipio(municipio.properties.cod_ibge).n ? "pointer" : "";
    const cod = municipio ? municipio.properties.cod_ibge : null;
    if (cod !== emFoco) focar(cod);
  });
  mapa.getCanvas().addEventListener("mouseleave", () => {
    if (TOQUE) return;
    dica.remove();
    mapa.setFilter("obra-foco", ["==", ["get", "id"], ""]);
    focar(null);
  });

  mapa.on("click", (e) => {
    const obra = mapa.queryRenderedFeatures(e.point, { layers: ["obras"] })[0];
    if (obra) {
      dica.remove();
      balao.setLngLat(obra.geometry.coordinates).setHTML('<p class="text-ink-500">Carregando…</p>').addTo(mapa);
      carregarResumo(obra.properties.id);
      return;
    }
    balao.remove();
    const municipio = mapa.queryRenderedFeatures(e.point, { layers: ["municipios"] })[0];
    const cod = municipio && municipio.properties.cod_ibge;
    if (TOQUE && cod !== emFoco) return focar(cod);  // 1º toque: só mostra os números
    if (cod && cod !== dados.municipio_ativo_cod && doMunicipio(cod).n) trocarMunicipio(cod);
  });

  mapa.on("render", atualizarGrupos);

  // Ranking da lateral: passar o mouse (ou o foco do teclado) acha o município no mapa.
  const lateral = (e) => e.target.closest && e.target.closest("#mapa-lateral [data-municipio]");
  const entrar = (e) => { const li = lateral(e); if (li) focar(Number(li.dataset.municipio)); };
  const sair = (e) => { if (lateral(e) && !(e.relatedTarget && lateral({ target: e.relatedTarget }))) focar(null); };
  document.addEventListener("mouseover", entrar);
  document.addEventListener("focusin", entrar);
  document.addEventListener("mouseout", sair);
  document.addEventListener("focusout", sair);

  // Tela cheia e modo apresentação: a rolagem aproxima direto (na página, pede Ctrl/⌘).
  document.addEventListener("fullscreenchange", ajustarGestos);
}

function ajustarGestos() {
  const livre = document.fullscreenElement || document.documentElement.classList.contains("fiscal-apresentacao");
  livre ? mapa.cooperativeGestures.disable() : mapa.cooperativeGestures.enable();
}

/* ---------- ciclo ---------- */

function enquadrar(duracao) {
  const { clientWidth: w, clientHeight: h } = mapa.getContainer();
  if (!w || !h) return;
  const opcoes = { padding: { top: 56, bottom: 56, left: 40, right: Math.min(120, w * 0.12) }, duration: duracao, maxZoom: 11 };
  const cod = dados.municipio_ativo_cod;
  if (cod && limitesMunicipio[cod]) return mapa.fitBounds(limitesMunicipio[cod], opcoes);
  const visiveis = dados.pontos.filter((p) => !ocultas.has(p.c));
  if (!visiveis.length) return mapa.fitBounds(LIMITES_PR, opcoes);
  const b = new maplibregl.LngLatBounds();
  visiveis.forEach((p) => b.extend([p.lon, p.lat]));
  mapa.fitBounds(b, opcoes);
}

// Redesenha pontos, faixas e painéis com os dados e as situações visíveis de agora.
function redesenhar() {
  limparGrupos();
  mapa.getSource("obras").setData(pontosGeoJSON());
  legenda.desenharSituacoes(dados.legenda || []);
  pintarMunicipios();
  if (!emFoco) painel.mostrarPadrao();
}

function aoFiltrar() {
  const novos = lerDados();
  if (!novos) return;
  // Guarda já: filtro que chega enquanto o fundo carrega é o que o "style.load" vai desenhar.
  dados = novos;
  // Situação que sumiu do filtro não fica "oculta" escondida para a próxima vez.
  for (const c of [...ocultas]) if (!dados.legenda.some((i) => i.c === c)) ocultas.delete(c);
  if (!mapa || !mapa.getSource("obras")) return;
  balao.remove();
  redesenhar();
  enquadrar(MOVIMENTO);
}

async function iniciar() {
  modoApresentacao();
  const el = document.getElementById("mapa-obras");
  dados = lerDados();
  if (!el || !dados || mapa) return;
  const [estilo, geo] = await Promise.all([estiloFundo(), fetch(el.dataset.malha).then((r) => r.json())]);
  malha = geo;
  for (const f of malha.features) {
    limitesMunicipio[f.properties.cod_ibge] = caixa(f.geometry.coordinates);
    nomes[f.properties.cod_ibge] = f.properties.nome;
  }
  mapa = new maplibregl.Map({
    container: el, style: estilo, bounds: LIMITES_PR, fitBoundsOptions: { padding: 24 },
    maxBounds: [[-62, -33], [-40, -16]], minZoom: 4.5, maxZoom: 18,
    dragRotate: false, pitchWithRotate: false, touchPitch: false, cooperativeGestures: true,
    attributionControl: false, locale: PT,
  });
  mapa.touchZoomRotate.disableRotation();
  mapa.keyboard.disableRotation();
  painel = new Painel();
  legenda = new Legenda();
  // Painel e legenda nos cantos de cima, que no enquadramento do PR caem sobre MS e SP.
  mapa.addControl(painel, "top-left");
  mapa.addControl(legenda, "top-right");
  mapa.addControl(new maplibregl.FullscreenControl(), "bottom-right");
  mapa.addControl(new Enquadrar(), "bottom-right");
  mapa.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
  mapa.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
  mapa.addControl(new maplibregl.AttributionControl({ compact: true, customAttribution: "Malha municipal: IBGE" }), "bottom-left");
  // Créditos começam recolhidos no botão "i": abertos, cobrem a parte de baixo do mapa no celular.
  mapa.once("idle", () => mapa.getContainer().querySelector(".maplibregl-ctrl-attrib")?.classList.remove("maplibregl-compact-show"));
  // "style.load" e não "load": os dados entram assim que o estilo existe, sem esperar os
  // tiles do fundo (que podem demorar ou nem vir, sem internet).
  // Estilo de fora que o MapLibre recusa não dispara "style.load": sem isto, o mapa ficaria sem
  // municípios e obras. O erro antes do "style.load" troca pelo fundo liso (só uma vez).
  const estiloRecusado = () => { mapa.off("error", estiloRecusado); mapa.setStyle(estiloOffline(), { diff: false }); };
  mapa.on("error", estiloRecusado);
  mapa.once("style.load", () => {
    mapa.off("error", estiloRecusado);
    adicionarCamadas();
    ligarEventos();
    redesenhar();
    enquadrar(0);
    ajustarGestos();
  });
  // Mapa que nasceu sem tamanho (painel oculto) enquadra quando ganhar tamanho.
  let semTamanho = !el.clientWidth || !el.clientHeight;
  new ResizeObserver(() => {
    mapa.resize();
    if (semTamanho && el.clientWidth && el.clientHeight && mapa.getSource("obras")) { semTamanho = false; enquadrar(0); }
  }).observe(el);
}

function modoApresentacao() {
  const botao = document.querySelector("[data-fiscal-apresentacao]");
  if (!botao) return;
  botao.hidden = false;
  botao.addEventListener("click", () => {
    const ativo = document.documentElement.classList.toggle("fiscal-apresentacao");
    botao.setAttribute("aria-pressed", String(ativo));
    const rotulo = botao.querySelector("[data-fiscal-apresentacao-rotulo]");
    if (rotulo) rotulo.textContent = ativo ? "Sair da apresentação" : "Modo apresentação";
    if (mapa) ajustarGestos();
  });
}

document.addEventListener("htmx:afterSettle", (e) => {
  if (e.target && e.target.id === "mapa-resultados") aoFiltrar();
});
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", iniciar);
else iniciar();

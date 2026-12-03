/* Mapa dos convênios da Itaipu (MapLibre GL). Um círculo por município, na sede, com área
   proporcional ao valor dos convênios; município só com patrocínio leva um círculo pequeno vazado.
   O clique carrega o painel do município (HTML pronto do servidor). Sem JS, a lista mostra tudo. */
import * as maplibregl from "../vendor/maplibre/maplibre-gl.mjs";

const ESTILO_FUNDO = "https://tiles.openfreemap.org/styles/positron";
const LIMITES_PR = [[-54.62, -26.72], [-48.02, -22.52]];
const PT = {
  "NavigationControl.ZoomIn": "Aproximar", "NavigationControl.ZoomOut": "Afastar",
  "FullscreenControl.Enter": "Tela cheia", "FullscreenControl.Exit": "Sair da tela cheia",
  "AttributionControl.ToggleAttribution": "Créditos do mapa", "Popup.Close": "Fechar", "Map.Title": "Mapa",
  "CooperativeGesturesHandler.WindowsHelpText": "Use Ctrl + rolagem para aproximar o mapa",
  "CooperativeGesturesHandler.MacHelpText": "Use ⌘ + rolagem para aproximar o mapa",
  "CooperativeGesturesHandler.MobileHelpText": "Use dois dedos para mover o mapa",
};

// As cores do Tailwind 4 são oklch(); o MapLibre recebe rgb, então convertemos pelo canvas.
const tinta = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
function cor(variavel, reserva = "#64748b") {
  const valor = getComputedStyle(document.documentElement).getPropertyValue(variavel).trim() || reserva;
  tinta.clearRect(0, 0, 1, 1);
  tinta.fillStyle = valor;
  tinta.fillRect(0, 0, 1, 1);
  const [r, g, b] = tinta.getImageData(0, 0, 1, 1).data;
  return `rgb(${r}, ${g}, ${b})`;
}

function estiloOffline() {
  return { version: 8, sources: {}, layers: [{ id: "fundo", type: "background", paint: { "background-color": "#eef1f4" } }] };
}

async function estiloFundo() {
  const parar = new AbortController();
  const prazo = setTimeout(() => parar.abort(), 6000);
  try {
    const r = await fetch(ESTILO_FUNDO, { signal: parar.signal });
    if (!r.ok) throw new Error(r.status);
    const estilo = await r.json();
    estilo.layers = estilo.layers.filter((l) => !/shield|airport|label_state/.test(l.id));
    return estilo;
  } catch {
    return estiloOffline();
  } finally {
    clearTimeout(prazo);
  }
}

const BRL = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL", notation: "compact", maximumFractionDigits: 1 });

function pontos(municipios) {
  return {
    type: "FeatureCollection",
    features: Object.entries(municipios).map(([cod, m]) => ({
      type: "Feature",
      id: Number(cod),
      geometry: { type: "Point", coordinates: [m.lon, m.lat] },
      properties: { cod, nome: m.nome, valor: m.valor, n: m.n, p: m.patrocinios },
    })),
  };
}

function dica(p) {
  const partes = [];
  if (p.n) partes.push(`${BRL.format(p.valor)} em ${p.n} convênio${p.n == 1 ? "" : "s"}`);
  if (p.p) partes.push(`${p.p} patrocínio${p.p == 1 ? "" : "s"}`);
  return `${p.nome}: ${partes.join(" e ")}`;
}

let mapa, dados, painel, pedido = 0, selecionado = null;

async function abrirPainel(cod, nome) {
  const meu = ++pedido;  // cliques rápidos: só a última resposta vale
  painel.innerHTML = `<p class="text-sm text-ink-600">Carregando ${nome || "município"}…</p>`;
  const url = new URL(dados.url_painel.replace("__COD__", cod), location.href);
  for (const [k, v] of Object.entries(dados.filtros)) url.searchParams.set(k, v);
  try {
    const r = await fetch(url, { headers: { "X-Requested-With": "fetch" } });
    if (!r.ok) throw new Error(r.status);
    const html = await r.text();
    if (meu !== pedido) return;
    painel.innerHTML = html;
    painel.scrollTop = 0;
  } catch {
    if (meu !== pedido) return;
    painel.innerHTML = `<p class="text-sm text-ink-600">Não foi possível carregar ${nome || "o município"}. Veja na <a class="underline" href="${dados.url_lista}?municipio=${cod}">lista</a>.</p>`;
  }
  if (selecionado !== null) mapa.setFeatureState({ source: "itaipu", id: selecionado }, { selecionado: false });
  // Município sem círculo neste recorte (ex.: nada no ano escolhido) abre o painel sem destaque.
  selecionado = dados.municipios[cod] ? Number(cod) : null;
  if (selecionado !== null) mapa.setFeatureState({ source: "itaipu", id: selecionado }, { selecionado: true });
  const busca = new URL(location.href);
  busca.searchParams.set("municipio", cod);
  history.replaceState(null, "", busca);
  manterMunicipioNosFiltros(cod);
}

// Os filtros vêm prontos do servidor com o município da carga da página; acompanham o clique.
function manterMunicipioNosFiltros(cod) {
  for (const form of document.querySelectorAll('form[role="search"]')) {
    let campo = form.querySelector('input[type="hidden"][name="municipio"]');
    if (!campo) {
      campo = Object.assign(document.createElement("input"), { type: "hidden", name: "municipio" });
      form.prepend(campo);
    }
    campo.value = cod;
  }
  for (const a of document.querySelectorAll('nav[aria-label="Filtrar por tipo e destino"] a[href]')) {
    const alvo = new URL(a.href, location.href);
    alvo.searchParams.set("municipio", cod);
    a.href = alvo.pathname + alvo.search;
  }
}

function adicionarCamadas(malha) {
  const texto = mapa.getStyle().layers.find((l) => l.type === "symbol")?.id;
  mapa.addSource("municipios", { type: "geojson", data: malha });
  mapa.addLayer({ id: "municipios-linha", type: "line", source: "municipios", paint: { "line-color": "#94a3b8", "line-width": 0.4, "line-opacity": 0.7 } }, texto);
  mapa.addSource("itaipu", { type: "geojson", data: pontos(dados.municipios) });
  // Mínimo 2: as paradas do "interpolate" precisam ser crescentes.
  const maior = Math.max(2, ...Object.values(dados.municipios).map((m) => m.valor));
  const tinta = cor("--color-ink-800", "#1e293b");
  mapa.addLayer({
    id: "itaipu-circulo", type: "circle", source: "itaipu",
    // Pequenos por cima dos grandes, para o município vizinho continuar clicável.
    layout: { "circle-sort-key": ["-", 0, ["get", "valor"]] },
    paint: {
      // Área proporcional ao valor (raiz), com mínimo legível e máximo que não cobre vizinhos.
      "circle-radius": ["case", [">", ["get", "valor"], 0],
        ["interpolate", ["linear"], ["sqrt", ["get", "valor"]], 0, 6, Math.sqrt(maior), 30], 5],
      "circle-color": tinta,
      "circle-opacity": ["case", [">", ["get", "valor"], 0], 0.72, 0],
      "circle-stroke-color": ["case", ["boolean", ["feature-state", "selecionado"], false], "#f59e0b", ["case", [">", ["get", "valor"], 0], "#ffffff", tinta]],
      "circle-stroke-width": ["case", ["boolean", ["feature-state", "selecionado"], false], 3, 1.5],
    },
  });
}

function ligarEventos() {
  const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 12 });
  mapa.on("mousemove", "itaipu-circulo", (e) => {
    mapa.getCanvas().style.cursor = "pointer";
    popup.setLngLat(e.features[0].geometry.coordinates).setText(dica(e.features[0].properties)).addTo(mapa);
  });
  mapa.on("mouseleave", "itaipu-circulo", () => { mapa.getCanvas().style.cursor = ""; popup.remove(); });
  mapa.on("click", "itaipu-circulo", (e) => {
    const p = e.features[0].properties;
    abrirPainel(p.cod, p.nome);
  });
}

async function iniciar() {
  const el = document.getElementById("mapa-itaipu");
  const bloco = document.getElementById("itaipu-dados");
  painel = document.getElementById("painel-municipio");
  if (!el || !bloco || !painel) return;
  dados = JSON.parse(bloco.textContent);
  const [estilo, malha] = await Promise.all([estiloFundo(), fetch(el.dataset.malha).then((r) => r.json())]);
  mapa = new maplibregl.Map({
    container: el, style: estilo, bounds: LIMITES_PR, fitBoundsOptions: { padding: 24 },
    maxBounds: [[-62, -33], [-40, -16]], minZoom: 4.5, maxZoom: 14,
    dragRotate: false, pitchWithRotate: false, touchPitch: false, cooperativeGestures: true,
    attributionControl: false, locale: PT,
  });
  mapa.touchZoomRotate.disableRotation();
  mapa.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
  mapa.addControl(new maplibregl.FullscreenControl(), "bottom-right");
  mapa.addControl(new maplibregl.AttributionControl({ compact: true, customAttribution: "Dados: relatórios mensais da Itaipu Binacional" }), "bottom-left");
  const estiloRecusado = () => { mapa.off("error", estiloRecusado); mapa.setStyle(estiloOffline(), { diff: false }); };
  mapa.on("error", estiloRecusado);
  mapa.once("style.load", () => {
    mapa.off("error", estiloRecusado);
    adicionarCamadas(malha);
    ligarEventos();
    if (dados.aberto) abrirPainel(dados.aberto, dados.municipios[dados.aberto]?.nome);
  });
  new ResizeObserver(() => mapa.resize()).observe(el);
}

iniciar();

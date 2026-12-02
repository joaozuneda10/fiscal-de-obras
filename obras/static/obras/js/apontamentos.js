/* Mapa de apontamentos (MapLibre GL). Um círculo por município, na sede, com a contagem; a cor
   diz de qual tribunal vêm os apontamentos. O clique carrega o painel do município (HTML pronto
   do servidor). Sem JS, a lista de apontamentos mostra tudo; sem internet, falta só o fundo. */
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

function pontos(municipios) {
  return {
    type: "FeatureCollection",
    features: Object.entries(municipios).map(([cod, m]) => ({
      type: "Feature",
      id: Number(cod),
      geometry: { type: "Point", coordinates: [m.lon, m.lat] },
      properties: {
        cod, nome: m.nome, n: m.tcepr + m.tcu,
        fonte: m.tcepr && m.tcu ? "ambos" : m.tcepr ? "tcepr" : "tcu",
      },
    })),
  };
}

let mapa, dados, painel, pedido = 0, selecionado = null;

async function abrirPainel(cod, nome) {
  const meu = ++pedido;  // cliques rápidos: só a última resposta vale
  painel.innerHTML = `<p class="text-sm text-ink-600">Carregando ${nome || "município"}…</p>`;
  const url = new URL(dados.url_painel.replace("__COD__", cod), location.href);
  for (const [k, v] of Object.entries(dados.filtros)) url.searchParams.set(k, v === "true" ? "1" : v);
  try {
    const r = await fetch(url, { headers: { "X-Requested-With": "fetch" } });
    if (!r.ok) throw new Error(r.status);
    const html = await r.text();
    if (meu !== pedido) return;
    painel.innerHTML = html;
    painel.scrollTop = 0;
  } catch {
    if (meu !== pedido) return;
    painel.innerHTML = `<p class="text-sm text-ink-600">Não foi possível carregar ${nome || "o município"}. Veja na <a class="underline" href="lista/?municipio=${cod}">lista</a>.</p>`;
  }
  if (selecionado !== null) mapa.setFeatureState({ source: "apontamentos", id: selecionado }, { selecionado: false });
  selecionado = Number(cod);
  mapa.setFeatureState({ source: "apontamentos", id: selecionado }, { selecionado: true });
  const busca = new URL(location.href);
  busca.searchParams.set("municipio", cod);
  history.replaceState(null, "", busca);
}

function adicionarCamadas(malha) {
  const texto = mapa.getStyle().layers.find((l) => l.type === "symbol")?.id;
  mapa.addSource("municipios", { type: "geojson", data: malha });
  mapa.addLayer({ id: "municipios-linha", type: "line", source: "municipios", paint: { "line-color": "#94a3b8", "line-width": 0.4, "line-opacity": 0.7 } }, texto);
  mapa.addSource("apontamentos", { type: "geojson", data: pontos(dados.municipios) });
  // Mínimo 2: as paradas do "interpolate" precisam ser crescentes mesmo se todo município tiver 1.
  const maior = Math.max(2, ...Object.values(dados.municipios).map((m) => m.tcepr + m.tcu));
  mapa.addLayer({
    id: "apontamentos-circulo", type: "circle", source: "apontamentos",
    // Círculos pequenos por cima dos grandes, para o município vizinho continuar clicável.
    layout: { "circle-sort-key": ["-", 0, ["get", "n"]] },
    paint: {
      // Área proporcional ao número (raiz), com mínimo legível e máximo que não cobre vizinhos.
      "circle-radius": ["interpolate", ["linear"], ["sqrt", ["get", "n"]], 1, 7, Math.sqrt(maior), 26],
      "circle-color": ["match", ["get", "fonte"], "tcepr", cor("--color-fonte-tcepr"), "tcu", cor("--color-fonte-tcu"), cor("--color-fonte-ambos")],
      "circle-opacity": 0.85,
      "circle-stroke-color": ["case", ["boolean", ["feature-state", "selecionado"], false], "#0f172a", "#ffffff"],
      "circle-stroke-width": ["case", ["boolean", ["feature-state", "selecionado"], false], 3, 1.5],
    },
  });
  mapa.addLayer({
    id: "apontamentos-numero", type: "symbol", source: "apontamentos",
    layout: { "text-field": ["to-string", ["get", "n"]], "text-size": 11, "text-font": ["Noto Sans Bold"], "text-allow-overlap": true, "symbol-sort-key": ["-", 0, ["get", "n"]] },
    paint: { "text-color": "#ffffff" },
  });
}

function ligarEventos() {
  const dica = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 12 });
  mapa.on("mousemove", "apontamentos-circulo", (e) => {
    mapa.getCanvas().style.cursor = "pointer";
    const p = e.features[0].properties;
    dica.setLngLat(e.features[0].geometry.coordinates).setText(`${p.nome}: ${p.n} apontamento${p.n == 1 ? "" : "s"}`).addTo(mapa);
  });
  mapa.on("mouseleave", "apontamentos-circulo", () => { mapa.getCanvas().style.cursor = ""; dica.remove(); });
  mapa.on("click", "apontamentos-circulo", (e) => {
    const p = e.features[0].properties;
    abrirPainel(p.cod, p.nome);
  });
}

async function iniciar() {
  const el = document.getElementById("mapa-apontamentos");
  const bloco = document.getElementById("apontamentos-dados");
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
  mapa.addControl(new maplibregl.AttributionControl({ compact: true, customAttribution: "Dados: TCE-PR (PIT) e TCU" }), "bottom-left");
  const estiloRecusado = () => { mapa.off("error", estiloRecusado); mapa.setStyle(estiloOffline(), { diff: false }); };
  mapa.on("error", estiloRecusado);
  mapa.once("style.load", () => {
    mapa.off("error", estiloRecusado);
    // O fundo liso (sem internet) não tem fontes: sem rótulos com número, o tamanho já informa.
    const temFontes = Boolean(mapa.getStyle().glyphs);
    adicionarCamadas(malha);
    if (!temFontes) mapa.removeLayer("apontamentos-numero");
    ligarEventos();
    if (dados.aberto && dados.municipios[dados.aberto]) abrirPainel(dados.aberto, dados.municipios[dados.aberto].nome);
  });
  new ResizeObserver(() => mapa.resize()).observe(el);
}

iniciar();

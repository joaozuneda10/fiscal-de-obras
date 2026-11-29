/* Mapa das obras. Só apresentação: os dados e as categorias vêm prontos do servidor
   (bloco JSON #obras-dados, trocado pelo HTMX a cada filtro). Sem JS, a lista e os
   indicadores continuam funcionando. */
(function () {
  "use strict";

  var mapa, camadaPontos, camadaMunicipios, malha, legenda, voltar;
  // Ordem de gravidade: usada no anel dos grupos e na legenda.
  var ORDEM = ["parada", "atrasada", "sem_inicio", "em_execucao", "cadastrada", "concluida", "cancelada", "outra"];
  var resumos = {};

  function cor(nome) {
    return getComputedStyle(document.documentElement).getPropertyValue(nome).trim();
  }

  function lerDados() {
    var el = document.getElementById("obras-dados");
    return el ? JSON.parse(el.textContent) : null;
  }

  function escapar(texto) {
    var d = document.createElement("div");
    d.textContent = texto;
    return d.innerHTML;
  }

  function formatar(n) {
    return Number(n).toLocaleString("pt-BR");
  }

  // Anel do grupo: cada situação ocupa a fração do círculo proporcional ao número de obras.
  function anel(cats) {
    var conta = {}, total = cats.length, inicio = 0, partes = [];
    cats.forEach(function (c) { conta[c] = (conta[c] || 0) + 1; });
    ORDEM.forEach(function (c) {
      if (!conta[c]) return;
      var fim = inicio + (100 * conta[c]) / total;
      partes.push("var(--color-cat-" + c + ") " + inicio.toFixed(2) + "% " + fim.toFixed(2) + "%");
      inicio = fim;
    });
    return "conic-gradient(" + partes.join(", ") + ")";
  }

  function estiloPonto(c) {
    var borda = cor("--fiscal-borda");
    if (c === "parada") {
      // Segunda codificação além da cor: maior e com contorno escuro.
      return { radius: 10, weight: 2.5, color: cor("--fiscal-texto"), fillColor: cor("--color-cat-parada"), fillOpacity: 1 };
    }
    if (c === "cancelada") {
      return { radius: 7, weight: 2, color: cor("--fiscal-contorno"), fillColor: borda, fillOpacity: 1 };
    }
    return { radius: 8, weight: 1.5, color: borda, fillColor: cor("--color-cat-" + c), fillOpacity: 0.95 };
  }

  function carregarResumo(popup, id, url) {
    if (resumos[id]) { popup.setContent(resumos[id]); return; }
    fetch(url.replace("__ID__", encodeURIComponent(id)), { headers: { "HX-Request": "true" } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (html) { resumos[id] = html; popup.setContent(html); popup.update(); })
      .catch(function () { popup.setContent('<p class="text-ink-600">Não foi possível carregar o resumo. Tente de novo.</p>'); });
  }

  function desenharPontos(dados) {
    if (camadaPontos) mapa.removeLayer(camadaPontos);
    camadaPontos = L.markerClusterGroup({
      showCoverageOnHover: false, maxClusterRadius: 40, chunkedLoading: true,
      iconCreateFunction: function (grupo) {
        var n = grupo.getChildCount();
        var tamanho = n < 10 ? 36 : n < 100 ? 42 : 50;
        var cats = grupo.getAllChildMarkers().map(function (m) { return m.options.categoria; });
        return L.divIcon({
          html: '<span class="fiscal-grupo__anel" style="background:' + anel(cats) + '"><span class="fiscal-grupo__n">' + formatar(n) + "</span></span>",
          className: "fiscal-grupo", iconSize: L.point(tamanho, tamanho)
        });
      }
    });
    dados.pontos.forEach(function (p) {
      var opcoes = estiloPonto(p.c);
      opcoes.categoria = p.c;
      var m = L.circleMarker([p.lat, p.lon], opcoes);
      // O conteúdo do balão vem do servidor só ao clicar, para não pesar o JSON do mapa.
      m.bindPopup('<p class="text-ink-500">Carregando…</p>', { maxWidth: 320, minWidth: 240, autoPanPadding: [56, 56] });
      m.on("popupopen", function (e) { carregarResumo(e.popup, p.id, dados.url_resumo); });
      camadaPontos.addLayer(m);
    });
    mapa.addLayer(camadaPontos);
  }

  function desenharMunicipios(dados) {
    if (!malha) return;
    var contagem = dados.por_municipio || {};
    var maximo = Math.max.apply(null, [1].concat(Object.keys(contagem).map(function (k) { return contagem[k]; })));
    // Cor neutra: vermelho fica reservado às obras paradas.
    var corFundo = cor("--fiscal-calor");
    var corBorda = cor("--fiscal-limite-municipio");
    if (camadaMunicipios) mapa.removeLayer(camadaMunicipios);
    camadaMunicipios = L.geoJSON(malha, {
      style: function (f) {
        var n = contagem[String(f.properties.cod_ibge)] || 0;
        return { color: corBorda, weight: 0.5, opacity: 0.5, fillColor: corFundo, fillOpacity: n ? 0.05 + 0.25 * Math.sqrt(n / maximo) : 0 };
      },
      onEachFeature: function (f, layer) {
        var n = contagem[String(f.properties.cod_ibge)] || 0;
        layer.bindTooltip(escapar(f.properties.nome) + ": " + formatar(n) + (n === 1 ? " obra mostrada" : " obras mostradas"), { sticky: true });
        layer.on("click", function () { filtrarMunicipio(f.properties.cod_ibge); });
      }
    });
    camadaMunicipios.addTo(mapa);
    camadaMunicipios.bringToBack();
  }

  function formulario() {
    return document.getElementById("filtros-obras");
  }

  function filtrarMunicipio(codigo) {
    var form = formulario();
    var campo = form && form.querySelector("[name=municipio]");
    if (!campo) return;
    campo.value = String(codigo);
    campo.dispatchEvent(new Event("change", { bubbles: true }));  // o HTMX filtra no "change" e a caixa do filtro se atualiza
  }

  // Legenda dentro do mapa: só as situações presentes no filtro, com a contagem.
  var Legenda = L.Control.extend({
    options: { position: "bottomright" },
    onAdd: function () {
      this._div = L.DomUtil.create("div", "fiscal-legenda-mapa");
      L.DomEvent.disableClickPropagation(this._div);
      return this._div;
    },
    atualizar: function (itens) {
      if (!itens.length) { this._div.hidden = true; return; }
      this._div.hidden = false;
      this._div.innerHTML = '<p class="mb-1 font-semibold">Situação</p><ul>' + itens.map(function (i) {
        return '<li><span class="fiscal-cor fiscal-cor--' + escapar(i.c) + '" aria-hidden="true"></span>' +
          escapar(i.rotulo) + '<span class="tabular-nums font-medium">' + formatar(i.n) + "</span></li>";
      }).join("") + "</ul>";
    }
  });

  // "Voltar ao Paraná": aparece quando há município filtrado; limpa só esse filtro.
  var Voltar = L.Control.extend({
    options: { position: "topright" },
    onAdd: function () {
      var b = L.DomUtil.create("button", "fiscal-voltar rounded-button border border-ink-300 bg-white px-3 py-1.5 text-sm font-medium text-ink-800 shadow hover:bg-ink-50 focus-ring");
      b.type = "button";
      L.DomEvent.disableClickPropagation(b);
      L.DomEvent.on(b, "click", function () {
        var form = formulario();
        var campo = form && form.querySelector("[name=municipio]");
        if (!campo) return;
        campo.value = "";
        campo.dispatchEvent(new Event("change", { bubbles: true }));  // o HTMX filtra no "change" e a caixa do filtro se atualiza
      });
      this._b = b;
      return b;
    },
    atualizar: function (nome) {
      this._b.hidden = !nome;
      this._b.textContent = nome ? "Voltar ao Paraná (sair de " + nome + ")" : "";
    }
  });

  function enquadrar(dados) {
    // Recalcula o tamanho antes de enquadrar: se a página carregou com o mapa oculto ou sem
    // tamanho, o fitBounds aproximava demais (zoom máximo num ponto qualquer).
    mapa.invalidateSize();
    var tamanho = mapa.getSize();
    if (!tamanho.x || !tamanho.y) return;
    if (dados.pontos.length && camadaPontos.getBounds().isValid()) {
      mapa.fitBounds(camadaPontos.getBounds(), { padding: [24, 24], maxZoom: 12 });
    }
  }

  function atualizar(enquadrarMapa) {
    var dados = lerDados();
    if (!dados || !mapa) return;
    desenharMunicipios(dados);
    desenharPontos(dados);
    legenda.atualizar(dados.legenda || []);
    voltar.atualizar(dados.municipio_ativo);
    if (enquadrarMapa) enquadrar(dados);
  }

  function modoApresentacao() {
    var botao = document.querySelector("[data-fiscal-apresentacao]");
    if (!botao) return;
    botao.hidden = false;
    botao.addEventListener("click", function () {
      var ativo = document.documentElement.classList.toggle("fiscal-apresentacao");
      botao.setAttribute("aria-pressed", String(ativo));
      var rotulo = botao.querySelector("[data-fiscal-apresentacao-rotulo]");
      if (rotulo) rotulo.textContent = ativo ? "Sair da apresentação" : "Modo apresentação";
      if (mapa) setTimeout(function () { mapa.invalidateSize(); }, 0);
    });
  }

  function iniciar() {
    modoApresentacao();
    var el = document.getElementById("mapa-obras");
    if (!el || mapa) return;
    mapa = L.map(el, { scrollWheelZoom: true, preferCanvas: true }).setView([-24.7, -51.5], 7);
    // Fundo do OpenStreetMap (gratuito, sem chave; uso leve, adequado ao protótipo).
    // referrerPolicy: o Django usa "same-origin" e não mandaria o Referer; sem ele o OSM recusa
    // as imagens ("403 Access blocked"). Assim vai só a origem, sem caminho nem filtros.
    // O tom neutro (cinza) vem do CSS (.fiscal-mapa .leaflet-tile-pane).
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, referrerPolicy: "strict-origin-when-cross-origin",
      attribution: '&copy; colaboradores do <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · Malha municipal: IBGE'
    }).addTo(mapa);
    legenda = new Legenda().addTo(mapa);
    voltar = new Voltar().addTo(mapa);
    fetch(el.dataset.malha).then(function (r) { return r.json(); }).then(function (g) {
      malha = g;
      desenharMunicipios(lerDados() || {});
    });
    atualizar(true);
    // Mapa que nasceu sem tamanho (aba ou painel oculto): enquadra quando ganhar tamanho.
    if (window.ResizeObserver) {
      var semTamanho = !el.clientWidth || !el.clientHeight;
      new ResizeObserver(function () {
        if (semTamanho && el.clientWidth && el.clientHeight) {
          semTamanho = false;
          var dados = lerDados();
          if (dados) enquadrar(dados);
        } else {
          mapa.invalidateSize();
        }
      }).observe(el);
    }
  }

  document.addEventListener("DOMContentLoaded", iniciar);
  document.addEventListener("htmx:afterSettle", function (e) {
    if (e.target && e.target.id === "mapa-resultados") atualizar(true);
  });
})();

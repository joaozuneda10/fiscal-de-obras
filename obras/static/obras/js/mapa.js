/* Mapa das obras. Só apresentação: os dados e as categorias vêm prontos do servidor
   (bloco JSON #obras-dados, trocado pelo HTMX a cada filtro). Sem JS, a lista e os
   indicadores continuam funcionando. */
(function () {
  "use strict";

  var mapa, camadaPontos, camadaMunicipios, malha;
  var ROTULOS = {
    parada: "Parada", atrasada: "Atrasada", sem_inicio: "Sem início", em_execucao: "Em execução no prazo",
    cadastrada: "Cadastrada no prazo", concluida: "Concluída", cancelada: "Cancelada", outra: "Outra situação"
  };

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

  function desenharPontos(dados) {
    if (camadaPontos) mapa.removeLayer(camadaPontos);
    // Agrupamento neutro: a cor do grupo não pode sugerir situação (o verde padrão parecia "tudo certo").
    camadaPontos = L.markerClusterGroup({
      showCoverageOnHover: false, maxClusterRadius: 40, chunkedLoading: true,
      iconCreateFunction: function (grupo) {
        var n = grupo.getChildCount();
        var tamanho = n < 10 ? 26 : n < 100 ? 32 : 38;
        // A borda mostra a situação mais grave dentro do grupo; o número continua sendo o total.
        var cats = grupo.getAllChildMarkers().map(function (m) { return m.options.categoria; });
        var pior = ["parada", "atrasada", "sem_inicio"].filter(function (c) { return cats.indexOf(c) >= 0; })[0] || "outra";
        return L.divIcon({ html: "<span>" + n + "</span>", className: "fiscal-grupo fiscal-grupo--" + pior, iconSize: L.point(tamanho, tamanho) });
      }
    });
    var cores = {};
    Object.keys(ROTULOS).forEach(function (c) { cores[c] = cor("--fiscal-cat-" + c); });
    var url = dados.url_detalhe;
    dados.pontos.forEach(function (p) {
      var m = L.circleMarker([p.lat, p.lon], {
        radius: 6, weight: 1.5, color: cor("--saep-color-surface"), fillColor: cores[p.c], fillOpacity: 0.95, categoria: p.c
      });
      m.bindPopup(
        '<div class="fiscal-popup"><strong>' + escapar(ROTULOS[p.c] || p.c) + "</strong><br>" + escapar(p.n) +
        (p.aprox ? "<br><small>Localização aproximada (centro do município)</small>" : "") +
        '<br><a href="' + url.replace("__ID__", encodeURIComponent(p.id)) + '">Ver detalhes da obra</a></div>'
      );
      camadaPontos.addLayer(m);
    });
    mapa.addLayer(camadaPontos);
  }

  function desenharMunicipios(dados) {
    if (!malha) return;
    var contagem = dados.por_municipio || {};
    var maximo = Math.max.apply(null, [1].concat(Object.keys(contagem).map(function (k) { return contagem[k]; })));
    var corProblema = cor("--saep-color-error");
    var corBorda = cor("--saep-color-text-secondary");
    if (camadaMunicipios) mapa.removeLayer(camadaMunicipios);
    camadaMunicipios = L.geoJSON(malha, {
      style: function (f) {
        var n = contagem[String(f.properties.cod_ibge)] || 0;
        return { color: corBorda, weight: 0.5, opacity: 0.5, fillColor: corProblema, fillOpacity: n ? 0.08 + 0.45 * Math.sqrt(n / maximo) : 0 };
      },
      onEachFeature: function (f, layer) {
        var n = contagem[String(f.properties.cod_ibge)] || 0;
        layer.bindTooltip(escapar(f.properties.nome) + ": " + n + (n === 1 ? " obra com problema" : " obras com problema"), { sticky: true });
        layer.on("click", function () { filtrarMunicipio(f.properties.cod_ibge); });
      }
    });
    camadaMunicipios.addTo(mapa);
    camadaMunicipios.bringToBack();
  }

  function filtrarMunicipio(codigo) {
    var form = document.querySelector("#filtros-obras-fields") && document.querySelector("#filtros-obras-fields").closest("form");
    var campo = form && form.querySelector("[name=municipio]");
    if (!campo) return;
    campo.value = String(codigo);
    form.requestSubmit();
  }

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
    if (enquadrarMapa) enquadrar(dados);
  }

  function iniciar() {
    var el = document.getElementById("mapa-obras");
    if (!el || mapa) return;
    mapa = L.map(el, { scrollWheelZoom: true, preferCanvas: true }).setView([-24.7, -51.5], 7);
    // Fundo claro e neutro (CARTO Positron, dados do OpenStreetMap), gratuito com atribuição.
    // referrerPolicy: o Django usa "same-origin" e não mandaria o Referer; sem ele os servidores
    // de mapa recusam as imagens (era o "403 Access blocked" do OpenStreetMap).
    L.tileLayer("https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png", {
      maxZoom: 19, subdomains: "abcd", referrerPolicy: "strict-origin-when-cross-origin",
      attribution: '&copy; colaboradores do <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attributions">CARTO</a> · Malha municipal: IBGE'
    }).addTo(mapa);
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

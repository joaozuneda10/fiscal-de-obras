/* Caixa de seleção do projeto, no visual do cotton-ui, no lugar da lista nativa do navegador.
   O <select> nativo continua no formulário e é a fonte do valor: sem JavaScript ele aparece
   e funciona sozinho. Com JavaScript, fica escondido e recebe o valor escolhido aqui, com um
   evento "change" que o HTMX usa para filtrar. Listas longas (municípios, órgãos) têm busca. */
document.addEventListener("alpine:init", function () {
  "use strict";

  function normalizar(texto) {
    return texto.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  }

  window.Alpine.data("fiscalSelect", function () {
    return {
      aberto: false,
      pronto: false,
      busca: "",
      destaque: 0,
      opcoes: [],
      valor: "",

      init: function () {
        var nativo = this.$refs.nativo;
        this.opcoes = Array.prototype.map.call(nativo.options, function (o) {
          return { valor: o.value, rotulo: o.textContent.trim(), chave: normalizar(o.textContent) };
        });
        this.valor = nativo.value;
        this.pronto = true;
        var self = this;
        // Valor trocado por fora (clique no município do mapa, "Voltar ao Paraná").
        nativo.addEventListener("change", function () { self.valor = nativo.value; });
        this.$watch("busca", function () { self.destaque = 0; });
      },

      get rotuloAtual() {
        var v = this.valor;
        var o = this.opcoes.find(function (x) { return x.valor === v; });
        return o ? o.rotulo : "";
      },

      get comBusca() {
        return this.opcoes.length > 12;
      },

      get filtradas() {
        if (!this.busca) return this.opcoes;
        var termo = normalizar(this.busca);
        return this.opcoes.filter(function (o) { return o.chave.indexOf(termo) >= 0; });
      },

      abrir: function () {
        var v = this.valor;
        this.busca = "";
        this.aberto = true;
        this.destaque = Math.max(0, this.opcoes.findIndex(function (o) { return o.valor === v; }));
        var self = this;
        var focar = function () { (self.comBusca ? self.$refs.busca : self.$refs.lista).focus(); };
        // A lista aparece com transição: foca já e de novo no quadro seguinte, quando ela está visível.
        this.$nextTick(function () { focar(); self.rolar(); requestAnimationFrame(focar); });
      },

      // Letras digitadas antes de o foco chegar à busca (ou com o foco no botão) vão para a busca.
      repassarTecla: function (e) {
        if (!this.comBusca || e.ctrlKey || e.metaKey || e.altKey || e.key.length !== 1) return;
        if (document.activeElement === this.$refs.busca || (e.key === " " && !this.busca)) return;
        e.preventDefault();
        if (!this.aberto) this.abrir();
        this.busca += e.key;
        this.$refs.busca.focus();
      },

      fechar: function (devolverFoco) {
        if (!this.aberto) return;
        this.aberto = false;
        if (devolverFoco) this.$refs.botao.focus();
      },

      alternar: function () {
        if (this.aberto) this.fechar(true); else this.abrir();
      },

      mover: function (passo) {
        var n = this.filtradas.length;
        if (!n) return;
        this.destaque = (this.destaque + passo + n) % n;
        this.rolar();
      },

      rolar: function () {
        var lista = this.$refs.lista;
        this.$nextTick(function () {
          var el = lista.querySelector('[data-destaque="true"]');
          if (el) el.scrollIntoView({ block: "nearest" });
        });
      },

      escolherDestacada: function () {
        var o = this.filtradas[this.destaque];
        if (o) this.escolher(o);
      },

      escolher: function (o) {
        this.fechar(true);
        if (o.valor === this.valor) return;
        this.valor = o.valor;
        var nativo = this.$refs.nativo;
        nativo.value = o.valor;
        nativo.dispatchEvent(new Event("change", { bubbles: true }));
      },

      idOpcao: function (i) {
        return this.$id("opcao") + "-" + i;
      }
    };
  });
});

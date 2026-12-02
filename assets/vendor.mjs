// Copia os JS de terceiros e os ícones usados para dentro do projeto (npm run vendor).
// Tudo o que sai daqui fica commitado: o site roda sem Node e sem CDN.
import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";

const VENDOR = "obras/static/obras/vendor";
const ICONES = "obras/templates/icones";

const arquivos = {
  "node_modules/alpinejs/dist/cdn.min.js": "alpine/alpine-3.17.5.min.js",
  "node_modules/@alpinejs/collapse/dist/cdn.min.js": "alpine/collapse-3.17.5.min.js",
  "node_modules/@alpinejs/focus/dist/cdn.min.js": "alpine/focus-3.17.5.min.js",
  "node_modules/htmx.org/dist/htmx.min.js": "htmx/htmx-2.0.11.min.js",
  // MapLibre 6 é só ESM: o mapa.js importa o .mjs e ele acha o worker na mesma pasta.
  "node_modules/maplibre-gl/dist/maplibre-gl.mjs": "maplibre/maplibre-gl.mjs",
  "node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs": "maplibre/maplibre-gl-worker.mjs",
  "node_modules/maplibre-gl/dist/maplibre-gl.css": "maplibre/maplibre-gl.css",
  "node_modules/maplibre-gl/LICENSE.txt": "maplibre/LICENSE.txt",
};
for (const [origem, destino] of Object.entries(arquivos)) {
  mkdirSync(`${VENDOR}/${destino.split("/")[0]}`, { recursive: true });
  copyFileSync(origem, `${VENDOR}/${destino}`);
}

// Ícones Lucide (ISC). O tamanho vem da classe CSS de quem usa (size-4, size-5...).
const icones = [
  "map-pin", "file-text", "info", "menu", "x", "refresh-cw", "circle-x", "clock", "circle-alert",
  "wrench", "circle-check", "ban", "triangle-alert", "history", "arrow-right", "chevron-left",
  "chevron-right", "chevron-up", "chevron-down", "chevrons-up-down", "sliders-horizontal",
  "presentation", "search", "landmark", "scale", "list", "external-link",
];
mkdirSync(ICONES, { recursive: true });
for (const nome of icones) {
  const svg = readFileSync(`node_modules/lucide-static/icons/${nome}.svg`, "utf8")
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/\s(width|height)="24"/g, "")
    .replace(/\sclass="[^"]*"/, ' class="{{ class|default:\'size-4\' }} shrink-0" aria-hidden="true" focusable="false"')
    .trim();
  writeFileSync(`${ICONES}/${nome}.svg`, svg + "\n");
}
console.log(`${Object.keys(arquivos).length} JS e ${icones.length} ícones copiados.`);

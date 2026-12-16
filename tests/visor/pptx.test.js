// C1 — Visor de PowerPoint: PPTXjs (vendor/pptxjs/, con el parche de
// PATCHES.md) dibuja un .pptx con varios a:arcTo, y renderPptx() muestra el
// mensaje de error (en vez de quedar en "Loading... (1%)") cuando PPTXjs falla.
//
// La página de prueba usa el código real del portal: LIB, loadScript,
// useJSZip, renderPptx, vigilarPptx y renderErrorHTML se extraen de index.html.
// jQuery y JSZipUtils se sirven desde node_modules (en el portal vienen de
// cdnjs), así la prueba no depende de la red.
//
//   cd tests/visor && npm install && npm test
//
// Necesita Playwright con Chromium (ya instalado en la CI o en local).
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readFileSync, existsSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { join, extname } from 'node:path';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const aqui = fileURLToPath(new URL('./', import.meta.url));
const raiz = fileURLToPath(new URL('../../', import.meta.url));
const portal = readFileSync(join(raiz, 'index.html'), 'utf8');

// El bloque `a:arcTo` de PPTXjs v1.21.1 antes del parche (ver PATCHES.md): se
// sirve una copia sin parche para comprobar que el visor avisa del error.
const ARCTO_ORIGINAL = 'void 0 !== Vn && (Fn = (y = Vn.attrs).order, Wn = y.hR, Zn = y.wR, $n = y.stAng, Jn = y.swAng, void (y = Nn = 0) !== (Vn = ul(Vn, ["a:pt", "attrs"])) && (Nn = Vn.x, y = Vn.y), (Vn = { type: "arcTo" }).order = Fn, Vn.hR = Wn, Vn.wR = Zn, Vn.stAng = $n, Vn.swAng = Jn, Vn.shftX = Nn, Vn.shftY = y, Yn.push(Vn))';
const ARCTO_PARCHE = 'void 0 !== Vn && (Array.isArray(Vn) || (Vn = [Vn]), Vn.forEach(function (v) { var at = v.attrs || {}, sx = 0, sy = 0, pt = ul(v, ["a:pt", "attrs"]); void 0 !== pt && (sx = pt.x, sy = pt.y); Yn.push({ type: "arcTo", order: at.order, hR: at.hR, wR: at.wR, stAng: at.stAng, swAng: at.swAng, shftX: sx, shftY: sy }) }))';

// Código de una declaración de index.html (`function f(`, `async function f(`,
// `const X =`), con las llaves balanceadas.
function extraer(nombre) {
  const re = new RegExp(`\\n((?:async )?function ${nombre}\\(|const ${nombre} = |let ${nombre} = )`);
  const m = re.exec(portal);
  assert.ok(m, `no se encontró ${nombre} en index.html`);
  const desde = m.index + 1;
  const llave = portal.indexOf('{', desde);
  const linea = portal.indexOf('\n', desde);
  if (llave < 0 || llave > linea && !portal.slice(desde, linea).trim().endsWith('{')) {
    return portal.slice(desde, linea);                       // declaración de una línea
  }
  let n = 0;
  for (let i = llave; i < portal.length; i++) {
    if (portal[i] === '{') n++;
    else if (portal[i] === '}' && --n === 0) {
      const fin = portal[i + 1] === ';' ? i + 2 : i + 1;
      return portal.slice(desde, fin);
    }
  }
  throw new Error('llaves sin cerrar en ' + nombre);
}

function paginaDePrueba() {
  const piezas = ['esc', 'LIB', '_loadedLibs', 'loadScript', 'loadCss', 'useJSZip',
    'PPTX_TIMEOUT_MS', '_pptxWatch', 'detenerVigilanciaPptx', 'vigilarPptx', 'renderPptx',
    'renderErrorHTML'].map(extraer).join('\n');
  return `<!doctype html><html><head><meta charset="utf-8"></head><body>
<div id="viewer-content"></div>
<script>
${piezas}
LIB.jquery = '/node_modules/jquery/dist/jquery.min.js';
LIB.jsziputils = '/node_modules/jszip-utils/dist/jszip-utils.min.js';
if (location.search.includes('sinparche')) LIB.pptxjs = '/sin-parche/pptxjs.min.js';
window.__fallos = [];
// Lo mismo que hace openViewer: si PPTXjs falla, el contenido pasa a ser el mensaje.
window.abrir = async (url) => {
  const content = document.getElementById('viewer-content');
  await renderPptx(url, content, (err) => {
    window.__fallos.push(String(err && err.cause && err.cause.message || err));
    content.innerHTML = renderErrorHTML(err, { noDownload: window.__noDownload === true });
  });
};
</script></body></html>`;
}

const TIPOS = { '.js': 'text/javascript', '.css': 'text/css', '.pptx': 'application/octet-stream', '.html': 'text/html' };
let server, base, browser;

before(async () => {
  for (const dep of ['jquery/dist/jquery.min.js', 'jszip-utils/dist/jszip-utils.min.js']) {
    assert.ok(existsSync(join(aqui, 'node_modules', dep)), `Falta ${dep}: corré npm install en tests/visor`);
  }
  const pagina = paginaDePrueba();
  server = createServer((req, res) => {
    const ruta = decodeURIComponent(new URL(req.url, 'http://x').pathname);
    let cuerpo = null;
    if (ruta === '/') cuerpo = pagina;
    else if (ruta === '/sin-parche/pptxjs.min.js') {
      const js = readFileSync(join(raiz, 'vendor/pptxjs/pptxjs.min.js'), 'utf8');
      assert.equal(js.split(ARCTO_PARCHE).length, 2, 'el parche de a:arcTo no está en pptxjs.min.js');
      cuerpo = js.replace(ARCTO_PARCHE, ARCTO_ORIGINAL);
    } else {
      const archivo = ruta.startsWith('/node_modules/') ? join(aqui, ruta)
        : ruta.startsWith('/fixtures/') ? join(aqui, ruta)
        : ruta.startsWith('/vendor/') ? join(raiz, ruta) : null;
      if (archivo && existsSync(archivo)) cuerpo = readFileSync(archivo);
    }
    if (cuerpo === null) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'Content-Type': TIPOS[extname(ruta)] || 'text/html' });
    res.end(cuerpo);
  });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  base = `http://127.0.0.1:${server.address().port}`;
  browser = await chromium.launch();
});

after(async () => {
  if (browser) await browser.close();
  if (server) server.close();
});

async function abrir(pptx, { sinParche = false, noDownload = false } = {}) {
  const page = await browser.newPage();
  const errores = [];
  page.on('pageerror', e => errores.push(e.message));
  await page.goto(base + '/' + (sinParche ? '?sinparche' : ''));
  if (noDownload) await page.evaluate(() => { window.__noDownload = true; });
  const t0 = Date.now();
  await page.evaluate(u => window.abrir(u), base + '/fixtures/' + pptx);
  return { page, errores, t0 };
}

test('un .pptx con una forma de 2 a:arcTo se dibuja completo, sin errores', async () => {
  const { page, errores } = await abrir('arcos.pptx');
  await page.waitForFunction(() => document.querySelectorAll('#pptx-result .slide').length === 2, null, { timeout: 15000 });
  await page.waitForTimeout(500);
  const texto = (await page.locator('#pptx-result').innerText()).replace(/\s+/g, ' ');   // PPTXjs usa &nbsp;
  assert.match(texto, /Tarjeta con esquinas redondeadas/);
  assert.match(texto, /Segunda diapositiva/);
  // La tarjeta se dibuja como un trazo SVG: PPTXjs dibuja cada arco como un
  // subtrazo propio (M + segmentos), así que hay 1 + 2 «M».
  const trazo = await page.locator('#pptx-result .slide').first().locator('svg path').first().getAttribute('d');
  assert.ok(trazo && (trazo.match(/M/g) || []).length >= 3, 'el trazo no tiene los dos arcos: ' + String(trazo).slice(0, 200));
  assert.deepEqual(errores, []);
  assert.deepEqual(await page.evaluate(() => window.__fallos), []);
  await page.close();
});

test('sin el parche, PPTXjs falla y el visor muestra el mensaje en menos de 2 s (no queda en "Loading...")', async () => {
  const { page, t0 } = await abrir('arcos.pptx', { sinParche: true });
  await page.waitForSelector('text=No se pudo mostrar la presentación en el visor', { timeout: 5000 });
  assert.ok(Date.now() - t0 < 2000 + 1500, `tardó ${Date.now() - t0} ms`);   // margen por la carga de librerías
  const fallos = await page.evaluate(() => window.__fallos);
  assert.equal(fallos.length, 1);
  assert.match(fallos[0], /order/);
  assert.equal(await page.locator('#viewer-dl-btn').count(), 1, 'con la descarga permitida ofrece "Descargar"');
  await page.close();
});

test('con la descarga bloqueada, el mensaje no ofrece "Descargar"', async () => {
  const { page } = await abrir('arcos.pptx', { sinParche: true, noDownload: true });
  await page.waitForSelector('text=No se pudo mostrar la presentación en el visor', { timeout: 5000 });
  assert.equal(await page.locator('#viewer-dl-btn').count(), 0);
  assert.match(await page.locator('#viewer-content').innerText(), /PDF/);
  await page.close();
});

test('un .pptx corrupto muestra el mensaje de error', async () => {
  const { page } = await abrir('corrupto.pptx');
  await page.waitForSelector('text=No se pudo mostrar la presentación en el visor', { timeout: 5000 });
  assert.equal(await page.evaluate(() => window.__fallos.length), 1);
  await page.close();
});

test('al cerrar el visor no quedan oyentes: un error posterior no muestra el mensaje', async () => {
  const { page } = await abrir('arcos.pptx');
  await page.waitForFunction(() => document.querySelectorAll('#pptx-result .slide').length === 2, null, { timeout: 15000 });
  await page.evaluate(() => {
    detenerVigilanciaPptx();   // lo que hace closeViewer()
    window.dispatchEvent(new ErrorEvent('error', { filename: location.origin + '/vendor/pptxjs/pptxjs.min.js', message: 'x', error: new Error('x') }));
  });
  await page.waitForTimeout(300);
  assert.deepEqual(await page.evaluate(() => window.__fallos), []);
  assert.equal(await page.locator('#pptx-result .slide').count(), 2);
  await page.close();
});

test('closeViewer() saca la vigilancia del visor de PowerPoint', () => {
  assert.match(extraer('closeViewer'), /detenerVigilanciaPptx\(\)/);
});

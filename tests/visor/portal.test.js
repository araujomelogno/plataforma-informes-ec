// D2 y D11 de «Enlaces de descarga sin token»: comprobaciones sobre el código
// del portal (index.html), sin navegador.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const portal = readFileSync(fileURLToPath(new URL('../../index.html', import.meta.url)), 'utf8');

test('el portal no usa la URL de descarga con token de Firebase', () => {
  assert.ok(!portal.includes('getDownloadURL'), 'index.html todavía menciona getDownloadURL');
});

test('ninguna URL firmada pasa por freshUrl (un ?v= extra rompe la firma)', () => {
  assert.ok(!/freshUrl\(/.test(portal), 'index.html todavía llama a freshUrl()');
});

test('los enlaces públicos se abren por la función y no guardan una URL', () => {
  assert.match(portal, /abrirArchivo\(\{ token \}\)/);
  const genera = portal.slice(portal.indexOf('async function generatePublicLink('), portal.indexOf('async function revokePublicLink('));
  assert.ok(!/\burl\b\s*[,:]/.test(genera.slice(genera.indexOf(".set({"), genera.indexOf('createdAt'))),
    'generatePublicLink guarda una url en publicLinks');
});

test('el navegador ya no suma el contador del enlace público', () => {
  assert.ok(!/publicLinks'\)\.doc\(token\)\.update\(/.test(portal));
});

test('las asignaciones nuevas arrancan con la descarga habilitada (D11)', () => {
  const m = portal.match(/const DEFAULT_OPTS = (\{[^}]*\});/);
  assert.ok(m, 'no se encontró DEFAULT_OPTS');
  assert.match(m[1], /noDownload:\s*false/);
  assert.match(m[1], /watermark:\s*true/);
});

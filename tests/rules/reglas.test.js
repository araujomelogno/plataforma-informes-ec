// Tests de las reglas de Firestore y Storage (cierre de acceso a informes y
// permisos por carpeta).
// Se corren con `npm test` en esta carpeta: levanta los emuladores de Firestore
// y Storage (firebase emulators:exec, con el firebase.json de la raíz) y corre
// este archivo con node --test.
import { test, before, after } from 'node:test';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { initializeTestEnvironment, assertFails, assertSucceeds } from '@firebase/rules-unit-testing';

const raiz = fileURLToPath(new URL('../../', import.meta.url));
const PROJECT = 'demo-portal-informes';
let env;

// admin: rol admin. cli: su acceso efectivo (accesoEfectivo, lo escribe la
// Cloud Function) tiene X, Z (archivo viejo sin etiqueta) y F (le llega por una
// carpeta, no está en userAccess). Q está solo en userAccess (asignación recién
// hecha, el recálculo no terminó). nada: usuario sin userAccess ni accesoEfectivo.
const BYTES = new TextEncoder().encode('<h1>informe</h1>');

before(async () => {
  env = await initializeTestEnvironment({
    projectId: PROJECT,
    firestore: { rules: readFileSync(raiz + 'firestore.rules', 'utf8'), host: '127.0.0.1', port: 8080 },
    storage: { rules: readFileSync(raiz + 'storage.rules', 'utf8'), host: '127.0.0.1', port: 9199 },
  });
  await env.clearFirestore();
  await env.clearStorage();
  await env.withSecurityRulesDisabled(async (ctx) => {
    const db = ctx.firestore();
    await db.doc('users/admin').set({ email: 'admin@x.uy', role: 'admin' });
    await db.doc('users/cli').set({ email: 'cli@x.uy', role: 'user' });
    await db.doc('users/nada').set({ email: 'nada@x.uy', role: 'user' });
    await db.doc('users/otro').set({ email: 'otro@x.uy', role: 'user' });
    await db.doc('userAccess/cli').set({ reportIds: ['X', 'Z', 'Q'], folderIds: ['fA'] });
    await db.doc('accesoEfectivo/cli').set({ reportIds: ['F', 'X', 'Z'], via: { F: 'fA', X: null, Z: null } });
    await db.doc('accesoEfectivo/otro').set({ reportIds: ['Y'] });
    await db.doc('folders/fA').set({ name: 'Cliente A', parentId: null });
    for (const id of ['X', 'Y', 'Z', 'F', 'Q']) {
      await db.doc(`reports/${id}`).set({ name: `${id}.html`, storagePath: `reports/${id}.html` });
    }
    await db.doc('publicLinks/tok1').set({ reportId: 'X', name: 'X.html', enabled: true, hitCount: 0 });
    const st = ctx.storage();
    await st.ref('reports/X.html').put(BYTES, { contentType: 'text/html', customMetadata: { reportId: 'X' } });
    await st.ref('reports/Y.html').put(BYTES, { contentType: 'text/html', customMetadata: { reportId: 'Y' } });
    await st.ref('reports/Z.html').put(BYTES, { contentType: 'text/html' });   // sin etiqueta
    await st.ref('reports/F.html').put(BYTES, { contentType: 'text/html', customMetadata: { reportId: 'F' } });
    await st.ref('reports/Q.html').put(BYTES, { contentType: 'text/html', customMetadata: { reportId: 'Q' } });
  });
});

after(async () => { if (env) await env.cleanup(); });

const como = (uid) => uid ? env.authenticatedContext(uid) : env.unauthenticatedContext();

// ── Storage (D5 de «Enlaces de descarga sin token») ──
// Los clientes ya no leen Storage: abren por URLs firmadas de la Cloud Function
// urlTemporal. Así no pueden fabricarse un token permanente con getDownloadURL().
test('Storage: el cliente NO lee directamente ni su informe asignado (getDownloadURL, getMetadata)', async () => {
  const st = como('cli').storage();
  for (const p of ['X', 'F', 'Q', 'Z']) {
    await assertFails(st.ref(`reports/${p}.html`).getDownloadURL());
    await assertFails(st.ref(`reports/${p}.html`).getMetadata());
  }
});

test('Storage: un usuario sin acceso y un visitante sin login no leen nada', async () => {
  await assertFails(como('nada').storage().ref('reports/Y.html').getDownloadURL());
  await assertFails(como(null).storage().ref('reports/X.html').getDownloadURL());
});

test('Storage: el admin lee todo, también lo que no tiene etiqueta', async () => {
  const st = como('admin').storage();
  for (const p of ['X', 'Y', 'Z']) await assertSucceeds(st.ref(`reports/${p}.html`).getMetadata());
});

test('Storage: el admin sube, reescribe y borra; el cliente no escribe', async () => {
  const st = como('admin').storage();
  await assertSucceeds(st.ref('reports/N.html').put(BYTES, { customMetadata: { reportId: 'N' } }));
  await assertSucceeds(st.ref('reports/N.html').put(BYTES, { customMetadata: { reportId: 'N' } }));
  await assertSucceeds(st.ref('reports/N.html').delete());
  await assertFails(como('cli').storage().ref('reports/X.html').put(BYTES, { customMetadata: { reportId: 'X' } }));
  await assertFails(como('cli').storage().ref('reports/X.html').delete());
});

test('Storage: el cliente sube y borra sus documentos (clientDocs) pero no los lee directo; el admin sí', async () => {
  const st = como('cli').storage();
  await assertSucceeds(st.ref('clientDocs/cli/1_doc.pdf').put(BYTES, { contentType: 'application/pdf' }));
  await assertFails(st.ref('clientDocs/cli/1_doc.pdf').getDownloadURL());
  await assertSucceeds(como('admin').storage().ref('clientDocs/cli/1_doc.pdf').getMetadata());
  await assertFails(st.ref('clientDocs/otro/1_doc.pdf').put(BYTES, { contentType: 'application/pdf' }));
  await assertFails(como('otro').storage().ref('clientDocs/cli/1_doc.pdf').delete());
  await assertSucceeds(st.ref('clientDocs/cli/1_doc.pdf').delete());
});

// ── Firestore: reports (A5) ──
test('Firestore: el cliente obtiene (get) su informe asignado', async () => {
  await assertSucceeds(como('cli').firestore().doc('reports/X').get());
});

test('Firestore: el cliente obtiene un informe por carpeta (accesoEfectivo) y uno recién asignado (userAccess)', async () => {
  await assertSucceeds(como('cli').firestore().doc('reports/F').get());
  await assertSucceeds(como('cli').firestore().doc('reports/Q').get());
});

test('Firestore: el cliente NO obtiene un informe no asignado', async () => {
  await assertFails(como('cli').firestore().doc('reports/Y').get());
});

test('Firestore: el cliente NO puede listar reports', async () => {
  await assertFails(como('cli').firestore().collection('reports').get());
});

test('Firestore: un usuario sin userAccess ni accesoEfectivo no obtiene ningún informe', async () => {
  await assertFails(como('nada').firestore().doc('reports/X').get());
});

test('Firestore: el admin lista y escribe reports', async () => {
  const db = como('admin').firestore();
  await assertSucceeds(db.collection('reports').get());
  await assertSucceeds(db.doc('reports/Y').get());
  await assertSucceeds(db.doc('reports/Y').update({ size: 1 }));
  await assertFails(como('cli').firestore().doc('reports/X').update({ size: 1 }));
});

// ── Firestore: accesoEfectivo y folders (permisos por carpeta) ──
test('Firestore: cada usuario lee su accesoEfectivo; el admin, todos', async () => {
  await assertSucceeds(como('cli').firestore().doc('accesoEfectivo/cli').get());
  await assertFails(como('cli').firestore().doc('accesoEfectivo/otro').get());
  await assertFails(como('cli').firestore().collection('accesoEfectivo').get());
  await assertFails(como(null).firestore().doc('accesoEfectivo/cli').get());
  await assertSucceeds(como('admin').firestore().collection('accesoEfectivo').get());
});

test('Firestore: nadie escribe accesoEfectivo desde el navegador (ni el propio ni el admin)', async () => {
  await assertFails(como('cli').firestore().doc('accesoEfectivo/cli').set({ reportIds: ['Y'] }));
  await assertFails(como('cli').firestore().doc('accesoEfectivo/cli').update({ reportIds: ['Y'] }));
  await assertFails(como('nada').firestore().doc('accesoEfectivo/nada').set({ reportIds: ['Y'] }));
  await assertFails(como('admin').firestore().doc('accesoEfectivo/cli').update({ reportIds: ['Y'] }));
});

test('Firestore: un cliente no lee ni lista folders; el admin sí', async () => {
  await assertFails(como('cli').firestore().collection('folders').get());
  await assertFails(como('cli').firestore().doc('folders/fA').get());
  await assertFails(como(null).firestore().doc('folders/fA').get());
  await assertSucceeds(como('admin').firestore().collection('folders').get());
  await assertFails(como('cli').firestore().doc('folders/fA').set({ name: 'x' }));
});

// ── Firestore: publicLinks (D3) ──
// El visitante pasa por la Cloud Function abrirEnlacePublico: nadie salvo el
// admin lee ni escribe la colección.
test('Firestore: sin login (ni un cliente) se puede obtener un enlace público por su token', async () => {
  await assertFails(como(null).firestore().doc('publicLinks/tok1').get());
  await assertFails(como('cli').firestore().doc('publicLinks/tok1').get());
});

test('Firestore: nadie salvo el admin lista publicLinks', async () => {
  await assertFails(como(null).firestore().collection('publicLinks').get());
  await assertFails(como('cli').firestore().collection('publicLinks').get());
  await assertSucceeds(como('admin').firestore().collection('publicLinks').get());
});

test('Firestore: el visitante ya no suma el contador; el admin crea, edita y borra enlaces', async () => {
  const FieldValue = (await import('firebase/compat/app')).default.firestore.FieldValue;
  await assertFails(como(null).firestore().doc('publicLinks/tok1').update({ hitCount: FieldValue.increment(1) }));
  const db = como('admin').firestore();
  await assertSucceeds(db.doc('publicLinks/tok2').set({ reportId: 'Y', name: 'Y.html', enabled: true, hitCount: 0 }));
  await assertSucceeds(db.doc('publicLinks/tok2').update({ enabled: false }));
  await assertSucceeds(db.doc('publicLinks/tok2').delete());
});

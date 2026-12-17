# Despliegue — Enlaces de descarga sin token (y visor de PowerPoint)

**Proyecto Firebase:** `portal-informes-ec` · **Specs:** «SPEC — Enlaces de descarga sin token» y «SPEC — Visor de PowerPoint trabado en 1%» (16 dic 2026)

Dos cambios en un mismo PR:

- **Enlaces sin token.** El portal deja de usar la URL de descarga de Firebase (`…?alt=media&token=…`), que sirve para cualquiera y no vence nunca. Cada apertura pide a la Cloud Function `urlTemporal` (o `abrirEnlacePublico`, en un enlace público) una **URL firmada de 5 minutos** (60 para video), que se emite después de verificar el acceso en el servidor. Se borran los tokens de todos los archivos, los clientes dejan de leer Storage directamente, y las asignaciones nuevas arrancan con la **descarga habilitada**.
- **Visor de PowerPoint.** PPTXjs ya no se traba con formas de varios arcos (`vendor/pptxjs/PATCHES.md`), y si falla por otro motivo el visor muestra un mensaje con la descarga en vez de quedar en "Loading… (1%)". Este cambio es **solo hosting**: sale en el paso 3.

> ⚠️ **El orden importa.** Si los triggers que borran tokens (paso 5) se despliegan **antes** que el portal nuevo (paso 3), el portal viejo deja de mostrar informes. Si las reglas (paso 6) se despliegan antes del portal nuevo, también.
>
> ⚠️ Hasta terminar el paso 6, **no corras `firebase deploy` sin `--only`**.

## Qué cambia

| Req. | Dónde | Qué hace |
| --- | --- | --- |
| D1 | `functions/portal/archivos.py`, `functions/main.py` | Callable `urlTemporal({reportId \| clientDocId, descarga?})` → `{url, expiraEn, name, contentType, encrypted, opciones}`. Exige login. Para un cliente: el informe tiene que estar en `accesoEfectivo/{uid}.reportIds`; si está en `userAccess` pero todavía no en `accesoEfectivo`, recalcula a ese usuario en el momento. Aplica la caducidad (`expiresAt`, fin del día en hora de Montevideo) → `permission-denied` con `details.reason: 'vencido'`. Un documento de cliente: solo su dueño (o un admin), y solo si su `storagePath` está dentro de `clientDocs/{dueño}/`. Firma una URL V4 de GET con `signBlob` de IAM (sin claves en el código). |
| D2 | `index.html` | `abrirArchivo()` reemplaza a la URL con token en `openUserReport`, `previewReport`, `downloadReport`, `reportBytes`, los documentos de clientes y el visor. La fachada de Storage ya no tiene esa función. El visor usa un botón «⬇ Descargar» que pide una URL nueva con `descarga: true`. El video renueva su URL al vencer y sigue desde el mismo segundo. `freshUrl()` se sacó: un `?v=` extra cambia la firma y Storage respondería 403. Los reintentos de C6 ya no hacen falta (la función recalcula). |
| D3 | `abrirEnlacePublico`, modo `?p=`, `generatePublicLink()`, `overwriteReport()`, `update_report.py` | El visitante abre el enlace por la función, que verifica que siga activo, firma la URL y suma el contador (no cuenta las descargas ni las renovaciones de video). `publicLinks` deja de guardar `url`. Reescribir un informe ya no toca el enlace. |
| D4 | Triggers `quitarTokenAlSubir` / `quitarTokenAlCambiar`, callable `revocarTokens`, `scripts/revocar_tokens.py`, `scripts/diagnostico_storage.py` | Los triggers borran `firebaseStorageDownloadTokens` de todo objeto nuevo o modificado en `reports/` y `clientDocs/` (sin token no escriben nada: no hay bucle). La migración borra los tokens existentes y el `url` de los enlaces; `--dry-run`, idempotente. El diagnóstico suma «Tiene token: N de M», que tiene que dar 0. |
| D5 | `storage.rules`, `firestore.rules` | Storage: `reports/` lo lee solo el admin; `clientDocs/` lo lee solo el admin y lo escribe el dueño o el admin. Firestore: `publicLinks` solo admin. La etiqueta `metadata.reportId` se sigue poniendo pero ya no decide el acceso. |
| D6 | `functions/tests/test_archivos.py`, `tests/rules/reglas.test.js`, `tests/visor/portal.test.js` | Ver «Pruebas». |
| D11 | `DEFAULT_OPTS`, `scripts/fijar_opciones_descarga.py` | Asignaciones nuevas con la descarga habilitada. El script escribe `noDownload: true` explícito donde falta la clave, para que nada pase de «bloqueada» a «habilitada» sin que nadie lo toque. |
| D8–D10 (P1) | — | **No incluidos:** sin URL visible para PDF/Word/PowerPoint, registro de aperturas en el servidor y `min_instances=1`. |
| A1 | `vendor/pptxjs/pptxjs.min.js`, `vendor/pptxjs/PATCHES.md` | Varios `a:arcTo` en un trazo; además, con varios `a:path` en una forma se dibuja el primero (antes lanzaba la misma excepción). |
| B1 | `renderPptx()`, `vigilarPptx()`, `closeViewer()`, `renderErrorHTML()` | Mientras el visor de PowerPoint está abierto se escuchan `error` y `unhandledrejection`; si vienen de `pptxjs`/`divs2slides`, o si a los 45 s no hay ninguna diapositiva, el contenido pasa a ser el mensaje (con «Descargar» si está permitido y la sugerencia de pedir el PDF) y queda un `console.error('[visor pptx]', …)`. `closeViewer()` saca los oyentes. |
| C1 | `tests/visor/pptx.test.js`, `tests/visor/fixtures/`, `tests/visor/generar_fixtures.py` | `.pptx` sintético con una forma de 2 `a:arcTo`. |
| D1, D2 (P1 PowerPoint) | `uploadFiles()`, `mostrarErrorVisor()`, Métricas → Analítica | Al subir un `.pptx` el admin ve el aviso de fidelidad (con «no volver a mostrar» en ese navegador). Cada error del visor de PowerPoint queda en `dashboardEvents` (`event: 'pptx-error'`) y la analítica lo muestra en el informe: «conviene subirla en PDF». |

### Respuestas que asume la implementación (preguntas abiertas)

1. **Chatbot de n8n:** el HTML pasa a servirse desde `storage.googleapis.com`. **Bloqueante antes del paso 3:** si el webhook de n8n filtra orígenes por CORS, hay que agregar el nuevo. Con `sandbox` + `allow-same-origin` el origen del iframe es `https://storage.googleapis.com`.
2. **Duración:** 5 minutos (`MINUTOS` en `archivos.py`).
3. **Video:** 60 minutos (`MINUTOS_VIDEO`).
4. **D8:** queda como P1 (no incluido).

## Pasos

Desde la raíz del repo, con `main` actualizado (PR mergeado) y `firebase use portal-informes-ec`.

### 1. Permiso de firma

La función firma con la cuenta de servicio con la que corre (la cuenta de cómputo por defecto, en las funciones de 2ª gen) mediante `signBlob`. Necesita la API de IAM Credentials y el rol **Service Account Token Creator** de la cuenta sobre sí misma:

```bash
gcloud services enable iamcredentials.googleapis.com --project portal-informes-ec
NUM=$(gcloud projects describe portal-informes-ec --format='value(projectNumber)')
SA="${NUM}-compute@developer.gserviceaccount.com"
gcloud iam service-accounts add-iam-policy-binding "$SA" \
  --member="serviceAccount:$SA" --role=roles/iam.serviceAccountTokenCreator \
  --project portal-informes-ec
```

Si las funciones corren con otra cuenta (Cloud Run → servicio `urltemporal` → Seguridad), usá esa en `SA`.

**CORS del bucket.** PDF, Word, PowerPoint y los encriptados se leen con `fetch` desde `storage.googleapis.com`. El CORS del bucket es el mismo para las dos URLs; verificá que esté el de `cors.json`:

```bash
gsutil cors get gs://portal-informes-ec.firebasestorage.app
```

### 2. Funciones de apertura (todavía sin los triggers de tokens)

```bash
firebase deploy --only functions:urlTemporal,functions:abrirEnlacePublico --project portal-informes-ec
```

El portal viejo sigue funcionando: todavía no llama a estas funciones.

### 3. Portal nuevo

Antes, fijá `noDownload: true` donde falta la clave (D11):

```bash
export PORTAL_EMAIL='admin@equipos.com.uy'
export PORTAL_PASSWORD='…'
python3 scripts/fijar_opciones_descarga.py --dry-run
python3 scripts/fijar_opciones_descarga.py
python3 scripts/fijar_opciones_descarga.py --dry-run   # tiene que dar 0
```

Si ya se corrió `scripts/bloquear_descargas.py`, lo normal es que dé 0 desde la primera vez.

Después:

```bash
firebase deploy --only hosting --project portal-informes-ec
```

Verificá con un cliente real (D2) y un enlace público (D3): HTML con parámetros y analítica, PDF, Word, PowerPoint, video, un archivo sin visor (descarga), un encriptado y un documento de cliente. Con F12 → Red, las aperturas tienen que ir a `storage.googleapis.com/…?X-Goog-Algorithm=…&X-Goog-Expires=300`. Pedí a los admins una recarga forzada (Cmd+Shift+R): el hosting ya manda `Cache-Control: no-cache`, pero un navegador puede tener guardado el `index.html` anterior.

### 4. Pipelines

Actualizá `scripts/update_report.py` en los pipelines (CATI, MSP y cualquier otro) con la versión del repo: ya no refresca `publicLinks.url`.

### 5. Triggers de tokens y migración

```bash
firebase deploy --only functions:quitarTokenAlSubir,functions:quitarTokenAlCambiar,functions:revocarTokens --project portal-informes-ec
```

La primera vez, Firebase habilita Eventarc y le da permisos al agente de Storage; si el deploy falla por permisos recién otorgados, esperá unos minutos y repetilo.

```bash
python3 scripts/revocar_tokens.py --dry-run
python3 scripts/revocar_tokens.py
python3 scripts/revocar_tokens.py --dry-run   # tiene que dar 0 cambios
```

### 6. Reglas

```bash
firebase deploy --only firestore:rules,storage --project portal-informes-ec
```

### 7. Verificación final

- Una URL vieja con `&token=` (guardala antes del paso 5, por ejemplo copiándola del portal viejo) da **403**.
- `python3 scripts/diagnostico_storage.py` informa «Tiene token: 0 de N». Repetilo una semana después, para confirmar que los pipelines nocturnos no crean tokens que los triggers no borren.
- Desde la consola del navegador, como cliente: `firebase.storage().ref('reports/…')` ya no tiene la función de la URL de descarga, y un `getDownloadURL` hecho con el SDK da `storage/unauthorized`.
- Un enlace público desactivado muestra «Enlace desactivado» en la próxima apertura.
- El `.pptx` de «Posgrados en el interior» se ve con sus 65 diapositivas (prueba manual; el archivo no va al repo). Al menos dos presentaciones que ya se veían bien se siguen viendo igual.

## Vuelta atrás

- **Paso 3:** volver a desplegar el hosting anterior (Hosting → historial de versiones → «Revertir»).
- **Pasos 5–6:** los tokens borrados no se recuperan. Con las reglas anteriores de Storage (el cliente vuelve a leer), el portal viejo crea tokens nuevos solo. Antes, borrá los triggers (`firebase functions:delete quitarTokenAlSubir quitarTokenAlCambiar`) o los borran otra vez. Los enlaces públicos viejos no tienen `url`: hay que regenerarlos desde el portal.

## Pruebas

```bash
# Funciones (Firestore y Auth en emulador; firmador y bucket falsos)
firebase emulators:exec --only firestore,auth --project demo-portal \
  "cd functions && venv/bin/python -m pytest -q"

# Reglas de Firestore y Storage
cd tests/rules && npm ci && npm test

# Visor de PowerPoint y verificaciones del portal (necesita Playwright con Chromium)
cd tests/visor && npm install && npm test
```

**Emuladores y URLs firmadas.** Con el portal en modo emulador (`?emu=1`), `urlTemporal` firma URLs de `storage.googleapis.com` (no del emulador de Storage), así que abrir archivos en local necesita credenciales reales y apunta al bucket real. Para probar el visor, usá `tests/visor/`.

## Costos

US$ 0/mes con el volumen actual: las invocaciones (~3.000–10.000/mes), las lecturas de Firestore y los triggers entran en la capa gratuita; `signBlob` no tiene costo; el tráfico de los archivos lo sigue sirviendo Storage. El único costo opcional es D10 (`min_instances=1` en `urlTemporal`, ~US$ 3–6/mes), no incluido.

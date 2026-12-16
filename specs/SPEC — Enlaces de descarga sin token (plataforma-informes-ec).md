# SPEC — Enlaces de descarga sin token

Dec 16, 2026 · @Equipos

## Resumen

Hoy cada vez que el portal muestra o descarga un archivo usa la **URL de descarga de Firebase Storage**, que lleva un token permanente (`…?alt=media&token=…`). Esa URL **funciona sin login ni reglas, para cualquiera que la tenga, y no vence nunca**. Un cliente autorizado puede copiarla del botón "↗ Abrir / Descargar" o del iframe (con las herramientas de desarrollo del navegador) y reenviarla. El link sigue funcionando aunque después se le quite el acceso.

Este cambio hace tres cosas:

- **(A)** El portal deja de usar URLs con token. Cada apertura pide a una Cloud Function una **URL firmada de vida corta** (5 minutos; 60 para video), que se emite solo después de verificar el acceso del usuario en el servidor.
- **(B)** Se **borran los tokens** de todos los archivos existentes y de los que se suban después. Así los links que ya circulan dejan de funcionar.
- **(C)** Los **enlaces públicos** dejan de guardar una URL con token: se abren a través de la misma función, que verifica que el enlace siga activo.
- **(D)** Al asignar un informe o una carpeta, la **descarga queda habilitada por defecto**. Hoy viene bloqueada (`DEFAULT_OPTS.noDownload: true`). Además, la función respeta el bloqueo de descarga en el servidor cuando el admin lo activa.

Además, como el servidor pasa a controlar cada apertura, las reglas de Storage se simplifican: los clientes ya no leen Storage directamente.

Repositorio `araujomelogno/plataforma-informes-ec`, revisado sobre `49ece0c`.

### Cómo funciona hoy

| Dónde | Código | Qué expone |
| --- | --- | --- |
| Ver un informe (cliente, "Mis informes", vista previa del admin, documentos de clientes) | `openUserReport()` → `reportDownloadURL()`, `previewReport()` → `getDownloadURL()` → `openViewer(url)` | La URL con token queda en el `src` del iframe (HTML), del `<video>`, en `pptxFileUrl` y en el botón "↗ Abrir / Descargar" |
| Descargar | `downloadReport()` → `getDownloadURL()` → `downloadBlobUrl()` | La misma URL |
| Informes encriptados | `reportBytes()` → `getDownloadURL()` → `fetchBytes()` | Solo el `.gpg` (no sirve sin la clave) |
| Enlace público | `generatePublicLink()` guarda la URL con token en `publicLinks/{token}.url`; el modo público (`?p=`) la lee y la abre | La URL queda guardada en un doc que **cualquiera sin login** puede leer si conoce el token del enlace. "Desactivar enlace" borra el doc, pero la URL de Storage sigue funcionando |
| Reescribir informe | `overwriteReport()` y `scripts/update_report.py` refrescan `publicLinks.url` con el token nuevo | — |
| Reglas de Storage | `reports/`: lee el admin o el cliente con `metadata.reportId ∈ accesoEfectivo.reportIds`. `clientDocs/{uid}/`: dueño o admin | Las reglas controlan quién **obtiene** la URL, no quién la **usa** |

Firebase crea un token en cada subida con el SDK o con la REST API, y `getDownloadURL()` lo devuelve. Revocar un token a mano en la consola rompe el enlace público de ese informe.

## Objetivos

1. Ninguna URL que el portal entregue a un navegador sirve más de 5 minutos (60 para video).
2. Quitar el acceso a un usuario, o desactivar un enlace público, corta el acceso en el próximo pedido, sin links viejos que sigan funcionando.
3. Los links con token que ya circulan dejan de funcionar después de la migración.
4. Ningún informe deja de verse para quien tiene acceso: dashboards HTML (parámetros, analítica, chatbot), PDF, Word, PowerPoint, video, encriptados, descargas y enlaces públicos funcionan igual que hoy.

## No-objetivos

- **Impedir que un usuario autorizado guarde el archivo.** Quien puede ver un informe puede guardarlo (captura, "guardar como", F12). Para eso están la marca de agua, el bloqueo de descarga (disuasivo) y el cifrado.
- **Cambiar el formato del enlace público.** Sigue siendo `https://<portal>/?p=TOKEN` (con `#k=…` si es encriptado). Los enlaces ya enviados siguen funcionando.
- **Servir el contenido a través de la función** (que los bytes pasen por Cloud Functions). La función solo firma URLs; el contenido lo sigue sirviendo Storage. Así no se suma tráfico ni memoria a las funciones.
- **Dominio propio para el contenido.** Las URLs firmadas son de `storage.googleapis.com`.

## Historias de usuario

- Como admin, quiero que el link de un informe que copió un cliente no funcione en otra computadora pasados unos minutos, para que no circule fuera de los usuarios habilitados.
- Como admin, quiero que al quitarle el acceso a un usuario, o al desactivar un enlace público, ya no pueda abrir el informe con ningún link que haya guardado.
- Como admin, quiero que los links que se filtraron antes de este cambio dejen de funcionar.
- Como cliente, quiero seguir abriendo y descargando mis informes igual que hoy, sin pasos extra.
- Como visitante con un enlace público activo, quiero abrirlo igual que hoy.

## Diseño

### Una sola función para abrir archivos: `urlTemporal` (callable)

`urlTemporal({ reportId })` o `urlTemporal({ clientDocId })`. Devuelve:

```
{ url, expiraEn, name, contentType, encrypted, opciones }
```

Pasos:

1. **Exige login.** Para el admin no hace más controles.
2. **Para un informe:**
   - Lee `accesoEfectivo/{uid}` y exige `reportId ∈ reportIds`. Si el informe está en `userAccess/{uid}.reportIds` pero todavía no en `accesoEfectivo` (recálculo en curso, ver C6 de la spec de carpetas), recalcula ese usuario de forma síncrona y vuelve a verificar.
   - **Aplica la caducidad en el servidor:** si `accesoEfectivo.opciones[reportId].expiresAt` ya pasó, responde `permission-denied` con `reason: 'vencido'`. Hoy la caducidad solo la controla el portal.
3. **Para un documento de cliente:** exige que `clientDocs/{id}.ownerUid == uid`.
4. **Firma la URL.** Genera una URL firmada V4 de GET para el `storagePath`, con `response-content-type` y, si se pide descarga, `response-content-disposition: attachment; filename="<nombre>"`.
   - Duración: **5 min**; **60 min** si `fileKind === 'video'`.
   - La firma usa la cuenta de servicio de la función, mediante `signBlob` de IAM: no hay claves en el código.
5. **Registra** `informesAbiertos` (P1).

Parámetro opcional `descarga: true`, para el `Content-Disposition` de "Descargar". Si el usuario no es admin y `opciones[reportId].noDownload === true`, la función rechaza `descarga: true` con `permission-denied` (`reason: 'descarga-bloqueada'`). Así el bloqueo de descarga deja de depender solo del botón oculto. Ver la nota de D11 sobre lo que esto no impide.

### Enlaces públicos: `abrirEnlacePublico` (callable, sin login)

`abrirEnlacePublico({ token })`:

1. Lee `publicLinks/{token}` con el Admin SDK. Si no existe o `enabled === false`, devuelve `not-found` con el mismo mensaje de hoy.
2. Firma la URL del informe, igual que `urlTemporal`.
3. Suma el contador (`hitCount`, `lastAccessAt`) en el servidor.
4. Devuelve `{ url, expiraEn, name, encrypted }`.

El `#k=` de los encriptados sigue sin salir del navegador.

`publicLinks` deja de tener el campo `url`. El navegador ya no necesita leer esa colección, así que la regla pasa a **solo admin**.

### Tokens: se borran siempre

- **Triggers de Storage** `quitarTokenAlSubir` (`on_object_finalized`) y `quitarTokenAlCambiar` (`on_object_metadata_updated`), sobre el bucket por defecto, para `reports/` y `clientDocs/`. Si el objeto tiene `metadata.firebaseStorageDownloadTokens`, lo borran con un `patch`. Cubren los tokens nuevos de cualquier origen: el SDK, la REST API de `update_report.py`, la consola, o un `getDownloadURL()` que cree uno.
- **Migración única** `revocarTokens` (callable, solo admin) y `scripts/revocar_tokens.py`, con la autenticación REST de los otros scripts:
  - Recorre `reports/` y `clientDocs/` y borra los tokens.
  - Borra el campo `url` de todos los `publicLinks`.
  - Tiene `--dry-run` e informa cuántos objetos tenían token.

### Reglas

**Storage.** El cliente ya no lee directamente, solo a través de URLs firmadas:

```
match /reports/{fileName} {
  allow read:  if isAdminSt();          // metadata para los scripts y la consola
  allow write: if isAdminSt();
}
match /clientDocs/{uid}/{fileName} {
  allow read:  if isAdminSt();
  allow write: if request.auth != null && (request.auth.uid == uid || isAdminSt());
}
```

Consecuencias:

- **Lo que deja de importar para los clientes:** la etiqueta `metadata.reportId` y la lectura de `accesoEfectivo` desde Storage. La función verifica el acceso con Firestore. La etiqueta se sigue poniendo, porque no estorba y sirve para diagnóstico, pero un pipeline viejo que la borre ya no rompe el acceso (el problema de MSP y CATI de noviembre).
- **Lo que queda cerrado:** un cliente no puede llamar `getDownloadURL()` desde la consola para fabricarse un token nuevo.

**Firestore:**

```
match /publicLinks/{token} {
  allow read, write: if isAdmin();       // el visitante pasa por abrirEnlacePublico
}
```

### Portal

- **Nueva fachada `abrirArchivo({reportId | clientDocId, descarga?})`:** llama a `urlTemporal` y reemplaza a `getDownloadURL()` en `openUserReport`, `previewReport`, `downloadReport`, `reportBytes` y los documentos de clientes. `getDownloadURL` se **saca** de la fachada de Storage (línea ~110).
- **Reintentos de C6:** `reportDownloadURL()` pasa a llamar a `urlTemporal`. El recálculo síncrono del paso 2 hace innecesarios los reintentos por demora del recálculo; se mantienen solo ante errores de red.
- **Visor:** se mantiene igual: el iframe del HTML apunta a la URL firmada, que es de otro origen (`storage.googleapis.com`), con el mismo `sandbox` de hoy. No hace falta cargar el HTML en memoria.
- **"↗ Abrir / Descargar":** deja de ser un `<a href>` con la URL. Es un botón que pide una URL nueva con `descarga: true` y la abre en ese momento, respetando `noDownload`.
- **Video:** usa la URL de 60 min. Ante un error de red o un 403 por vencimiento, el reproductor pide una URL nueva y sigue desde `currentTime`.
- **Modo público (`?p=`):** llama a `abrirEnlacePublico` en lugar de leer `publicLinks` y sumar el contador desde el navegador.
- **`freshUrl()`:** ya no es necesaria con URLs firmadas, que son distintas en cada pedido. Se puede dejar.
- **Reescritura de informe:** `overwriteReport()` deja de refrescar `publicLinks.url`. El enlace público sigue funcionando solo, porque apunta al `storagePath`.

### Scripts

- **`update_report.py`:** se borra el paso 4 (refrescar `publicLinks.url`). Se mantiene el aviso de que un `.gpg` local cambia la clave de sesión del enlace.
- **`etiquetar_informes.py` y `diagnostico_storage.py`:** siguen funcionando con un usuario admin. `diagnostico_storage.py` suma la columna "tiene token", que tiene que dar siempre 0.

## Requisitos P0

**D1. Función `urlTemporal`.**

- [ ] Un cliente con el informe asignado (directo o por carpeta) recibe una URL que abre el archivo.
- [ ] Un cliente sin el informe recibe `permission-denied` y ninguna URL.
- [ ] Un cliente con el acceso vencido (`expiresAt` en el pasado) recibe `permission-denied` con `reason: 'vencido'`, y el portal muestra el mensaje actual de acceso vencido.
- [ ] La URL devuelta deja de funcionar (403) a los 5 minutos; la de video, a los 60.
- [ ] Un cliente puede pedir sus propios documentos (`clientDocs`), pero no los de otro cliente.
- [ ] Una asignación recién hecha abre al primer intento, sin esperar al recálculo.

**D2. El portal no usa URLs con token.**

- [ ] `getDownloadURL` no aparece en `index.html` (se verifica con un `grep` en el test o en la CI).
- [ ] Abrir cada tipo de archivo funciona como hoy, como cliente y como admin: HTML, PDF, DOCX, PPTX, video, sin visor (descarga), encriptado y documento de cliente.
- [ ] `examples/dashboard-parametros.html` recibe sus parámetros y registra analítica.
- [ ] Un dashboard con el chatbot de n8n responde. Ver la pregunta abierta 1 sobre el origen.
- [ ] Marca de agua, bloqueo de impresión, descarga y copia, y caducidad funcionan igual.
- [ ] Un video de más de 60 minutos se reproduce entero (renueva la URL sin cortar).

**D3. Enlaces públicos por función.**

- [ ] Un enlace público activo, normal o encriptado con `#k=`, se abre sin login igual que hoy, y el contador suma 1.
- [ ] Al desactivar el enlace, la próxima apertura muestra "Enlace desactivado", y una URL firmada obtenida antes deja de servir en ≤ 5 min.
- [ ] Sin login, `db.collection('publicLinks').doc(t).get()` da `permission-denied`.
- [ ] Reescribir un informe con enlace público (desde el portal o con `update_report.py`) no requiere tocar el enlace.

**D4. Tokens borrados siempre.**

- [ ] Después de subir o reescribir un informe (portal o `update_report.py`), el objeto no tiene `firebaseStorageDownloadTokens` (lo verifica `diagnostico_storage.py`).
- [ ] Una URL vieja con `&token=` devuelve 403 después de la migración.
- [ ] `revocarTokens --dry-run` informa cuántos objetos tienen token; la corrida real deja 0. Correrlo dos veces da "0 cambios".
- [ ] Ningún doc de `publicLinks` conserva el campo `url`.

**D5. Reglas.** Las de Storage y Firestore de "Diseño".

- [ ] Un cliente que ejecuta `getDownloadURL()` o `getBytes()` sobre un informe asignado desde la consola recibe `storage/unauthorized`.
- [ ] El cliente puede subir y borrar sus documentos (`clientDocs`) como hoy.
- [ ] Los scripts (`etiquetar_informes.py`, `diagnostico_storage.py`, `update_report.py`) siguen funcionando con un usuario admin.

**D6. Tests.**

- Tests de las funciones, con emulador o mocks:
  - `urlTemporal`: admin, asignado directo, asignado por carpeta, sin acceso, vencido, `clientDocs` propio y ajeno, recálculo síncrono.
  - `abrirEnlacePublico`: activo, desactivado, inexistente y contador.
  - `quitarToken*`: borra el token y no hace nada si no hay token, para no entrar en un bucle con `metadata_updated`.
- Tests de reglas (`tests/rules/`) actualizados para D5.

**D11. Descarga habilitada por defecto al asignar.**

- En `index.html`, `DEFAULT_OPTS` pasa a `{ watermark: true, noPrint: false, noDownload: false, noCopy: false }`. Las asignaciones nuevas copian esos valores: informes en `grantReportToUser()` y carpetas en la asignación de carpeta (línea ~4086).
- **Las asignaciones existentes no cambian.** Hoy cada asignación guarda una copia completa de `DEFAULT_OPTS`, así que su `noDownload: true` está escrito y se respeta.
- **Riesgo:** `mergeOpts()` completa con `DEFAULT_OPTS` las opciones que no tienen la clave. Una asignación vieja guardada sin `noDownload` pasaría de "bloqueada" a "habilitada" sin que nadie la toque.
  - Antes de desplegar, un script (`scripts/fijar_opciones_descarga.py`, o una opción `--fijar-descarga` de `diagnostico_storage.py`) recorre `userAccess` y les escribe `noDownload: true` explícito a las `options[rid]` y `folderOptions[fid]` que no tengan la clave. Así conservan el comportamiento actual.
  - Informa cuántas corrigió; correrlo dos veces da 0.
- La protección se sigue pudiendo cambiar por usuario e informe (o carpeta), como hoy.
- **Nota para el admin y el manual:** con el visor actual, "Bloquear descarga" impide el botón y la descarga desde la función. Pero quien ve un informe HTML puede guardar la página desde el navegador, así que sigue siendo una medida disuasiva.

Criterios:

- [ ] Asignar un informe nuevo a un usuario, desde Permisos, el modal del informe o la matriz, deja la casilla "⬇️ Bloquear descarga" **destildada**, y el usuario ve el botón de descarga.
- [ ] Lo mismo al asignar una carpeta: sus informes se pueden descargar salvo que el admin lo bloquee.
- [ ] Una asignación existente con descarga bloqueada sigue bloqueada después del despliegue.
- [ ] Con la descarga bloqueada, `urlTemporal({ reportId, descarga: true })` responde `permission-denied`; sin `descarga`, el informe se sigue viendo.

**D7. Despliegue documentado** en `docs/DESPLIEGUE_enlaces_sin_token.md`, con el orden de abajo, la verificación y la vuelta atrás.

## P1

- **D8. Sin URL visible para PDF, Word y PowerPoint.** Estos visores ya bajan los bytes. Pueden usar la URL firmada solo dentro de `fetch` y mostrar el contenido desde memoria, como los encriptados, así la URL no queda ni en el DOM. El HTML y el video siguen necesitando URL.
- **D9. Registro de aperturas en el servidor.** `urlTemporal` escribe `aperturas/{id}` (uid, reportId, cuándo, IP), y las métricas de acceso pasan a contar desde ahí, no desde el navegador.
- **D10. Arranque en caliente.** `min_instances=1` en `urlTemporal` para evitar el arranque en frío (1–3 s en Python) en la primera apertura del día. Costo estimado: **~US$ 3–6/mes**. Recomendado solo si la demora molesta.

## Orden de despliegue (importante)

Si los triggers que borran tokens se despliegan **antes** que el portal nuevo, el portal viejo (que usa `getDownloadURL()`) deja de mostrar informes. El orden es:

1. **Permiso de firma.** Darle a la cuenta de servicio de las funciones el rol **Service Account Token Creator** sobre sí misma (necesario para `signBlob`). Comando en el doc de despliegue.
2. **Funciones de apertura** (todavía sin los triggers de tokens):
   `firebase deploy --only functions:urlTemporal,functions:abrirEnlacePublico`
3. **Portal nuevo:** antes, correr el script de D11 que fija `noDownload: true` donde falta la clave. Después, `firebase deploy --only hosting`. Verificar D2 y D3 con un cliente real y un enlace público. Pedir a los admins una recarga forzada (Cmd+Shift+R) para que no quede el portal viejo en caché.
4. **Actualizar `update_report.py`** en los pipelines (CATI, MSP y cualquier otro) con la versión del repo.
5. **Triggers de tokens y migración:**
   `firebase deploy --only functions:quitarTokenAlSubir,functions:quitarTokenAlCambiar,functions:revocarTokens`
   y después `python3 scripts/revocar_tokens.py --dry-run` → `python3 scripts/revocar_tokens.py`.
6. **Reglas:** `firebase deploy --only firestore:rules,storage`.
7. **Verificación final:** una URL vieja con `&token=` da 403, y `diagnostico_storage.py` da 0 objetos con token.

**Rollback:**

- Del paso 3: volver a desplegar el hosting anterior.
- De los pasos 5–6: los tokens borrados no se pueden restaurar, pero el portal viejo los regenera solo con `getDownloadURL()` si se vuelven a desplegar las reglas anteriores (el cliente necesita lectura en Storage). Los enlaces públicos viejos habría que regenerarlos.

## Diseño técnico (resumen por archivo)

| Archivo / función | Cambio | Req. |
| --- | --- | --- |
| `functions/portal/archivos.py` (nuevo) | `url_temporal`, `abrir_enlace_publico`, `quitar_token`, `revocar_tokens`; firma V4 con `signBlob` | D1, D3, D4 |
| `functions/main.py` | Callables `urlTemporal`, `abrirEnlacePublico`, `revocarTokens`; triggers de Storage `quitarTokenAlSubir`, `quitarTokenAlCambiar` | D1, D3, D4 |
| `functions/requirements.txt` | `google-cloud-storage` (si no viene con `firebase-admin`) | D1 |
| `storage.rules` | `reports/` y lectura de `clientDocs/`: solo admin | D5 |
| `firestore.rules` | `publicLinks`: solo admin | D3, D5 |
| `index.html`: fachada de Storage | Sacar `getDownloadURL`; agregar `abrirArchivo` (callable) | D2 |
| `openUserReport`, `previewReport`, `downloadReport`, `reportBytes`, `reportDownloadURL` | Usar `abrirArchivo` | D2 |
| `openViewer`, `renderVideo` | Botón de descarga en lugar de `<a href>`; renovar la URL del video | D2 |
| Modo público (`?p=`), `generatePublicLink`, `publicLinkModalBody` | `abrirEnlacePublico`; sin `url` ni contador desde el navegador | D3 |
| `overwriteReport` | No refrescar `publicLinks.url` | D3 |
| `DEFAULT_OPTS`, `grantReportToUser()`, asignación de carpeta | Descarga habilitada por defecto | D11 |
| `scripts/fijar_opciones_descarga.py` (nuevo) | Escribir `noDownload: true` explícito donde falta, antes de desplegar | D11 |
| `scripts/update_report.py` | Sin el paso 4 | D3 |
| `scripts/revocar_tokens.py` (nuevo), `scripts/diagnostico_storage.py` | Migración y columna "tiene token" | D4 |
| `functions/tests/`, `tests/rules/` | Tests | D6 |
| `docs/DESPLIEGUE_enlaces_sin_token.md` (nuevo), `README.md` | Despliegue; actualizar la sección de `update_report.py` del README (ya no refresca la URL del enlace público) | D7 |

## Costos

| Concepto | Volumen estimado | Costo |
| --- | --- | --- |
| Invocaciones de `urlTemporal` y `abrirEnlacePublico` | una por apertura o descarga: ~3.000–10.000/mes | Gratis (2 millones/mes gratis) |
| Firma de URLs (`signBlob` de IAM) | una por apertura | Sin costo |
| Lecturas de Firestore en la función | 2–3 por apertura (`users`, `accesoEfectivo`, `reports`), similar a lo que hoy leen las reglas | Gratis (50.000/día) |
| Triggers de tokens | uno o dos por subida: decenas/día | Gratis |
| Tráfico de los archivos | Igual que hoy: lo sirve Storage, no la función | Sin cambio |
| Migración `revocarTokens` | ~100 objetos, una vez | Despreciable |

**Total esperado: US$ 0/mes.** El único costo opcional es D10 (`min_instances=1`), unos US$ 3–6/mes.

## Métricas de éxito

- 0 objetos con token en `reports/` y `clientDocs/` (`diagnostico_storage.py`), verificado al desplegar y una semana después, para confirmar que los pipelines nocturnos no los vuelven a crear.
- 0 URLs entregadas por el portal con vida mayor a 5 min (60 para video).
- 0 reclamos de "no puedo abrir mi informe" en la semana posterior al despliegue.
- Tiempo de apertura de un informe similar al actual: menos de 1 s extra con la función en caliente.

## Preguntas abiertas

1. **Chatbot de n8n en los dashboards** (ingeniería): el HTML pasa a servirse desde `storage.googleapis.com` en lugar de `firebasestorage.googleapis.com`. Si el webhook de n8n restringe los orígenes por CORS, hay que agregar el nuevo. Revisarlo antes del paso 3. *Bloqueante para los dashboards con chatbot.*
2. **Duración de las URLs** (Equipos): ¿5 minutos está bien? Más corto reduce el tiempo en que un link copiado sirve; más largo da margen a conexiones lentas al abrir PDF o PowerPoint grandes.
3. **Video**: con 60 minutos de vida, un link de video copiado sirve hasta una hora. ¿Hay videos sensibles que justifiquen bajarlo (con más renovaciones)?
4. **D8 a P0** (Equipos): si un cliente exigente revisa con F12, va a ver la URL firmada del PDF o del iframe, aunque solo sirva 5 minutos. ¿Conviene que D8 sea obligatorio desde el inicio?

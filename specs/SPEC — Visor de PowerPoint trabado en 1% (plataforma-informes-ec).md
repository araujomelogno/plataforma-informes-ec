# SPEC — Visor de PowerPoint trabado en "Loading... (1%)"

Dec 16, 2026 · @Equipos

## Resumen

Algunos `.pptx` no se ven en el portal: el visor queda en **"Loading... (1%)"** y no muestra nada ni avisa. La causa es un **bug de PPTXjs v1.21.1** (la librería del visor, incluida en el repo en `vendor/pptxjs/`): no sabe procesar formas de geometría personalizada (`a:custGeom`) cuyo trazo tiene **más de un `a:arcTo`**. Es el caso de las tarjetas con esquinas redondeadas, típicas de presentaciones exportadas desde Google Slides o generadas por herramientas. Ante la primera de esas formas, la librería lanza una excepción que nadie captura y se detiene.

Este cambio:

- **(A)** corrige ese caso en `vendor/pptxjs/pptxjs.min.js`;
- **(B)** hace que el visor muestre un mensaje y ofrezca la descarga cuando PPTXjs falle por cualquier otro motivo, en lugar de quedar trabado;
- **(C)** agrega una prueba automática con un `.pptx` sintético.

Repositorio `araujomelogno/plataforma-informes-ec`, revisado sobre `49ece0c`.

### Diagnóstico (reproducido)

- **Archivo:** `Posgrados en el interior · Presentación de resultados (dic. 2026).pptx`. Tiene 65 diapositivas; 21 de ellas tienen formas `a:custGeom` con 2 a 4 `a:arcTo` por trazo.
- **Red:** en el HAR del usuario, todas las librerías y el archivo bajan con 200. El problema no es de red, permisos ni CORS.
- **Consola** (reproducido con Chromium y las mismas librerías del portal):

  ```
  TypeError: Cannot read properties of undefined (reading 'order')
      at k (pptxjs.min.js:10:191530)
  ```

- **Código** (`pptxjs.min.js`, línea 10, en el procesamiento de `a:custGeom`):

  ```js
  Vn = Nn["a:arcTo"]
  …
  void 0 !== Vn && (Fn = (y = Vn.attrs).order, …)
  ```

  Con un solo `a:arcTo`, `Vn` es un objeto. Con dos o más, el convertidor de XML devuelve un **array**, `Vn.attrs` queda `undefined` y `.order` lanza la excepción. Los bloques de `a:moveTo`, `a:cubicBezTo` y `a:close` ya contemplan el caso del array; `a:arcTo` no.
- **Parche probado:** con el cambio de A1, las **65 diapositivas** se dibujan, sin errores en la consola.

## Objetivos

1. Los `.pptx` con formas de varios arcos se ven en el portal.
2. Ningún `.pptx` vuelve a dejar el visor en "Loading… (1%)" sin explicación: si PPTXjs falla, el usuario ve un mensaje y, si la descarga está permitida, puede bajar el archivo.
3. El arreglo queda cubierto por una prueba, para que una actualización de PPTXjs no lo pierda sin que nadie se entere.

## No-objetivos

- **Fidelidad perfecta.** PPTXjs no usa las fuentes que trae el archivo (`.fntdata`), corta palabras al final de línea y dibuja con defectos algunas formas personalizadas, como los bordes de las tarjetas redondeadas. Para presentaciones donde el aspecto importa, la recomendación sigue siendo subirlas en **PDF**.
- **Reemplazar PPTXjs** por otro visor o por una conversión a PDF en el servidor (por ejemplo, LibreOffice en Cloud Run). Es otra iniciativa, con costo propio (ver P2).
- **Usar como prueba el archivo del cliente.** La prueba usa un `.pptx` sintético, sin datos de clientes.

## Historias de usuario

- Como cliente, quiero ver en el portal una presentación de resultados en PowerPoint, aunque tenga formas con esquinas redondeadas.
- Como cliente, si una presentación no se puede mostrar, quiero un mensaje claro y la opción de descargarla, no una pantalla de carga infinita.
- Como admin, quiero saber qué presentaciones fallan, para subirlas en PDF.

## Requisitos P0

**A1. Corregir `a:arcTo` múltiple en `vendor/pptxjs/pptxjs.min.js`.**

Reemplazar exactamente este fragmento (aparece una sola vez):

```js
void 0 !== Vn && (Fn = (y = Vn.attrs).order, Wn = y.hR, Zn = y.wR, $n = y.stAng, Jn = y.swAng, void (y = Nn = 0) !== (Vn = ul(Vn, ["a:pt", "attrs"])) && (Nn = Vn.x, y = Vn.y), (Vn = { type: "arcTo" }).order = Fn, Vn.hR = Wn, Vn.wR = Zn, Vn.stAng = $n, Vn.swAng = Jn, Vn.shftX = Nn, Vn.shftY = y, Yn.push(Vn))
```

por:

```js
void 0 !== Vn && (Array.isArray(Vn) || (Vn = [Vn]), Vn.forEach(function (v) { var at = v.attrs || {}, sx = 0, sy = 0, pt = ul(v, ["a:pt", "attrs"]); void 0 !== pt && (sx = pt.x, sy = pt.y); Yn.push({ type: "arcTo", order: at.order, hR: at.hR, wR: at.wR, stAng: at.stAng, swAng: at.swAng, shftX: sx, shftY: sy }) }))
```

- Antes de cambiarlo, verificar que el fragmento original aparezca exactamente una vez. Si el archivo no coincide, por ejemplo porque se actualizó la librería, no aplicar el reemplazo a ciegas: buscar el bloque equivalente de `a:arcTo` y aplicar la misma lógica.
- Revisar en el mismo bloque `a:custGeom` si `a:path` (dentro de `a:pathLst`) puede ser un array, porque varios trazos en una misma forma provocarían el mismo tipo de error en `Nn.attrs.w`. Si se puede, contemplar el array: dibujar cada trazo, o como mínimo el primero, sin excepción.
- Documentar el parche en `vendor/pptxjs/PATCHES.md`: qué se cambió, por qué y cómo reaplicarlo si se actualiza la librería. PPTXjs es MIT, y el cambio se suma al aviso de `pptxjs-LICENSE.txt`.

Criterios:

- [ ] Un `.pptx` con una forma `a:custGeom` de 2 o más `a:arcTo` se dibuja completo, sin errores en la consola.
- [ ] Los `.pptx` que hoy se ven bien se siguen viendo igual. Probar con al menos dos presentaciones ya subidas al portal.
- [ ] El archivo de la presentación "Posgrados en el interior" se ve con sus 65 diapositivas (prueba manual en el portal; el archivo no va al repo).

**B1. Error visible en lugar de "Loading… (1%)".** PPTXjs procesa el archivo de forma asíncrona y no devuelve una promesa, así que sus excepciones no llegan al `try/catch` de `openViewer`. En `renderPptx()`:

- Escuchar `error` y `unhandledrejection` en `window` mientras el visor de PowerPoint está abierto. Si el error viene de `pptxjs` o `divs2slides` (por `filename` o `stack`), reemplazar el contenido del visor por `renderErrorHTML()`, el mismo mensaje que ya usan los otros formatos. Ese mensaje ofrece la descarga si `noDownload` lo permite y sugiere pedir el informe en PDF.
- **Tiempo de espera:** si a los 45 s no apareció ninguna diapositiva (`#pptx-result .slide`), mostrar el mismo mensaje.
- Sacar esos oyentes en `closeViewer()`.
- Mostrar un `console.error('[visor pptx]', err)` con el detalle, para diagnosticar.

Criterios:

- [ ] Con un `.pptx` que provoca una excepción en PPTXjs (por ejemplo, el fixture de C1 sin el parche), el visor muestra el mensaje de error en menos de 2 s, no se queda en "Loading…".
- [ ] Con la descarga permitida, el mensaje ofrece "Descargar"; con la descarga bloqueada, no.
- [ ] Cerrar el visor y abrir otro informe no deja oyentes colgados: un error posterior en otra parte del portal no muestra el mensaje del visor.

**C1. Prueba automática.** `tests/visor/pptx.test.js` (Playwright, ya disponible en la CI o en local):

- Genera un `.pptx` sintético mínimo: una diapositiva con una forma `a:custGeom` de 2 `a:arcTo` (rectángulo con dos esquinas redondeadas) y otra diapositiva con texto. Puede ser un fixture en `tests/visor/fixtures/` generado una vez con python-pptx y editando el XML de la forma, o un script que lo arme.
- Carga `vendor/pptxjs/*` en una página de prueba, como hace `renderPptx()`.
- Verifica que se dibujen las 2 diapositivas y que no haya errores en la consola.
- Un segundo caso, con un `.pptx` corrupto, verifica que B1 muestra el mensaje de error.

## P1

- **D1. Aviso al admin al subir.** Al subir un `.pptx`, mostrar: "Los PowerPoint se ven con menor fidelidad que en PowerPoint. Para presentaciones de resultados, recomendamos subir el PDF." Se puede no volver a mostrar.
- **D2. Registrar los fallos.** Cuando B1 muestra el error, registrar en `dashboardEvents` (o en la colección de aperturas de la spec de enlaces sin token) `{reportId, tipo: 'pptx-error', mensaje}`, así el admin ve qué presentaciones conviene volver a subir en PDF.

## P2 (no se hace ahora)

- **Conversión a PDF en el servidor.** Al subir un `.pptx` o `.docx`, convertirlo a PDF con LibreOffice en Cloud Run y mostrar el PDF. Fidelidad mucho mayor (fuentes, formas, gráficos), pero suma un servicio. Costo estimado: ~US$ 0 a 2/mes con el volumen actual (Cloud Run cobra por uso y escala a cero), más unos 10 a 30 s de conversión por archivo. Evaluarlo si los PowerPoint siguen dando problemas.

## Diseño técnico (resumen por archivo)

| Archivo / función | Cambio | Req. |
| --- | --- | --- |
| `vendor/pptxjs/pptxjs.min.js` | `a:arcTo` múltiple (y `a:path` múltiple, si aplica) | A1 |
| `vendor/pptxjs/PATCHES.md` (nuevo) | Registro del parche | A1 |
| `index.html`: `renderPptx()`, `closeViewer()` | Captura de errores asíncronos, tiempo de espera, mensaje | B1 |
| `tests/visor/pptx.test.js`, `tests/visor/fixtures/` (nuevos) | Prueba con `.pptx` sintético | C1 |

**Despliegue:** solo hosting (`firebase deploy --only hosting`), sin funciones ni reglas. Para ver el cambio, recarga forzada (Cmd+Shift+R) para no usar la versión en caché de `pptxjs.min.js`. **Rollback:** volver a desplegar el hosting anterior.

## Costos

US$ 0. Es un cambio en archivos estáticos del hosting y una prueba local, sin servicios nuevos. La alternativa P2 tiene su propio costo, estimado arriba.

## Métricas de éxito

- 0 `.pptx` trabados en "Loading… (1%)": los que fallen muestran el mensaje de B1.
- La presentación "Posgrados en el interior" se ve con sus 65 diapositivas.
- Con D2: cantidad de `pptx-error` por mes, para decidir si vale la pena P2.

## Preguntas abiertas

1. **Fidelidad aceptable** (Equipos): con el parche, las tarjetas redondeadas se ven con bordes imperfectos y otra tipografía. ¿Alcanza para los clientes, o conviene adelantar P2 o pedir siempre PDF para presentaciones?

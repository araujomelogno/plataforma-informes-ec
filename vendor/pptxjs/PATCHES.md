# Parches sobre PPTXjs v1.21.1

`pptxjs.min.js` es el de la versión etiquetada **v1.21.1** de
[meshesha/PPTXjs](https://github.com/meshesha/PPTXjs) (MIT, ver
`../pptxjs-LICENSE.txt`), con los cambios de abajo. Los demás archivos de esta
carpeta van sin cambios.

| Archivo | SHA-256 |
| --- | --- |
| `pptxjs.min.js` original (v1.21.1) | `845555ec4179f557f0b78822baeffbaa6aa14c303eaaba1def7f608367eaca46` |
| `pptxjs.min.js` con los parches | `804d03bee76c226af2747f0512e8d7c88dea7555e98d61e4f94786058f0230f8` |

Spec: `specs/SPEC — Visor de PowerPoint trabado en 1% (plataforma-informes-ec).md`.
Prueba: `tests/visor/pptx.test.js` (sirve también una copia sin el parche 1 y
comprueba que falla).

## 1. Varios `a:arcTo` en un trazo de `a:custGeom`

**Síntoma.** El visor queda en "Loading... (1%)". En la consola:
`TypeError: Cannot read properties of undefined (reading 'order')`.

**Causa.** Con un solo `a:arcTo` en el trazo, el convertidor de XML de PPTXjs
devuelve un objeto; con dos o más, un array, y `Vn.attrs` queda `undefined`. Los
bloques de `a:moveTo`, `a:cubicBezTo` y `a:close` ya contemplan el array;
`a:arcTo` no. Es el caso de las tarjetas con esquinas redondeadas, típicas de
presentaciones exportadas desde Google Slides.

**Cambio** (aparece una sola vez). Antes:

```js
void 0 !== Vn && (Fn = (y = Vn.attrs).order, Wn = y.hR, Zn = y.wR, $n = y.stAng, Jn = y.swAng, void (y = Nn = 0) !== (Vn = ul(Vn, ["a:pt", "attrs"])) && (Nn = Vn.x, y = Vn.y), (Vn = { type: "arcTo" }).order = Fn, Vn.hR = Wn, Vn.wR = Zn, Vn.stAng = $n, Vn.swAng = Jn, Vn.shftX = Nn, Vn.shftY = y, Yn.push(Vn))
```

Después:

```js
void 0 !== Vn && (Array.isArray(Vn) || (Vn = [Vn]), Vn.forEach(function (v) { var at = v.attrs || {}, sx = 0, sy = 0, pt = ul(v, ["a:pt", "attrs"]); void 0 !== pt && (sx = pt.x, sy = pt.y); Yn.push({ type: "arcTo", order: at.order, hR: at.hR, wR: at.wR, stAng: at.stAng, swAng: at.swAng, shftX: sx, shftY: sy }) }))
```

## 2. Varios `a:path` en un `a:pathLst`

**Causa.** El mismo problema con `a:path`: con dos o más trazos en una misma
forma, `Nn` es un array y `Nn.attrs.w` lanza un `TypeError`.

**Cambio.** Se dibuja el **primer** trazo (el resto de la forma se omite, sin
error). Dibujarlos todos exigiría reescribir el bloque entero. Antes:

```js
var Fn = ul(y, ["a:pathLst"]), Nn = ul(Fn, ["a:path"]), On = 1 / parseInt(Nn.attrs.w) * P
```

Después:

```js
var Fn = ul(y, ["a:pathLst"]), Nn = (function (p) { return Array.isArray(p) ? p[0] : p })(ul(Fn, ["a:path"])), On = 1 / parseInt(Nn.attrs.w) * P
```

## Si se actualiza PPTXjs

1. Copiar los archivos de la versión nueva (una versión etiquetada, nunca
   `master`) y actualizar `LIB` en `index.html` si cambian los nombres.
2. Buscar los fragmentos "Antes" de arriba. Si aparecen exactamente una vez,
   reemplazarlos. Si no coinciden (otra minificación), **no reemplazar a
   ciegas**: buscar el bloque de `"a:arcTo"` y el de `"a:path"` dentro del
   procesamiento de `a:custGeom` y aplicar la misma lógica (aceptar objeto o
   array).
3. Actualizar los SHA-256 de este archivo y el fragmento `ARCTO_PARCHE` de
   `tests/visor/pptx.test.js`, y correr `cd tests/visor && npm test`.

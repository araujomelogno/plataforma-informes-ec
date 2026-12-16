"""Apertura de archivos con URLs firmadas de vida corta (spec «Enlaces de
descarga sin token»).

El portal ya no usa la URL de descarga de Firebase (`…?alt=media&token=…`),
que sirve para cualquiera que la tenga y no vence nunca. Cada apertura pide acá
una **URL firmada V4** de `storage.googleapis.com`, de 5 minutos (60 para video),
que se emite recién después de verificar el acceso en el servidor:

- `url_temporal` (callable `urlTemporal`, con login): un informe (`reportId`)
  o un documento de cliente (`clientDocId`).
- `abrir_enlace_publico` (callable `abrirEnlacePublico`, sin login): el informe
  de un enlace público activo.
- `quitar_token` (triggers de Storage) y `revocar_tokens` (migración): borran el
  token de descarga de Firebase de los objetos, para que los links con token que
  circulan dejen de funcionar.

La firma usa la cuenta de servicio de la función mediante `signBlob` de IAM (no
hay claves en el código); necesita el rol «Service Account Token Creator» de la
cuenta sobre sí misma. Ver `docs/DESPLIEGUE_enlaces_sin_token.md`.

La lógica recibe `db`, el firmador y el bucket como parámetros, así se prueba
con dobles (`functions/tests/test_archivos.py`).
"""

import datetime
import mimetypes
import re
import urllib.parse

from google.cloud import firestore

from . import permisos
from .accesos import ErrorPortal

# Vida de las URLs firmadas (objetivo 1 de la spec).
MINUTOS = 5
MINUTOS_VIDEO = 60

# La misma lista que VIDEO_EXT en index.html.
VIDEO_EXT = {"mp4", "webm", "ogg", "ogv", "mov", "m4v"}

# Prefijos de Storage que maneja el portal (los triggers ignoran el resto).
PREFIJOS = ("reports/", "clientDocs/")

# La clave de metadata donde Firebase guarda los tokens de descarga.
CLAVE_TOKEN = "firebaseStorageDownloadTokens"

# `expiresAt` es una fecha 'YYYY-MM-DD' y vale hasta el fin de ese día. El
# portal la compara con la hora local del navegador; acá, con la de Montevideo
# (UTC−3, sin horario de verano desde 2015).
try:
    from zoneinfo import ZoneInfo
    ZONA = ZoneInfo("America/Montevideo")
except Exception:  # noqa: BLE001 — sin base de zonas horarias
    ZONA = datetime.timezone(datetime.timedelta(hours=-3))

_TOKEN_ENLACE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_ID = re.compile(r"^[^/]{1,1500}$")


# ── Ayudas puras ─────────────────────────────────────────────────────

def extension(nombre):
    m = re.search(r"\.([a-z0-9]+)$", str(nombre or "").lower())
    return m.group(1) if m else ""


def es_video(nombre):
    return extension(nombre) in VIDEO_EXT


def minutos_para(nombre):
    return MINUTOS_VIDEO if es_video(nombre) else MINUTOS


def tipo_contenido(nombre, encriptado=False):
    """`Content-Type` que se fuerza en la respuesta, o None para dejar el del
    objeto. Un `.gpg` se baja como bytes: no se fuerza nada."""
    if encriptado:
        return None
    ext = extension(nombre)
    if ext in ("", "html", "htm"):
        return "text/html; charset=utf-8"
    tipo, _ = mimetypes.guess_type("x." + ext)
    return tipo


def disposicion_adjunto(nombre):
    """`Content-Disposition: attachment` con el nombre original (RFC 6266: un
    `filename` ASCII de respaldo y `filename*` en UTF-8)."""
    nombre = str(nombre or "archivo").replace("\r", " ").replace("\n", " ")
    ascii_ = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in nombre)
    utf8 = urllib.parse.quote(nombre, safe="")
    return f"attachment; filename=\"{ascii_}\"; filename*=UTF-8''{utf8}"


def vencido(opciones, ahora=None):
    """¿Ya pasó el fin del día de `opciones.expiresAt`? Una fecha mal formada
    no vence (igual que `accessExpired()` en el portal)."""
    exp = (opciones or {}).get("expiresAt")
    if not exp:
        return False
    try:
        dia = datetime.date.fromisoformat(str(exp)[:10])
    except ValueError:
        return False
    fin = datetime.datetime.combine(dia, datetime.time(23, 59, 59, 999999), tzinfo=ZONA)
    ahora = ahora or datetime.datetime.now(datetime.timezone.utc)
    return ahora > fin


def _texto(valor):
    valor = str(valor or "").strip()
    return valor if valor and _ID.match(valor) else ""


# ── El firmador real ─────────────────────────────────────────────────

class Firmador:
    """Firma URLs V4 de GET con la cuenta de servicio de la función.

    En Cloud Functions las credenciales por defecto no tienen clave privada:
    `generate_signed_url` firma con `signBlob` de IAM si recibe el email de la
    cuenta y un token de acceso. Las credenciales se reutilizan entre pedidos y
    se renuevan cuando vencen."""

    def __init__(self, bucket=None):
        self._bucket = bucket
        self._credenciales = None

    def _bucket_por_defecto(self):
        if self._bucket is None:
            from firebase_admin import storage
            self._bucket = storage.bucket()
        return self._bucket

    def _firma(self):
        import google.auth
        from google.auth.transport import requests as ga_requests

        if self._credenciales is None:
            self._credenciales, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"])
        cred = self._credenciales
        from google.oauth2 import service_account
        if isinstance(cred, service_account.Credentials):
            # Cuenta de servicio con clave (desarrollo local): firma sola.
            return {}
        if not cred.valid:
            cred.refresh(ga_requests.Request())
        return {"service_account_email": cred.service_account_email,
                "access_token": cred.token}

    def firmar(self, ruta, minutos, content_type=None, disposicion=None):
        blob = self._bucket_por_defecto().blob(ruta)
        return blob.generate_signed_url(
            version="v4",
            expiration=datetime.timedelta(minutes=minutos),
            method="GET",
            response_type=content_type,
            response_disposition=disposicion,
            **self._firma(),
        )


def _firmar(firmador, ruta, nombre, encriptado, descarga, ahora=None):
    minutos = minutos_para(nombre)
    tipo = tipo_contenido(nombre, encriptado)
    url = firmador.firmar(ruta, minutos, content_type=tipo,
                          disposicion=disposicion_adjunto(nombre) if descarga else None)
    ahora = ahora or datetime.datetime.now(datetime.timezone.utc)
    expira = ahora + datetime.timedelta(minutes=minutos)
    return url, int(expira.timestamp() * 1000), tipo


# ── urlTemporal ──────────────────────────────────────────────────────

def _usuario(db, auth_ctx):
    if auth_ctx is None or not getattr(auth_ctx, "uid", None):
        raise ErrorPortal("unauthenticated", "Tenés que iniciar sesión.")
    snap = db.collection("users").document(auth_ctx.uid).get()
    datos = (snap.to_dict() or {}) if snap.exists else {}
    return auth_ctx.uid, datos.get("role") == "admin"


def _acceso_al_informe(db, uid, rid, recalcular):
    """Opciones del usuario para el informe, o None si no lo tiene. Si el
    informe está en `userAccess` pero todavía no en `accesoEfectivo` (el
    recálculo del trigger no terminó), recalcula a ese usuario en el momento."""
    acceso = permisos.leer_acceso(db, uid)
    if rid not in (acceso.get("reportIds") or []):
        ua = db.collection("userAccess").document(uid).get()
        directos = ((ua.to_dict() or {}).get("reportIds") or []) if ua.exists else []
        if rid not in directos:
            return None
        _, acceso = recalcular(db, uid)
        acceso = acceso or {}
        if rid not in (acceso.get("reportIds") or []):
            return None
    return dict((acceso.get("opciones") or {}).get(rid) or {})


def url_temporal(db, firmador, auth_ctx, datos, recalcular=permisos.recalcular, ahora=None):
    """`urlTemporal({reportId | clientDocId, descarga?})` →
    `{url, expiraEn, name, contentType, encrypted, opciones}`.

    `expiraEn` va en milisegundos desde 1970 (UTC). `opciones` son las del
    usuario para ese informe (vacías para el admin y los documentos)."""
    datos = datos if isinstance(datos, dict) else {}
    uid, es_admin = _usuario(db, auth_ctx)
    rid = _texto(datos.get("reportId"))
    cid = _texto(datos.get("clientDocId"))
    descarga = datos.get("descarga") is True
    if bool(rid) == bool(cid):
        raise ErrorPortal("invalid-argument", "Indicá reportId o clientDocId.")

    if cid:
        snap = db.collection("clientDocs").document(cid).get()
        doc = (snap.to_dict() or {}) if snap.exists else None
        if doc is None:
            raise ErrorPortal("not-found", "El documento no existe.")
        dueno = str(doc.get("ownerUid") or "")
        if not es_admin and dueno != uid:
            raise ErrorPortal("permission-denied", "No tenés acceso a este documento.")
        ruta = str(doc.get("storagePath") or "")
        # El cliente escribe el doc (con su storagePath): solo se firma una ruta
        # dentro de su propia carpeta, nunca un informe u otro cliente.
        if not dueno or not ruta.startswith(f"clientDocs/{dueno}/") or ".." in ruta.split("/"):
            raise ErrorPortal("permission-denied", "La ruta del documento no es válida.")
        nombre = str(doc.get("name") or ruta.rsplit("/", 1)[-1])
        url, expira, tipo = _firmar(firmador, ruta, nombre, False, descarga, ahora)
        return {"url": url, "expiraEn": expira, "name": nombre, "contentType": tipo,
                "encrypted": False, "opciones": {}}

    opciones = {}
    if not es_admin:
        opciones = _acceso_al_informe(db, uid, rid, recalcular)
        if opciones is None:
            raise ErrorPortal("permission-denied", "No tenés acceso a este informe.")
        if vencido(opciones, ahora):
            raise ErrorPortal("permission-denied", "Tu acceso a este informe venció.",
                              {"reason": "vencido"})
        if descarga and opciones.get("noDownload") is True:
            raise ErrorPortal("permission-denied", "La descarga de este informe está deshabilitada.",
                              {"reason": "descarga-bloqueada"})

    snap = db.collection("reports").document(rid).get()
    rep = (snap.to_dict() or {}) if snap.exists else None
    if rep is None or not rep.get("storagePath"):
        raise ErrorPortal("not-found", "El informe no existe.")
    nombre = str(rep.get("name") or rep["storagePath"].rsplit("/", 1)[-1])
    encriptado = bool(rep.get("encrypted"))
    url, expira, tipo = _firmar(firmador, rep["storagePath"], nombre, encriptado, descarga, ahora)
    return {"url": url, "expiraEn": expira, "name": nombre, "contentType": tipo,
            "encrypted": encriptado, "opciones": opciones}


# ── abrirEnlacePublico ───────────────────────────────────────────────

def abrir_enlace_publico(db, firmador, datos, ahora=None):
    """`abrirEnlacePublico({token, descarga?, renovacion?})` →
    `{url, expiraEn, name, contentType, encrypted}`.

    Sin login. Suma el contador del enlace salvo en las descargas y las
    renovaciones (el video pide una URL nueva cuando vence la anterior). El
    `#k=` de los encriptados nunca llega acá: queda en el navegador."""
    datos = datos if isinstance(datos, dict) else {}
    token = str(datos.get("token") or "").strip()
    if not _TOKEN_ENLACE.match(token):
        raise ErrorPortal("not-found", "Este enlace público no existe o fue desactivado.",
                          {"reason": "inexistente"})
    ref = db.collection("publicLinks").document(token)
    snap = ref.get()
    enlace = (snap.to_dict() or {}) if snap.exists else None
    if enlace is None:
        raise ErrorPortal("not-found", "Este enlace público no existe o fue desactivado.",
                          {"reason": "inexistente"})
    if enlace.get("enabled") is False:
        raise ErrorPortal("not-found", "Este enlace público fue desactivado.",
                          {"reason": "desactivado"})
    rid = _texto(enlace.get("reportId"))
    rep_snap = db.collection("reports").document(rid).get() if rid else None
    rep = (rep_snap.to_dict() or {}) if rep_snap is not None and rep_snap.exists else None
    if rep is None or not rep.get("storagePath"):
        raise ErrorPortal("not-found", "Este enlace público no existe o fue desactivado.",
                          {"reason": "inexistente"})

    nombre = str(enlace.get("name") or rep.get("name") or "Informe")
    encriptado = bool(enlace.get("encrypted") or rep.get("encrypted"))
    descarga = datos.get("descarga") is True
    url, expira, tipo = _firmar(firmador, rep["storagePath"], nombre, encriptado, descarga, ahora)
    if not descarga and datos.get("renovacion") is not True:
        try:
            ref.update({"hitCount": firestore.Increment(1),
                        "lastAccessAt": firestore.SERVER_TIMESTAMP})
        except Exception as error:  # noqa: BLE001 — el contador no frena la apertura
            print(f"[archivos] no se pudo sumar el acceso del enlace: {type(error).__name__}")
    return {"url": url, "expiraEn": expira, "name": nombre, "contentType": tipo,
            "encrypted": encriptado}


# ── Tokens de descarga de Firebase ───────────────────────────────────

def tiene_token(metadata):
    return bool((metadata or {}).get(CLAVE_TOKEN))


def es_del_portal(nombre):
    return str(nombre or "").startswith(PREFIJOS)


def quitar_token(bucket, nombre, metadata):
    """Trigger de Storage: si el objeto es del portal y tiene token, lo borra.
    Devuelve True si cambió algo. Sin token no escribe nada, así el trigger de
    `metadata_updated` que provoca su propio cambio no entra en un bucle."""
    if not es_del_portal(nombre) or not tiene_token(metadata):
        return False
    blob = bucket.blob(nombre)
    # Una clave en None se borra de la metadata (PATCH del JSON API).
    blob.metadata = {CLAVE_TOKEN: None}
    blob.patch()
    return True


def revocar_tokens(db, bucket, simular=False):
    """Migración única (callable `revocarTokens` y `scripts/revocar_tokens.py`):
    borra los tokens de `reports/` y `clientDocs/` y el campo `url` de todos los
    `publicLinks`. Idempotente: la segunda corrida da 0 cambios."""
    con_token, revisados, ejemplos = 0, 0, []
    for prefijo in PREFIJOS:
        for blob in bucket.list_blobs(prefix=prefijo):
            revisados += 1
            if not tiene_token(blob.metadata):
                continue
            con_token += 1
            if len(ejemplos) < 20:
                ejemplos.append(blob.name)
            if not simular:
                blob.metadata = {CLAVE_TOKEN: None}
                blob.patch()
    enlaces = 0
    for snap in db.collection("publicLinks").stream():
        if "url" not in (snap.to_dict() or {}):
            continue
        enlaces += 1
        if not simular:
            snap.reference.update({"url": firestore.DELETE_FIELD})
    return {"simulacion": bool(simular), "objetosRevisados": revisados,
            "objetosConToken": con_token, "enlacesConUrl": enlaces,
            "ejemplos": ejemplos}

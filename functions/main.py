"""Cloud Functions del Portal de Informes (2ª gen, Python).

Funciones:

- `crearUsuario` (callable, solo admin) — alta sin contraseña + correo de
  bienvenida con el enlace para fijarla (R1, R2, R4).
- `reenviarAcceso` (callable, solo admin) — nuevo enlace + correo (R3).
- `infoCorreo` (callable, solo admin) — plantillas por defecto, variables y
  cupo diario (R4, R6, R7).
- `enviarPrueba` (callable, solo admin) — correo de prueba de una plantilla
  al admin que lo pide (R10).
- `solicitarRestablecimiento` (callable, público) — "¿Olvidaste tu
  contraseña?" por Workspace; responde igual exista o no la cuenta (R11).
- `avisarAsignacion` (callable, solo admin) — el panel la llama al habilitar
  informes o una carpeta: manda el aviso "Nuevo informe" en el momento (R5,
  R8, R9).
- `notificarAcceso` (trigger de `userAccess/{uid}`) — recalcula el acceso
  efectivo del usuario (`accesoEfectivo/{uid}`, ver `portal/permisos.py`).
- `onInformeCambio` / `onCarpetaCambio` (triggers de `reports` y `folders`) —
  recalculan a los usuarios afectados cuando un informe o una carpeta se crea,
  se borra o se mueve (y, en carpetas, si cambia el nombre o la visibilidad).
- `avisarAccesoNuevo` (trigger de `accesoEfectivo/{uid}`) — respaldo: encola el
  aviso por cada informe nuevo, también los que llegan por una carpeta (mismo
  id que el panel: no duplica).
- `reconciliarAccesos` (programada, todos los días 03:17 de Montevideo) — red
  de seguridad: recalcula a todos.
- `recalcularAccesos` (callable, solo admin) — recalcula a todos o a un uid y
  devuelve las diferencias con `userAccess` (migración y botón de reparación).
- `descartarAvisos` (callable, solo admin) — cierra sin enviar los avisos en
  espera (Configuración → Correos).
- `despacharAvisos` (programada, cada minuto) — manda los avisos de respaldo
  cuando vence la ventana.
- `urlTemporal` (callable, con login) — URL firmada de vida corta (5 min; 60
  para video) de un informe o un documento de cliente, después de verificar el
  acceso en el servidor (`portal/archivos.py`).
- `abrirEnlacePublico` (callable, público) — lo mismo para un enlace público
  activo; suma su contador.
- `quitarTokenAlSubir` / `quitarTokenAlCambiar` (triggers de Storage) — borran
  el token de descarga de Firebase de `reports/` y `clientDocs/`.
- `revocarTokens` (callable, solo admin) — migración: borra los tokens de todos
  los objetos y el campo `url` de los enlaces públicos.

Ver `docs/DESPLIEGUE_alta_usuarios_correo.md` y
`docs/DESPLIEGUE_enlaces_sin_token.md`.
"""

import firebase_admin
from firebase_admin import auth, firestore
from firebase_functions import firestore_fn, https_fn, options, scheduler_fn, storage_fn

from portal import accesos, archivos, avisos, config, correo, permisos

options.set_global_options(
    region=config.REGION,
    memory=options.MemoryOption.MB_256,
    # Tope de instancias: acota el costo ante un pico o un abuso.
    max_instances=10,
)

# La contraseña de aplicación de `notificaciones@equipos.com.uy` (Secret
# Manager). Se declara solo en las funciones que mandan correo.
SECRETOS = ["SMTP_PASSWORD"]

# La app de Firebase Admin se inicializa al importar: el SDK de funciones la
# necesita para verificar el token de cada callable antes de llamarnos. No usa
# credenciales hasta el primer uso, así que el deploy (que importa este módulo
# para descubrir las funciones) no se ve afectado.
firebase_admin.initialize_app()


def _db():
    return firestore.client()


def _cuentas():
    return auth


def _mailer():
    return correo.Workspace.desde_entorno()


def _error(error):
    codigos = {
        "unauthenticated": https_fn.FunctionsErrorCode.UNAUTHENTICATED,
        "permission-denied": https_fn.FunctionsErrorCode.PERMISSION_DENIED,
        "invalid-argument": https_fn.FunctionsErrorCode.INVALID_ARGUMENT,
        "not-found": https_fn.FunctionsErrorCode.NOT_FOUND,
        "failed-precondition": https_fn.FunctionsErrorCode.FAILED_PRECONDITION,
    }
    return https_fn.HttpsError(
        codigos.get(error.codigo, https_fn.FunctionsErrorCode.INTERNAL),
        error.mensaje, getattr(error, "detalles", None))


def _datos(req):
    return req.data if isinstance(req.data, dict) else {}


@https_fn.on_call(secrets=SECRETOS, timeout_sec=60)
def crearUsuario(req: https_fn.CallableRequest) -> dict:  # noqa: N802
    db = _db()
    try:
        actor = accesos.exigir_admin(db, req.auth)
        return accesos.crear_usuario(db, _cuentas(), _mailer(), actor,
                                     _datos(req).get("email"))
    except accesos.ErrorPortal as error:
        raise _error(error)


@https_fn.on_call(secrets=SECRETOS, timeout_sec=60)
def reenviarAcceso(req: https_fn.CallableRequest) -> dict:  # noqa: N802
    db = _db()
    datos = _datos(req)
    try:
        actor = accesos.exigir_admin(db, req.auth)
        return accesos.reenviar_acceso(db, _cuentas(), _mailer(), actor,
                                       uid=datos.get("uid"), email=datos.get("email"))
    except accesos.ErrorPortal as error:
        raise _error(error)


@https_fn.on_call(secrets=SECRETOS)
def infoCorreo(req: https_fn.CallableRequest) -> dict:  # noqa: N802
    db = _db()
    try:
        accesos.exigir_admin(db, req.auth)
        return accesos.info_correo(db, _mailer())
    except accesos.ErrorPortal as error:
        raise _error(error)


@https_fn.on_call(secrets=SECRETOS, timeout_sec=60)
def enviarPrueba(req: https_fn.CallableRequest) -> dict:  # noqa: N802
    db = _db()
    datos = _datos(req)
    try:
        actor = accesos.exigir_admin(db, req.auth)
        return accesos.enviar_prueba(
            db, _mailer(), actor, datos.get("plantilla"),
            asunto=datos.get("asunto"), cuerpo=datos.get("cuerpo"),
            remitente_nombre=datos.get("remitenteNombre"),
            reply_to=datos.get("replyTo"))
    except accesos.ErrorPortal as error:
        raise _error(error)


@https_fn.on_call(secrets=SECRETOS, timeout_sec=60)
def solicitarRestablecimiento(req: https_fn.CallableRequest) -> dict:  # noqa: N802
    # Público a propósito (el que olvidó la contraseña no tiene sesión). La
    # respuesta es siempre la misma y hay un tope de pedidos por dirección.
    return accesos.solicitar_restablecimiento(_db(), _cuentas(), _mailer(),
                                              _datos(req).get("email"))


@https_fn.on_call(secrets=SECRETOS, timeout_sec=60)
def avisarAsignacion(req: https_fn.CallableRequest) -> dict:  # noqa: N802
    """El panel la llama después de habilitar informes (`reportIds`) o una
    carpeta (`folderId`): manda el aviso «Nuevo informe» en el momento (el
    trigger queda de respaldo, sin duplicar)."""
    db = _db()
    datos = _datos(req)
    try:
        accesos.exigir_admin(db, req.auth)
        uid = str(datos.get("uid") or "").strip()
        ids = datos.get("reportIds") or []
        carpetas = datos.get("folderIds") or []
        if datos.get("folderId"):
            carpetas = [datos.get("folderId"), *carpetas]
        if not uid or not isinstance(ids, list) or not isinstance(carpetas, list) or (not ids and not carpetas):
            raise accesos.ErrorPortal("invalid-argument", "Faltan uid y reportIds o folderId.")
        return avisos.avisar_ahora(db, _mailer(), uid, [str(x) for x in ids][:200],
                                   folder_ids=[str(x) for x in carpetas][:50])
    except accesos.ErrorPortal as error:
        raise _error(error)


@https_fn.on_call(timeout_sec=120)
def descartarAvisos(req: https_fn.CallableRequest) -> dict:  # noqa: N802
    """Configuración → Correos: cierra sin enviar los avisos en espera."""
    db = _db()
    try:
        actor = accesos.exigir_admin(db, req.auth)
        return avisos.descartar_pendientes(db, actor)
    except accesos.ErrorPortal as error:
        raise _error(error)


@https_fn.on_call(timeout_sec=540)
def recalcularAccesos(req: https_fn.CallableRequest) -> dict:  # noqa: N802
    """Configuración → «Recalcular accesos» y scripts/recalcular_accesos.py:
    recalcula a un uid (o a todos) y devuelve las diferencias que quedan entre
    `userAccess` y `accesoEfectivo` (en régimen, 0)."""
    db = _db()
    try:
        accesos.exigir_admin(db, req.auth)
        uid = str(_datos(req).get("uid") or "").strip() or None
        resultado = permisos.recalcular_todos(db, uid)
        resultado["diferencias"] = [] if uid else permisos.verificar(db)
        return resultado
    except accesos.ErrorPortal as error:
        raise _error(error)


def _antes_despues(event):
    cambio = event.data
    antes = cambio.before.to_dict() if cambio and cambio.before and cambio.before.exists else None
    despues = cambio.after.to_dict() if cambio and cambio.after and cambio.after.exists else None
    return antes, despues


@firestore_fn.on_document_written(document="userAccess/{uid}", timeout_sec=120)
def notificarAcceso(event: firestore_fn.Event) -> None:  # noqa: N802
    # El aviso ya no sale de acá: lo encola avisarAccesoNuevo cuando cambia el
    # acceso efectivo (así también avisa lo que llega por una carpeta).
    permisos.recalcular(_db(), event.params["uid"])


@firestore_fn.on_document_written(document="reports/{reportId}", timeout_sec=300)
def onInformeCambio(event: firestore_fn.Event) -> None:  # noqa: N802
    antes, despues = _antes_despues(event)
    permisos.al_cambiar_informe(_db(), event.params["reportId"], antes, despues)


@firestore_fn.on_document_written(document="folders/{folderId}", timeout_sec=300)
def onCarpetaCambio(event: firestore_fn.Event) -> None:  # noqa: N802
    antes, despues = _antes_despues(event)
    permisos.al_cambiar_carpeta(_db(), event.params["folderId"], antes, despues)


@firestore_fn.on_document_written(document="accesoEfectivo/{uid}",
                                  secrets=SECRETOS, timeout_sec=120)
def avisarAccesoNuevo(event: firestore_fn.Event) -> None:  # noqa: N802
    antes, despues = _antes_despues(event)
    avisos.registrar_cambio(_db(), _mailer(), event.id, event.params["uid"],
                            antes or {}, despues or {})


@scheduler_fn.on_schedule(schedule="17 3 * * *", timezone="America/Montevideo",
                          timeout_sec=540, max_instances=1)
def reconciliarAccesos(event: scheduler_fn.ScheduledEvent) -> None:  # noqa: N802
    # Red de seguridad ante un trigger perdido o una carrera entre triggers. En
    # régimen no corrige nada: si corrige algo, conviene investigar.
    resultado = permisos.recalcular_todos(_db())
    print(f"[accesos] reconciliación: {resultado['cambiados']} de {resultado['total']} "
          f"usuarios corregidos {resultado['uidsCambiados'][:20]}")


@scheduler_fn.on_schedule(schedule="every 1 minutes", secrets=SECRETOS,
                          timeout_sec=300, max_instances=1)
def despacharAvisos(event: scheduler_fn.ScheduledEvent) -> None:  # noqa: N802
    avisos.despachar(_db(), _mailer())


# ── Archivos: URLs firmadas y tokens de descarga ─────────────────────

_firmador = None


def _firmador_():
    # Uno por instancia: reutiliza las credenciales entre pedidos.
    global _firmador
    if _firmador is None:
        _firmador = archivos.Firmador()
    return _firmador


def _bucket():
    from firebase_admin import storage
    return storage.bucket()


@https_fn.on_call(timeout_sec=30)
def urlTemporal(req: https_fn.CallableRequest) -> dict:  # noqa: N802
    """El portal la llama en cada apertura o descarga de un informe o de un
    documento de cliente."""
    try:
        return archivos.url_temporal(_db(), _firmador_(), req.auth, _datos(req))
    except accesos.ErrorPortal as error:
        raise _error(error)


@https_fn.on_call(timeout_sec=30)
def abrirEnlacePublico(req: https_fn.CallableRequest) -> dict:  # noqa: N802
    # Pública a propósito: el visitante de un enlace público no tiene sesión.
    # El token del enlace (128 bits al azar) es lo que autoriza.
    try:
        return archivos.abrir_enlace_publico(_db(), _firmador_(), _datos(req))
    except accesos.ErrorPortal as error:
        raise _error(error)


@https_fn.on_call(timeout_sec=540)
def revocarTokens(req: https_fn.CallableRequest) -> dict:  # noqa: N802
    """Migración única (scripts/revocar_tokens.py): `{simular: true}` solo
    cuenta."""
    db = _db()
    try:
        accesos.exigir_admin(db, req.auth)
        return archivos.revocar_tokens(db, _bucket(), simular=_datos(req).get("simular") is True)
    except accesos.ErrorPortal as error:
        raise _error(error)


@storage_fn.on_object_finalized(region="us-east1", timeout_sec=60)
def quitarTokenAlSubir(event: storage_fn.CloudEvent) -> None:  # noqa: N802
    # Cubre los tokens nuevos de cualquier origen: el SDK del portal, la REST
    # API de update_report.py o la consola.
    datos = event.data
    if archivos.quitar_token(_bucket(), datos.name, datos.metadata):
        print(f"[archivos] token borrado al subir: {datos.name}")


@storage_fn.on_object_metadata_updated(region="us-east1", timeout_sec=60)
def quitarTokenAlCambiar(event: storage_fn.CloudEvent) -> None:  # noqa: N802
    # Un getDownloadURL() (o la consola) puede crear un token sobre un objeto
    # existente. Sin token no escribe nada: su propio cambio no hace un bucle.
    datos = event.data
    if archivos.quitar_token(_bucket(), datos.name, datos.metadata):
        print(f"[archivos] token borrado al cambiar la metadata: {datos.name}")

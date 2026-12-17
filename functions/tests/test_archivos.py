"""D6 — URLs firmadas (`urlTemporal`, `abrirEnlacePublico`) y tokens de descarga
(`quitar_token`, `revocar_tokens`).

La firma y Storage van con dobles: el firmador falso devuelve una URL que dice
qué se firmó, y el bucket falso guarda la metadata en memoria. Firestore es el
del emulador (las pruebas que lo usan se saltean sin él).
"""

import datetime
import urllib.parse

import pytest

from portal import accesos, archivos, permisos
from tests.conftest import Actor, requiere_emuladores

UTC = datetime.timezone.utc


class FirmadorFalso:
    def __init__(self):
        self.firmas = []

    def firmar(self, ruta, minutos, content_type=None, disposicion=None):
        self.firmas.append({"ruta": ruta, "minutos": minutos, "tipo": content_type,
                            "disposicion": disposicion})
        return f"https://storage.googleapis.com/b/{urllib.parse.quote(ruta)}?X-Goog-Expires={minutos * 60}"


class BlobFalso:
    def __init__(self, bucket, nombre):
        self.bucket, self.name = bucket, nombre
        self.metadata = dict(bucket.objetos.get(nombre) or {})

    def patch(self):
        actual = self.bucket.objetos.setdefault(self.name, {})
        for k, v in (self.metadata or {}).items():
            if v is None:
                actual.pop(k, None)
            else:
                actual[k] = v
        self.bucket.parches.append(self.name)


class BucketFalso:
    def __init__(self, objetos):
        self.objetos = {k: dict(v) for k, v in objetos.items()}
        self.parches = []

    def blob(self, nombre):
        return BlobFalso(self, nombre)

    def list_blobs(self, prefix=""):
        return [BlobFalso(self, n) for n in sorted(self.objetos) if n.startswith(prefix)]


# ── Lógica pura (corre siempre) ──────────────────────────────────────

def test_video_dura_60_minutos_y_el_resto_5():
    assert archivos.minutos_para("clase.MP4") == 60
    assert archivos.minutos_para("informe.html") == 5
    assert archivos.minutos_para("informe") == 5


def test_tipo_de_contenido():
    assert archivos.tipo_contenido("a.html").startswith("text/html")
    assert archivos.tipo_contenido("informe-sin-extension").startswith("text/html")
    assert archivos.tipo_contenido("a.pdf") == "application/pdf"
    assert archivos.tipo_contenido("a.pptx").endswith("presentationml.presentation")
    assert archivos.tipo_contenido("a.html", encriptado=True) is None


def test_disposicion_con_nombre_no_ascii():
    d = archivos.disposicion_adjunto('Informe "año" ñ.pdf')
    assert d.startswith('attachment; filename="Informe _a_o_ _.pdf"')
    assert "filename*=UTF-8''Informe%20%22a%C3%B1o%22%20%C3%B1.pdf" in d


def test_vencido_es_al_fin_del_dia_en_montevideo():
    opciones = {"expiresAt": "2026-12-10"}
    # 23:30 del 10 en Montevideo = 02:30 UTC del 11: todavía vale.
    assert not archivos.vencido(opciones, datetime.datetime(2026, 12, 11, 2, 30, tzinfo=UTC))
    assert archivos.vencido(opciones, datetime.datetime(2026, 12, 11, 3, 1, tzinfo=UTC))
    assert not archivos.vencido({}, datetime.datetime(2030, 1, 1, tzinfo=UTC))
    assert not archivos.vencido({"expiresAt": "cualquier cosa"})


def test_quitar_token_borra_solo_el_token_y_no_hace_nada_sin_token():
    bucket = BucketFalso({
        "reports/a.html": {"reportId": "A", archivos.CLAVE_TOKEN: "t1"},
        "reports/b.html": {"reportId": "B"},
        "otros/c.txt": {archivos.CLAVE_TOKEN: "t3"},
    })
    assert archivos.quitar_token(bucket, "reports/a.html", bucket.objetos["reports/a.html"])
    assert bucket.objetos["reports/a.html"] == {"reportId": "A"}
    # Sin token (el trigger de metadata_updated que provoca el propio cambio): nada.
    assert not archivos.quitar_token(bucket, "reports/a.html", bucket.objetos["reports/a.html"])
    assert not archivos.quitar_token(bucket, "reports/b.html", bucket.objetos["reports/b.html"])
    # Fuera de reports/ y clientDocs/: no se toca.
    assert not archivos.quitar_token(bucket, "otros/c.txt", bucket.objetos["otros/c.txt"])
    assert bucket.parches == ["reports/a.html"]


# ── Con Firestore (emulador) ─────────────────────────────────────────

def _usuario(db, cuentas, email, rol="user"):
    cuenta = cuentas.create_user(email=email, password="secreto123")
    db.collection("users").document(cuenta.uid).set({"email": email, "role": rol})
    return Actor(cuenta.uid, email)


@pytest.fixture
def datos(entorno, admin):
    """Informes A (directo), C (por la carpeta fC), V (video), E (encriptado) y
    N (de nadie); el cliente `cli` y otro `otro`."""
    db, cuentas = entorno
    cli = _usuario(db, cuentas, "cli@x.uy")
    otro = _usuario(db, cuentas, "otro@x.uy")
    db.collection("folders").document("fC").set({"name": "Cliente", "parentId": None})
    informes = {
        "A": {"name": "A.html", "storagePath": "reports/A.html"},
        "C": {"name": "C.pdf", "storagePath": "reports/C.pdf", "folderId": "fC"},
        "V": {"name": "V.mp4", "storagePath": "reports/V.mp4"},
        "E": {"name": "E.html", "storagePath": "reports/E.html", "encrypted": True},
        "N": {"name": "N.html", "storagePath": "reports/N.html"},
    }
    for rid, rep in informes.items():
        db.collection("reports").document(rid).set(rep)
    db.collection("userAccess").document(cli.uid).set({
        "reportIds": ["A", "V", "E"], "folderIds": ["fC"],
        "options": {"A": {"watermark": True, "noDownload": True}},
    })
    permisos.recalcular(db, cli.uid)
    return {"db": db, "cuentas": cuentas, "cli": cli, "otro": otro, "admin": admin}


def _err(funcion, *args, **kwargs):
    with pytest.raises(accesos.ErrorPortal) as e:
        funcion(*args, **kwargs)
    return e.value


@requiere_emuladores
def test_cliente_abre_su_informe_directo_y_el_de_su_carpeta(datos):
    db, f = datos["db"], FirmadorFalso()
    r = archivos.url_temporal(db, f, datos["cli"], {"reportId": "A"})
    assert r["url"].startswith("https://storage.googleapis.com/") and r["name"] == "A.html"
    assert r["opciones"]["watermark"] is True and r["encrypted"] is False
    assert f.firmas[-1] == {"ruta": "reports/A.html", "minutos": 5,
                            "tipo": "text/html; charset=utf-8", "disposicion": None}
    r = archivos.url_temporal(db, f, datos["cli"], {"reportId": "C"})
    assert f.firmas[-1]["ruta"] == "reports/C.pdf" and r["contentType"] == "application/pdf"


@requiere_emuladores
def test_expira_en_5_minutos_y_60_para_video(datos):
    db, f = datos["db"], FirmadorFalso()
    ahora = datetime.datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    r = archivos.url_temporal(db, f, datos["cli"], {"reportId": "A"}, ahora=ahora)
    assert r["expiraEn"] == int((ahora + datetime.timedelta(minutes=5)).timestamp() * 1000)
    r = archivos.url_temporal(db, f, datos["cli"], {"reportId": "V"}, ahora=ahora)
    assert f.firmas[-1]["minutos"] == 60
    assert r["expiraEn"] == int((ahora + datetime.timedelta(minutes=60)).timestamp() * 1000)


@requiere_emuladores
def test_sin_acceso_no_hay_url(datos):
    db, f = datos["db"], FirmadorFalso()
    e = _err(archivos.url_temporal, db, f, datos["cli"], {"reportId": "N"})
    assert e.codigo == "permission-denied"
    e = _err(archivos.url_temporal, db, f, datos["otro"], {"reportId": "A"})
    assert e.codigo == "permission-denied"
    e = _err(archivos.url_temporal, db, f, None, {"reportId": "A"})
    assert e.codigo == "unauthenticated"
    e = _err(archivos.url_temporal, db, f, datos["cli"], {})
    assert e.codigo == "invalid-argument"
    assert f.firmas == []


@requiere_emuladores
def test_admin_abre_cualquier_informe(datos):
    db, f = datos["db"], FirmadorFalso()
    r = archivos.url_temporal(db, f, datos["admin"], {"reportId": "N", "descarga": True})
    assert r["opciones"] == {} and f.firmas[-1]["disposicion"].startswith("attachment;")
    e = _err(archivos.url_temporal, db, f, datos["admin"], {"reportId": "NO-EXISTE"})
    assert e.codigo == "not-found"


@requiere_emuladores
def test_acceso_vencido(datos):
    db, f = datos["db"], FirmadorFalso()
    db.collection("userAccess").document(datos["cli"].uid).set(
        {"options": {"V": {"expiresAt": "2020-01-01"}}}, merge=True)
    permisos.recalcular(db, datos["cli"].uid)
    e = _err(archivos.url_temporal, db, f, datos["cli"], {"reportId": "V"})
    assert e.codigo == "permission-denied" and e.detalles == {"reason": "vencido"}
    assert f.firmas == []


@requiere_emuladores
def test_descarga_bloqueada_en_el_servidor(datos):
    db, f = datos["db"], FirmadorFalso()
    e = _err(archivos.url_temporal, db, f, datos["cli"], {"reportId": "A", "descarga": True})
    assert e.codigo == "permission-denied" and e.detalles == {"reason": "descarga-bloqueada"}
    # Verlo sí.
    archivos.url_temporal(db, f, datos["cli"], {"reportId": "A"})
    # Otro informe sin bloqueo: descarga con el nombre original.
    archivos.url_temporal(db, f, datos["cli"], {"reportId": "C", "descarga": True})
    assert f.firmas[-1]["disposicion"].startswith('attachment; filename="C.pdf"')


@requiere_emuladores
def test_asignacion_recien_hecha_abre_al_primer_intento(datos):
    """Si el informe está en userAccess pero no todavía en accesoEfectivo, la
    función recalcula a ese usuario en el momento."""
    db, f = datos["db"], FirmadorFalso()
    db.collection("userAccess").document(datos["otro"].uid).set({"reportIds": ["N"]})
    assert "N" not in (permisos.leer_acceso(db, datos["otro"].uid).get("reportIds") or [])
    r = archivos.url_temporal(db, f, datos["otro"], {"reportId": "N"})
    assert r["name"] == "N.html"
    assert "N" in permisos.leer_acceso(db, datos["otro"].uid)["reportIds"]


@requiere_emuladores
def test_encriptado_no_fuerza_tipo(datos):
    db, f = datos["db"], FirmadorFalso()
    r = archivos.url_temporal(db, f, datos["cli"], {"reportId": "E"})
    assert r["encrypted"] is True and f.firmas[-1]["tipo"] is None


@requiere_emuladores
def test_documentos_de_cliente(datos):
    db, f = datos["db"], FirmadorFalso()
    cli, otro = datos["cli"], datos["otro"]
    db.collection("clientDocs").document("d1").set({
        "name": "factura.pdf", "storagePath": f"clientDocs/{cli.uid}/1_factura.pdf", "ownerUid": cli.uid})
    r = archivos.url_temporal(db, f, cli, {"clientDocId": "d1"})
    assert r["name"] == "factura.pdf" and f.firmas[-1]["ruta"] == f"clientDocs/{cli.uid}/1_factura.pdf"
    archivos.url_temporal(db, f, datos["admin"], {"clientDocId": "d1"})
    assert _err(archivos.url_temporal, db, f, otro, {"clientDocId": "d1"}).codigo == "permission-denied"
    assert _err(archivos.url_temporal, db, f, cli, {"clientDocId": "nada"}).codigo == "not-found"


@requiere_emuladores
def test_un_documento_de_cliente_no_puede_apuntar_a_un_informe(datos):
    """El cliente escribe su doc de clientDocs (y su storagePath): la función
    solo firma rutas dentro de su propia carpeta."""
    db, f = datos["db"], FirmadorFalso()
    cli = datos["cli"]
    for i, ruta in enumerate(["reports/N.html", f"clientDocs/{datos['otro'].uid}/x.pdf",
                              f"clientDocs/{cli.uid}/../../reports/N.html"]):
        db.collection("clientDocs").document(f"malo{i}").set(
            {"name": "x", "storagePath": ruta, "ownerUid": cli.uid})
        e = _err(archivos.url_temporal, db, f, cli, {"clientDocId": f"malo{i}"})
        assert e.codigo == "permission-denied"
    assert f.firmas == []


@requiere_emuladores
def test_enlace_publico_activo_suma_el_contador(datos):
    db, f = datos["db"], FirmadorFalso()
    db.collection("publicLinks").document("tok12345").set(
        {"reportId": "A", "name": "A.html", "enabled": True, "hitCount": 2})
    r = archivos.abrir_enlace_publico(db, f, {"token": "tok12345"})
    assert r["name"] == "A.html" and r["encrypted"] is False and f.firmas[-1]["ruta"] == "reports/A.html"
    enlace = db.collection("publicLinks").document("tok12345").get().to_dict()
    assert enlace["hitCount"] == 3 and enlace.get("lastAccessAt") is not None
    # Las renovaciones (video) y las descargas no cuentan como accesos.
    archivos.abrir_enlace_publico(db, f, {"token": "tok12345", "renovacion": True})
    archivos.abrir_enlace_publico(db, f, {"token": "tok12345", "descarga": True})
    assert db.collection("publicLinks").document("tok12345").get().to_dict()["hitCount"] == 3


@requiere_emuladores
def test_enlace_publico_encriptado(datos):
    db, f = datos["db"], FirmadorFalso()
    db.collection("publicLinks").document("tokenc01").set(
        {"reportId": "E", "name": "E.html", "enabled": True, "encrypted": True, "hitCount": 0})
    r = archivos.abrir_enlace_publico(db, f, {"token": "tokenc01"})
    assert r["encrypted"] is True and f.firmas[-1]["tipo"] is None


@requiere_emuladores
def test_enlace_publico_desactivado_o_inexistente(datos):
    db, f = datos["db"], FirmadorFalso()
    db.collection("publicLinks").document("tokoff01").set(
        {"reportId": "A", "name": "A.html", "enabled": False, "hitCount": 0})
    e = _err(archivos.abrir_enlace_publico, db, f, {"token": "tokoff01"})
    assert e.codigo == "not-found" and e.detalles == {"reason": "desactivado"}
    e = _err(archivos.abrir_enlace_publico, db, f, {"token": "noexiste99"})
    assert e.codigo == "not-found" and e.detalles == {"reason": "inexistente"}
    e = _err(archivos.abrir_enlace_publico, db, f, {"token": "../users/x"})
    assert e.codigo == "not-found"
    # Enlace a un informe borrado.
    db.collection("publicLinks").document("tokhue01").set(
        {"reportId": "BORRADO", "name": "x", "enabled": True, "hitCount": 0})
    assert _err(archivos.abrir_enlace_publico, db, f, {"token": "tokhue01"}).codigo == "not-found"
    assert f.firmas == []


@requiere_emuladores
def test_revocar_tokens_simula_aplica_y_es_idempotente(datos):
    db = datos["db"]
    bucket = BucketFalso({
        "reports/A.html": {"reportId": "A", archivos.CLAVE_TOKEN: "t1"},
        "reports/C.pdf": {"reportId": "C"},
        "clientDocs/u/x.pdf": {archivos.CLAVE_TOKEN: "t2,t3"},
        "otros/y": {archivos.CLAVE_TOKEN: "t4"},
    })
    db.collection("publicLinks").document("tokviejo").set(
        {"reportId": "A", "name": "A.html", "url": "https://firebasestorage…&token=t1", "enabled": True})
    db.collection("publicLinks").document("toknuevo").set({"reportId": "C", "name": "C.pdf", "enabled": True})

    sim = archivos.revocar_tokens(db, bucket, simular=True)
    assert sim["objetosConToken"] == 2 and sim["enlacesConUrl"] == 1 and sim["objetosRevisados"] == 3
    assert bucket.parches == []
    assert "url" in db.collection("publicLinks").document("tokviejo").get().to_dict()

    real = archivos.revocar_tokens(db, bucket)
    assert real["objetosConToken"] == 2 and real["enlacesConUrl"] == 1
    assert archivos.CLAVE_TOKEN not in bucket.objetos["reports/A.html"]
    assert bucket.objetos["reports/A.html"]["reportId"] == "A"
    assert archivos.CLAVE_TOKEN in bucket.objetos["otros/y"]   # fuera del portal: no se toca
    assert "url" not in db.collection("publicLinks").document("tokviejo").get().to_dict()

    otra = archivos.revocar_tokens(db, bucket)
    assert otra["objetosConToken"] == 0 and otra["enlacesConUrl"] == 0

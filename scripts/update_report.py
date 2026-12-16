#!/usr/bin/env python3
"""Actualiza (sobrescribe) un informe del Portal de Informes vía la REST API de Firebase.

No requiere backend ni Cloud Functions: se autentica como un usuario administrador
del portal, sube el archivo nuevo a la MISMA ruta de Storage del informe (lo
sobrescribe) y le vuelve a poner la etiqueta metadata.reportId (ya no decide el
acceso, que verifica la Cloud Function urlTemporal, pero sirve para diagnóstico).

El enlace público del informe (si tiene) sigue funcionando solo: apunta al
informe, no a una URL de descarga. El token de descarga que Firebase crea al
subir lo borra el trigger quitarTokenAlSubir (ver
docs/DESPLIEGUE_enlaces_sin_token.md).

Los informes encriptados (OpenPGP) solo se sobrescriben con un .gpg cifrado con
contraseña (`gpg -c`); nunca con texto plano. Con un .gpg nuevo cambia la clave
de sesión: si el informe tiene enlace público, el #k= del enlace ya no sirve y
hay que volver a copiarlo desde el portal, con la clave (o reescribir el informe
desde el portal, que la conserva).

Solo usa la librería estándar de Python 3 (no hace falta `pip install`).

────────────────────────────────────────────────────────────────────────────
USO

  # 1) Listar los informes para conocer sus IDs
  python3 update_report.py --list \
      --email admin@equipos.com.uy --password 'TU_PASSWORD'

  # 2) Sobrescribir un informe por su ID
  python3 update_report.py --report-id <ID> --file ./nuevo.html \
      --email admin@equipos.com.uy --password 'TU_PASSWORD'

Las credenciales también pueden ir en variables de entorno, para no dejarlas en
el historial de la terminal ni en scripts:

  export PORTAL_EMAIL='admin@equipos.com.uy'
  export PORTAL_PASSWORD='TU_PASSWORD'
  python3 update_report.py --report-id <ID> --file ./nuevo.html

RECOMENDACIÓN: creá un usuario admin "de servicio" dedicado para esta integración
(no reutilices tu usuario personal), así podés rotar/revocar sus credenciales sin
afectar tu acceso.
────────────────────────────────────────────────────────────────────────────
"""

import argparse
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

# ── Configuración del proyecto (valores públicos; se pueden pisar por entorno) ──
API_KEY    = os.environ.get("PORTAL_API_KEY",    "AIzaSyCNYTImSJphSSfcfPuMsgKWCFy26VH2fBk")
PROJECT_ID = os.environ.get("PORTAL_PROJECT_ID", "portal-informes-ec")
BUCKET     = os.environ.get("PORTAL_BUCKET",     "portal-informes-ec.firebasestorage.app")

IDTK   = "https://identitytoolkit.googleapis.com/v1"
FS     = f"https://firestore.googleapis.com/v1/projects/{PROJECT_ID}/databases/(default)/documents"
STOR   = f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o"


def _request(url, data=None, headers=None, method=None):
    """HTTP genérico. Serializa dict/list como JSON. Devuelve el JSON de respuesta."""
    hdrs = dict(headers or {})
    if isinstance(data, (dict, list)):
        data = json.dumps(data).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            body = resp.read()
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        raise SystemExit(f"❌ Error HTTP {e.code} en {url}\n{detail}")
    except urllib.error.URLError as e:
        raise SystemExit(f"❌ Error de conexión con {url}: {e.reason}")


def sign_in(email, password):
    """Devuelve (idToken, uid) autenticando al usuario admin por email/contraseña."""
    d = _request(
        f"{IDTK}/accounts:signInWithPassword?key={API_KEY}",
        {"email": email, "password": password, "returnSecureToken": True},
    )
    return d["idToken"], d["localId"]


def _unwrap(value):
    """Convierte un valor tipado de Firestore ({'stringValue': ...}) a algo plano."""
    if not isinstance(value, dict) or not value:
        return value
    (kind, v), = value.items()
    if kind == "integerValue":
        return int(v)
    if kind == "doubleValue":
        return float(v)
    if kind == "booleanValue":
        return bool(v)
    return v  # stringValue, timestampValue, nullValue, etc.


def parse_fields(doc):
    return {k: _unwrap(v) for k, v in (doc.get("fields") or {}).items()}


def fs_get(path, idtoken):
    return _request(f"{FS}/{path}", headers={"Authorization": f"Bearer {idtoken}"})


def list_reports(idtoken):
    reports, page = [], None
    while True:
        url = f"{FS}/reports?pageSize=300" + (f"&pageToken={page}" if page else "")
        d = _request(url, headers={"Authorization": f"Bearer {idtoken}"})
        for doc in d.get("documents", []):
            rid = doc["name"].split("/")[-1]
            f = parse_fields(doc)
            reports.append({
                "id": rid,
                "name": f.get("name", ""),
                "storagePath": f.get("storagePath", ""),
                "publicToken": f.get("publicToken"),
                "encrypted": bool(f.get("encrypted")),
            })
        page = d.get("nextPageToken")
        if not page:
            break
    return reports


def overwrite_file(storage_path, file_bytes, content_type, idtoken):
    """Sube (sobrescribe) el archivo en la ruta dada. Devuelve la metadata del objeto."""
    name = urllib.parse.quote(storage_path, safe="")
    return _request(
        f"{STOR}?name={name}",
        data=file_bytes,
        headers={"Authorization": f"Firebase {idtoken}", "Content-Type": content_type},
        method="POST",
    )


def get_metadata(storage_path, idtoken):
    """Metadata del objeto en Storage, o None si no existe (404)."""
    name = urllib.parse.quote(storage_path, safe="")
    req = urllib.request.Request(f"{STOR}/{name}", headers={"Authorization": f"Firebase {idtoken}"})
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        detail = e.read().decode(errors="replace")
        raise SystemExit(f"❌ Error HTTP {e.code} al leer la metadata de {storage_path}\n{detail}")
    except urllib.error.URLError as e:
        raise SystemExit(f"❌ Error de conexión con Storage: {e.reason}")


def tag_report_id(storage_path, report_id, idtoken, content_type=None):
    """Pone metadata.reportId en el objeto (diagnóstico: el acceso lo verifica la
    Cloud Function urlTemporal). El PATCH agrega la clave sin tocar el resto de
    la metadata; con content_type, también lo fija. Devuelve la metadata
    resultante."""
    name = urllib.parse.quote(storage_path, safe="")
    body = {"metadata": {"reportId": report_id}}
    if content_type:
        body["contentType"] = content_type
    return _request(
        f"{STOR}/{name}",
        data=body,
        headers={"Authorization": f"Firebase {idtoken}"},
        method="PATCH",
    )


def first_packet_tag(data):
    """Tag del primer paquete OpenPGP (formato nuevo u viejo), o None si no lo es."""
    if not data or not data[0] & 0x80:
        return None
    b = data[0]
    return (b & 0x3F) if b & 0x40 else ((b >> 2) & 0x0F)


def patch_report_size(report_id, size, idtoken):
    _request(
        f"{FS}/reports/{report_id}?updateMask.fieldPaths=size",
        data={"fields": {"size": {"integerValue": str(size)}}},
        headers={"Authorization": f"Bearer {idtoken}"},
        method="PATCH",
    )


def main():
    ap = argparse.ArgumentParser(
        description="Sobrescribe un informe del Portal de Informes vía la REST API de Firebase.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--email", default=os.environ.get("PORTAL_EMAIL"),
                    help="Email del usuario admin (o variable PORTAL_EMAIL).")
    ap.add_argument("--password", default=os.environ.get("PORTAL_PASSWORD"),
                    help="Contraseña del usuario admin (o variable PORTAL_PASSWORD).")
    ap.add_argument("--list", action="store_true",
                    help="Lista los informes (id, nombre) y termina.")
    ap.add_argument("--report-id", help="ID de Firestore del informe a sobrescribir.")
    ap.add_argument("--file", help="Ruta del archivo nuevo que reemplazará al informe.")
    args = ap.parse_args()

    if not args.email or not args.password:
        sys.exit("❌ Faltan credenciales. Usá --email/--password o PORTAL_EMAIL/PORTAL_PASSWORD.")

    idtoken, uid = sign_in(args.email, args.password)

    if args.list:
        reports = list_reports(idtoken)
        if not reports:
            print("(No hay informes.)")
            return
        print(f"{'ID':<24}  {'NOMBRE'}")
        print("-" * 60)
        for r in reports:
            flag = ("  🔒 encriptado" if r["encrypted"] else "") + ("  🔗 público" if r["publicToken"] else "")
            print(f"{r['id']:<24}  {r['name']}{flag}")
        return

    if not args.report_id or not args.file:
        sys.exit("❌ Para sobrescribir necesitás --report-id y --file. (Usá --list para ver los IDs.)")

    if not os.path.isfile(args.file):
        sys.exit(f"❌ No existe el archivo: {args.file}")

    # 1) Leer el informe para conocer su ruta de Storage y si tiene enlace público
    doc = fs_get(f"reports/{args.report_id}", idtoken)
    fields = parse_fields(doc)
    storage_path = fields.get("storagePath")
    if not storage_path:
        sys.exit("❌ El informe no tiene 'storagePath'. Verificá el --report-id.")
    public_token = fields.get("publicToken")

    encrypted = bool(fields.get("encrypted"))
    with open(args.file, "rb") as fh:
        data = fh.read()

    # Un informe encriptado nunca se sobrescribe con texto plano: solo con un .gpg
    # cifrado con contraseña (empieza con un paquete SKESK, tag 3).
    if encrypted:
        if not args.file.lower().endswith((".gpg", ".pgp")):
            sys.exit("❌ Informe encriptado: pasá un .gpg cifrado con gpg -c, o reescribilo desde el portal (🔄 Reescribir).")
        if first_packet_tag(data) != 3:
            sys.exit("❌ El .gpg no está cifrado con contraseña (no empieza con un paquete SKESK). Ciframelo con gpg -c.")

    # 2) Sobrescribir el archivo en la misma ruta
    content_type = "application/pgp-encrypted" if encrypted else (mimetypes.guess_type(args.file)[0] or "text/html")
    overwrite_file(storage_path, data, content_type, idtoken)
    print(f"✅ Informe sobrescrito: '{fields.get('name', storage_path)}'  ({len(data)} bytes, {content_type})")

    # 2b) Al sobrescribir, Storage reemplaza la metadata: volvemos a poner la
    # etiqueta reportId (diagnóstico; el acceso lo verifica urlTemporal).
    tag_report_id(storage_path, args.report_id, idtoken, content_type)
    check = get_metadata(storage_path, idtoken) or {}
    if (check.get("metadata") or {}).get("reportId") != args.report_id:
        print("⚠ No quedó la etiqueta reportId (no afecta el acceso). "
              "Podés corregirla con scripts/etiquetar_informes.py.")
    else:
        print("🏷  Etiqueta reportId verificada.")

    # 3) Actualizar el tamaño en la metadata del informe (columna 'Tamaño' del panel)
    try:
        patch_report_size(args.report_id, len(data), idtoken)
    except SystemExit as e:
        print(f"⚠ No se pudo actualizar el tamaño en la metadata: {e}")

    # 4) El enlace público (si tiene) no se toca: apunta al informe y la Cloud
    # Function abrirEnlacePublico firma la ruta en cada apertura.
    if public_token and encrypted:
        print("🔗 ⚠ El .gpg nuevo tiene otra clave de sesión: el #k= del enlace público ya no sirve. "
              "Copiá el enlace nuevo desde el portal (🔗 Link público, con la clave) y volvé a enviarlo.")
    elif public_token:
        print("🔗 El enlace público sigue funcionando con el contenido nuevo.")

    print("Listo.")


if __name__ == "__main__":
    main()

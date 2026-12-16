#!/usr/bin/env python3
"""Diagnóstico de `storage/unauthorized`: qué informes un cliente tiene en su
acceso efectivo pero Storage no le deja leer, y por qué.

La regla de Storage deja leer un archivo de reports/ a un cliente si
`metadata.reportId` del objeto está en accesoEfectivo/{uid}.reportIds. Este
script revisa, para cada informe que figura en algún accesoEfectivo:
  · que el archivo exista,
  · que esté directo bajo reports/ (la regla es match /reports/{fileName}:
    no cubre subcarpetas),
  · que tenga metadata.reportId y que coincida con el id del doc,
  · si dos docs apuntan al mismo archivo.
Solo lee: no cambia nada.

USO (con un usuario admin del portal):
  PORTAL_EMAIL=… PORTAL_PASSWORD='…' python3 scripts/diagnostico_storage.py
"""
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import update_report as ur                     # noqa: E402
from recalcular_accesos import _lista, listar  # noqa: E402


def main():
    email, password = os.environ.get("PORTAL_EMAIL"), os.environ.get("PORTAL_PASSWORD")
    if not email or not password:
        sys.exit("❌ Definí PORTAL_EMAIL y PORTAL_PASSWORD (usuario admin).")
    idtoken, _ = ur.sign_in(email, password)

    reports = {r["id"]: r for r in ur.list_reports(idtoken)}
    efectivos = listar("accesoEfectivo", idtoken)
    usuarios = listar("users", idtoken)

    def email_de(uid):
        return ((usuarios.get(uid) or {}).get("email") or {}).get("stringValue") or uid

    # informe -> usuarios que lo tienen en su acceso efectivo
    quien = defaultdict(list)
    for uid, f in efectivos.items():
        for rid in _lista(f.get("reportIds")):
            quien[rid].append(uid)

    por_ruta = defaultdict(list)
    for r in reports.values():
        if r["storagePath"]:
            por_ruta[r["storagePath"]].append(r["id"])

    problemas = []
    for rid, uids in sorted(quien.items(), key=lambda x: -len(x[1])):
        r = reports.get(rid)
        if not r:
            problemas.append((rid, "(sin doc)", "el doc del informe no existe", uids, None))
            continue
        path = r["storagePath"]
        motivo, actualizado = None, None
        if not path:
            motivo = "el doc no tiene storagePath"
        elif path.count("/") != 1 or not path.startswith("reports/"):
            motivo = "la ruta no está directo bajo reports/ (la regla no la cubre)"
        else:
            meta = ur.get_metadata(path, idtoken)
            if meta is None:
                motivo = "el archivo no existe en Storage"
            else:
                actualizado = meta.get("updated")
                tag = (meta.get("metadata") or {}).get("reportId")
                if not tag:
                    motivo = "SIN etiqueta reportId (¿reescrito por un script/pipeline viejo?)"
                elif tag != rid:
                    motivo = f"etiqueta de OTRO informe (reportId={tag})"
        if len(por_ruta.get(path, [])) > 1:
            motivo = (motivo + " · " if motivo else "") + \
                f"archivo compartido por {len(por_ruta[path])} docs: {', '.join(por_ruta[path])}"
        if motivo:
            problemas.append((rid, r["name"] or path, motivo, uids, actualizado))

    print(f"{len(reports)} informes · {len(efectivos)} accesos efectivos · "
          f"{len(quien)} informes asignados a alguien.\n")
    if not problemas:
        print("✅ Todo informe asignado tiene su archivo bien etiquetado.\n"
              "   Si un usuario igual ve storage/unauthorized, pasame su email y el informe.")
        return
    print(f"❌ {len(problemas)} informes que algún cliente NO puede abrir:\n")
    for rid, nombre, motivo, uids, act in problemas:
        print(f"• {nombre}  [{rid}]")
        print(f"    motivo: {motivo}")
        if act:
            print(f"    archivo modificado por última vez: {act}")
        print(f"    afecta a {len(uids)} usuario(s): {', '.join(email_de(u) for u in uids[:8])}"
              + (" …" if len(uids) > 8 else ""))
        print()


if __name__ == "__main__":
    main()

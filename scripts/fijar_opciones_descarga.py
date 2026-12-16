#!/usr/bin/env python3
"""D11 de «Enlaces de descarga sin token»: antes de desplegar el portal nuevo,
deja `noDownload: true` explícito en las asignaciones que no tienen la clave.

El portal nuevo arranca cada asignación con la descarga HABILITADA
(`DEFAULT_OPTS.noDownload: false`), y `mergeOpts()` completa con esos valores
lo que una asignación no tiene guardado. Una asignación vieja guardada sin
`noDownload` pasaría de «bloqueada» a «habilitada» sin que nadie la toque. Este
script se lo escribe, en cada `userAccess/{uid}`:

  · `options[reportId]` (informes asignados y los que tienen opciones guardadas);
  · `folderOptions[folderId]` (carpetas asignadas y las que tienen opciones).

Solo escribe donde falta la clave: lo que ya dice `noDownload: true` o `false`
queda igual. Es idempotente: la segunda corrida da 0 cambios. (Si ya se corrió
scripts/bloquear_descargas.py, lo normal es que dé 0.)

Usa la misma autenticación REST como admin que update_report.py y solo la
librería estándar de Python 3.

USO
  python3 scripts/fijar_opciones_descarga.py --dry-run   # muestra qué cambiaría
  python3 scripts/fijar_opciones_descarga.py             # lo aplica
  (credenciales: --email/--password o PORTAL_EMAIL/PORTAL_PASSWORD)
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import update_report as ur                                                # noqa: E402
from bloquear_descargas import _lista, _mapa, bloquear, listar_accesos   # noqa: E402


def sin_clave(campos):
    """{'options': [rid…], 'folderOptions': [fid…]} cuyas opciones no tienen
    la clave `noDownload` (ni true ni false)."""
    out = {}
    for mapa, lista in (("options", "reportIds"), ("folderOptions", "folderIds")):
        guardadas = _mapa(campos.get(mapa))
        ids = list(dict.fromkeys(_lista(campos.get(lista)) + list(guardadas)))
        out[mapa] = [i for i in ids if "noDownload" not in _mapa(guardadas.get(i))]
    return out


def main():
    ap = argparse.ArgumentParser(description="Escribe noDownload: true donde la asignación no tiene la clave.")
    ap.add_argument("--email", default=os.environ.get("PORTAL_EMAIL"),
                    help="Email del usuario admin (o variable PORTAL_EMAIL).")
    ap.add_argument("--password", default=os.environ.get("PORTAL_PASSWORD"),
                    help="Contraseña del usuario admin (o variable PORTAL_PASSWORD).")
    ap.add_argument("--dry-run", action="store_true", help="Muestra qué cambiaría, sin escribir nada.")
    args = ap.parse_args()

    if not args.email or not args.password:
        sys.exit("❌ Faltan credenciales. Usá --email/--password o PORTAL_EMAIL/PORTAL_PASSWORD.")
    idtoken, _ = ur.sign_in(args.email, args.password)

    accesos = listar_accesos(idtoken)
    print(f"{len(accesos)} usuarios con asignaciones." + ("  (simulación: no se escribe nada)" if args.dry_run else ""))
    usuarios = informes = carpetas = 0
    for uid, campos in sorted(accesos.items()):
        cambios = sin_clave(campos)
        n_inf, n_car = len(cambios["options"]), len(cambios["folderOptions"])
        if not n_inf and not n_car:
            continue
        usuarios += 1
        informes += n_inf
        carpetas += n_car
        print(f"   {uid}: {n_inf} informe(s), {n_car} carpeta(s) sin la clave noDownload")
        if not args.dry_run:
            bloquear(uid, cambios, idtoken)   # PATCH de solo <mapa>.<id>.noDownload = true

    resumen = f"{informes} asignaciones de informes y {carpetas} de carpetas, en {usuarios} usuarios"
    if args.dry_run:
        print(f"\nSe fijaría noDownload: true en {resumen}. Corré sin --dry-run para aplicarlo.")
    elif usuarios:
        print(f"\n✅ noDownload: true fijado en {resumen}. Volvé a correrlo: tiene que dar 0.")
    else:
        print("\n✅ 0 cambios: todas las asignaciones ya tienen la clave noDownload.")


if __name__ == "__main__":
    main()

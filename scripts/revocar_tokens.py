#!/usr/bin/env python3
"""Migración única de «Enlaces de descarga sin token»: borra los tokens de
descarga de Firebase de todos los archivos del portal.

La URL de descarga de Firebase (`…?alt=media&token=…`) funciona para cualquiera
que la tenga y no vence nunca. Después de esta migración, los links con token
que circulan (copiados del visor, del iframe o guardados en un enlace público)
dejan de funcionar: el portal abre todo con URLs firmadas de vida corta.

Llama a la Cloud Function `revocarTokens` (solo admin), que:
  · recorre reports/ y clientDocs/ y borra la clave firebaseStorageDownloadTokens
    de la metadata de cada objeto;
  · borra el campo `url` de todos los docs de publicLinks.
Es idempotente: la segunda corrida informa 0 cambios.

IMPORTANTE: correrlo recién en el paso 5 del despliegue, con el portal nuevo
ya publicado (docs/DESPLIEGUE_enlaces_sin_token.md). Con el portal viejo, los
clientes dejarían de poder abrir los informes.

Usa la misma autenticación REST como admin que update_report.py y solo la
librería estándar de Python 3.

USO
  python3 scripts/revocar_tokens.py --dry-run     # cuenta, sin cambiar nada
  python3 scripts/revocar_tokens.py               # borra los tokens
  (credenciales: --email/--password o PORTAL_EMAIL/PORTAL_PASSWORD)
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import update_report as ur                       # noqa: E402
from recalcular_accesos import llamar            # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="Borra los tokens de descarga de Firebase de reports/ y clientDocs/.")
    ap.add_argument("--email", default=os.environ.get("PORTAL_EMAIL"),
                    help="Email del usuario admin (o variable PORTAL_EMAIL).")
    ap.add_argument("--password", default=os.environ.get("PORTAL_PASSWORD"),
                    help="Contraseña del usuario admin (o variable PORTAL_PASSWORD).")
    ap.add_argument("--dry-run", action="store_true", help="Solo cuenta: no cambia nada.")
    args = ap.parse_args()

    if not args.email or not args.password:
        sys.exit("❌ Faltan credenciales. Usá --email/--password o PORTAL_EMAIL/PORTAL_PASSWORD.")
    idtoken, _ = ur.sign_in(args.email, args.password)

    r = llamar("revocarTokens", {"simular": bool(args.dry_run)}, idtoken)
    objetos, enlaces = r.get("objetosConToken", 0), r.get("enlacesConUrl", 0)
    print(f"{r.get('objetosRevisados', 0)} objetos revisados en reports/ y clientDocs/.")
    for nombre in r.get("ejemplos") or []:
        print(f"   • {nombre}")
    if args.dry_run:
        print(f"\nTienen token {objetos} objeto(s); {enlaces} enlace(s) público(s) guardan una URL.\n"
              "Corré sin --dry-run para borrarlos.")
    elif objetos or enlaces:
        print(f"\n✅ Tokens borrados de {objetos} objeto(s) y URL borrada de {enlaces} enlace(s) público(s).\n"
              "   Volvé a correrlo: tiene que dar 0 cambios.")
    else:
        print("\n✅ 0 cambios: ningún objeto tiene token y ningún enlace guarda una URL.")


if __name__ == "__main__":
    main()

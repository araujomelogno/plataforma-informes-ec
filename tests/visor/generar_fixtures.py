#!/usr/bin/env python3
"""Genera los .pptx sintéticos de tests/visor/fixtures/ (sin datos de clientes).

  arcos.pptx    2 diapositivas: una tarjeta con dos esquinas redondeadas, una
                forma `a:custGeom` cuyo trazo tiene DOS `a:arcTo` (el caso que
                dejaba a PPTXjs v1.21.1 en "Loading... (1%)"), y una de texto.
  corrupto.pptx no es un .zip: PPTXjs no lo puede abrir.

Necesita python-pptx (`pip install python-pptx`). Los archivos generados se
versionan; solo hay que volver a correrlo si cambia este script:

  python3 tests/visor/generar_fixtures.py
"""
import copy
import os

from lxml import etree
from pptx import Presentation
from pptx.util import Inches, Pt

AQUI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")

A = "http://schemas.openxmlformats.org/drawingml/2006/main"

# Rectángulo de 3657600 × 1828800 EMU con las esquinas de arriba redondeadas:
# cada esquina es un `a:arcTo` (radio 182880 EMU).
CUST_GEOM = f"""
<a:custGeom xmlns:a="{A}">
  <a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/>
  <a:rect l="0" t="0" r="r" b="b"/>
  <a:pathLst>
    <a:path w="3657600" h="1828800">
      <a:moveTo><a:pt x="182880" y="0"/></a:moveTo>
      <a:lnTo><a:pt x="3474720" y="0"/></a:lnTo>
      <a:arcTo wR="182880" hR="182880" stAng="16200000" swAng="5400000"/>
      <a:lnTo><a:pt x="3657600" y="1828800"/></a:lnTo>
      <a:lnTo><a:pt x="0" y="1828800"/></a:lnTo>
      <a:lnTo><a:pt x="0" y="182880"/></a:lnTo>
      <a:arcTo wR="182880" hR="182880" stAng="10800000" swAng="5400000"/>
      <a:close/>
    </a:path>
  </a:pathLst>
</a:custGeom>
"""


def arcos():
    p = Presentation()
    vacia = p.slide_layouts[6]

    s1 = p.slides.add_slide(vacia)
    forma = s1.shapes.add_shape(1, Inches(1), Inches(1), Inches(4), Inches(2))  # rectángulo
    forma.text_frame.text = "Tarjeta con esquinas redondeadas"
    sp_pr = forma._element.spPr
    prst = sp_pr.find(f"{{{A}}}prstGeom")
    nuevo = etree.fromstring(CUST_GEOM)
    sp_pr.replace(prst, copy.deepcopy(nuevo))

    s2 = p.slides.add_slide(vacia)
    caja = s2.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1))
    caja.text_frame.text = "Segunda diapositiva"
    caja.text_frame.paragraphs[0].runs[0].font.size = Pt(28)

    p.save(os.path.join(AQUI, "arcos.pptx"))


def corrupto():
    with open(os.path.join(AQUI, "corrupto.pptx"), "wb") as f:
        f.write(b"Esto no es un archivo .pptx (no es un .zip).\n" * 20)


if __name__ == "__main__":
    os.makedirs(AQUI, exist_ok=True)
    arcos()
    corrupto()
    print("Fixtures generados en", AQUI)

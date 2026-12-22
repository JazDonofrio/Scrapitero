"""MendozaCatastroFetcher — parcelas catastrales de la provincia de Mendoza, Argentina.

Fuente: ArcGIS Server de la IDE Mendoza (sin autenticación), capas «Hosted»:

    https://ide.mendoza.gov.ar/server/rest/services/Hosted/<capa>/FeatureServer/0

El GeoServer del visor (`idemza2.mendoza.gov.ar`) devuelve 503 «mantenimiento» desde
fuera del país y 403 por Tor (dic-2026); este ArcGIS sí contesta, con query paginada
(maxRecordCount 2000) y salida GeoJSON en 4326.

Hay una capa por departamento y varias versiones de cada una. Sólo está cargado
San Rafael, con `parcelas_sr_v3_2`: la más nueva (editada el 15-oct-2026) y la de más
lotes (45.636 en el recuadro del centro contra 44.483 de `Parcelas_San_Rafael`, que es
de ene-2025). Para otro departamento hay que agregar su capa en CAPAS.

Atributos mapeados a la tabla parcelas:
  nomenclatura_catastral  ← nc (21 dígitos; arranca con 17 = San Rafael)
  partida_inmobiliaria    ← padron (casi siempre «Sin información disponible» → NULL)
  calle, numero           ← calle, altura («S/N» → sin número)
  area_m2_terreno         ← calculada en el huso UTM de la zona (geo.area_m2)
  estado_provincia        ← "Mendoza"
  fuente_parcela          ← "mendoza_ide"
"""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Optional

import httpx
from loguru import logger
from pydantic import BaseModel
from shapely.geometry import shape
from sqlalchemy import text

from scrapitero.agents._run import agent_run
from scrapitero.agents import geo
from scrapitero.agents.salta_catastro_fetcher import (
    _find_existing, _get_latest_survey, _load_zone, _to_polygon)
from scrapitero.db.engine import get_engine

BASE_URL = "https://ide.mendoza.gov.ar/server/rest/services/Hosted"
FUENTE = "mendoza_ide"

# departamento → capa de parcelas. El orden es el de prueba: la primera con lotes en la
# zona es la que se baja.
CAPAS: dict[str, str] = {
    "San Rafael": "parcelas_sr_v3_2",
}

_SIN_DATO = {"", "s/n", "sn", "s-n", "0", "sin información disponible", "sin informacion disponible"}


class MendozaCatastroInput(BaseModel):
    region_id: str
    survey_id: Optional[str] = None
    batch_size: int = 2000         # el máximo del servidor
    delay_ms: int = 200


class MendozaCatastroOutput(BaseModel):
    ok: bool
    parcelas_insertadas: int = 0
    parcelas_actualizadas: int = 0
    fuera_zona: int = 0
    fuente_usada: str = ""
    error: Optional[str] = None


def _vacio(v) -> Optional[str]:
    if v is None:
        return None
    s = str(v).strip()
    return None if s.lower() in _SIN_DATO else s


def _numero(altura) -> Optional[str]:
    """'1250' → '1250'; 'S/N', '0', ' ' → None. Si trae texto pegado se queda con el número."""
    s = _vacio(altura)
    if not s:
        return None
    m = re.search(r"\d+", s)
    return m.group(0) if m and m.group(0).lstrip("0") else None


def _query(cli: httpx.Client, capa: str, geometria: str, **extra) -> dict:
    # POST: el polígono de la zona no entra cómodo en una URL.
    params = {
        "geometry": geometria, "geometryType": "esriGeometryPolygon", "inSR": 4326,
        "spatialRel": "esriSpatialRelIntersects", **extra,
    }
    for intento in range(4):
        try:
            r = cli.post(f"{BASE_URL}/{capa}/FeatureServer/0/query", data=params)
            r.raise_for_status()
            d = r.json()
            if "error" in d:
                raise RuntimeError(f"IDE Mendoza ({capa}): {d['error'].get('message')}")
            return d
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as e:
            if intento == 3:
                raise RuntimeError(f"IDE Mendoza ({capa}) no responde: {e}")
            time.sleep(5 * (intento + 1))
    raise AssertionError("inalcanzable")


def _guardar(conn, region_id: str, survey_id: str, geom, props: dict) -> str:
    """Identidad survey + nomenclatura + centroide, como en Salta. 'inserted' | 'updated'."""
    nom = _vacio(props.get("nc"))
    c = geom.centroid
    lat, lng = round(c.y, 7), round(c.x, 7)
    calle = _vacio(props.get("calle"))
    vals = {
        "geom": geom.wkt, "lat": lat, "lng": lng, "area": geo.area_m2(geom),
        "calle": calle, "numero": _numero(props.get("altura")) if calle else None,
        "barrio": _vacio(props.get("barrio")), "partida": _vacio(props.get("padron")),
        "src": FUENTE if calle else None, "conf": 0.9 if calle else None,
        "fuente": FUENTE, "nom": nom, "sid": survey_id,
    }
    pid = _find_existing(conn, survey_id, nom, lat, lng)
    if pid:
        # La dirección no se pisa si alguien la corrigió a mano.
        conn.execute(text("""
            UPDATE parcelas SET
                geometry = ST_GeomFromText(:geom, 4326), centroid_lat = :lat, centroid_lng = :lng,
                area_m2_terreno = COALESCE(:area, area_m2_terreno),
                partida_inmobiliaria = COALESCE(:partida, partida_inmobiliaria),
                barrio = COALESCE(:barrio, barrio),
                calle  = CASE WHEN direccion_source = 'manual' THEN calle  ELSE COALESCE(:calle, calle) END,
                numero = CASE WHEN direccion_source = 'manual' THEN numero ELSE COALESCE(:numero, numero) END,
                direccion_source = CASE WHEN direccion_source = 'manual' THEN direccion_source
                                        ELSE COALESCE(:src, direccion_source) END,
                estado_provincia = 'Mendoza', pais = 'Argentina', fuente_parcela = :fuente
            WHERE parcela_id = :pid
        """), {**vals, "pid": pid})
        return "updated"
    conn.execute(text("""
        INSERT INTO parcelas (
            parcela_id, survey_id, region_id, geometry, centroid_lat, centroid_lng,
            area_m2_terreno, calle, numero, barrio, direccion_source, direccion_confidence,
            municipio, estado_provincia, pais, fuente_parcela, nomenclatura_catastral,
            partida_inmobiliaria
        ) VALUES (
            :pid, :sid, :region, ST_GeomFromText(:geom, 4326), :lat, :lng,
            :area, :calle, :numero, :barrio, :src, :conf,
            :municipio, 'Mendoza', 'Argentina', :fuente, :nom, :partida
        )
    """), {**vals, "pid": str(uuid.uuid4()), "region": region_id,
           "municipio": props.get("_depto")})
    return "inserted"


@agent_run
def run(inp: MendozaCatastroInput) -> MendozaCatastroOutput:
    _, zona = _load_zone(inp.region_id, inp.survey_id)
    if zona is None or zona.is_empty:
        return MendozaCatastroOutput(ok=False, error=f"Región '{inp.region_id}' sin polígono")
    survey_id = inp.survey_id or _get_latest_survey(inp.region_id)
    if not survey_id:
        return MendozaCatastroOutput(ok=False, error=f"No hay survey para '{inp.region_id}'")

    # Geometría de consulta en formato Esri: anillos del polígono (o de cada parte).
    partes = getattr(zona, "geoms", [zona])
    anillos = [list(map(list, p.exterior.coords)) for p in partes]
    geometria = json.dumps({"rings": anillos, "spatialReference": {"wkid": 4326}})

    ins = act = fuera = 0
    engine = get_engine()
    try:
        with httpx.Client(timeout=120, headers={"User-Agent": "scrapitero-catastro/1.0"}) as cli:
            depto = capa = None
            total = 0
            for d, c in CAPAS.items():
                total = _query(cli, c, geometria, returnCountOnly="true", f="json").get("count", 0)
                if total:
                    depto, capa = d, c
                    break
            if not capa:
                return MendozaCatastroOutput(
                    ok=False, error="La IDE Mendoza no tiene lotes cargados para esta zona "
                                    f"(sólo {', '.join(CAPAS)})")
            logger.info(f"MendozaCatastro '{inp.region_id}': {total} lotes en {capa} ({depto})")

            offset = 0
            while True:
                d = _query(cli, capa, geometria, f="geojson", outSR=4326,
                           outFields="nc,padron,calle,altura,barrio", orderByFields="fid",
                           resultOffset=offset, resultRecordCount=inp.batch_size)
                feats = d.get("features") or []
                with engine.begin() as conn:
                    for f in feats:
                        props = f.get("properties") or {}
                        if not f.get("geometry") or not _vacio(props.get("nc")):
                            continue
                        geom = _to_polygon(shape(f["geometry"]))
                        if not zona.intersects(geom):
                            fuera += 1
                            continue
                        props["_depto"] = depto
                        if _guardar(conn, inp.region_id, survey_id, geom, props) == "inserted":
                            ins += 1
                        else:
                            act += 1
                offset += len(feats)
                logger.info(f"  MendozaCatastro: {offset}/{total} lotes, {ins} nuevos")
                if not feats or not (d.get("exceededTransferLimit") or
                                     (d.get("properties") or {}).get("exceededTransferLimit")
                                     or len(feats) == inp.batch_size):
                    break
                time.sleep(inp.delay_ms / 1000)
    except RuntimeError as e:
        if ins + act == 0:
            return MendozaCatastroOutput(ok=False, error=str(e))
        # Lo guardado sirve: re-correr completa sin duplicar (identidad por centroide).
        return MendozaCatastroOutput(ok=False, error=f"{e} (quedaron {ins} lotes guardados)",
                                     parcelas_insertadas=ins, parcelas_actualizadas=act)

    logger.info(f"MendozaCatastro completo: {ins} nuevos, {act} actualizados, {fuera} fuera")
    return MendozaCatastroOutput(ok=True, parcelas_insertadas=ins, parcelas_actualizadas=act,
                                 fuera_zona=fuera, fuente_usada=f"IDE Mendoza · {capa}")

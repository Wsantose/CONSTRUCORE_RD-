import json
import subprocess
import re
import unicodedata
import csv
from difflib import SequenceMatcher
from pathlib import Path
from collections import defaultdict

# --- RUTAS DE ARCHIVOS (ajusta si están en otra carpeta) ---
N4_INPUT = Path("resources_n4_2025.json")
INDEX_HTML = Path("index.html")

N4_OUTPUT = Path("resources_n4_2025_clean.json")
REPORTE_DUPLICADOS = Path("reporte_auditoria_n4.csv")
REPORTE_CRUCE = Path("cruce_v38m2_vs_n4.csv")
LIVE_TO_CSI_OUT = Path("live_to_csi_borrador.json")

# --- REGLAS DE LIMPIEZA ---
UNIT_MAP = {
    "u": "Ud", "ud": "Ud", "uds": "Ud", "unidad": "Ud", "un": "Ud",
    "m": "m", "mt": "m", "ml": "m", "mts": "m",
    "m2": "m2", "m²": "m2",
    "m3": "m3", "m³": "m3",
    "p2": "p2", "ft2": "p2", "pie2": "p2",
    "lb": "lb", "lbs": "lb",
    "qq": "qq", "gl": "gl", "gal": "gl",
    "nan": "", "none": "", "null": "",
}

TYPO_MAP = {
    r"\bParilla\b": "Parrilla",
    r"\bMezclasora\b": "Mezcladora",
    r"\bInstlacion\b": "Instalación",
    r"\bAplicacion\b": "Aplicación",
    r"\bInstalacion\b": "Instalación",
    r"\bColocacion\b": "Colocación",
    r"\bconfeccion\b": "Confección",
    r"\bOxido\b": "Óxido",
    r"\bTrafico\b": "Tráfico",
    r"\bAcrilica\b": "Acrílica",
    r"\bFria\b": "Fría",
    r"\bTuberias\b": "Tuberías",
    r"\bVentilacion\b": "Ventilación",
    r"\bTelefono\b": "Teléfono",
    r"\bPlastico\b": "Plástico",
    r"\bMetalico\b": "Metálico",
    r"\bLampara\b": "Lámpara",
    r"\bAsfaltica\b": "Asfáltica",
    r"\bELECTRICA\b": "ELÉCTRICA",
    r"\bHERRERIA\b": "HERRERÍA",
    r"\bLuminarias Redonda\b": "Luminaria Redonda",
    r"1er mano": "1ra Mano",
    r"1era\. Mano": "1ra Mano",
    r"2da\. Mano": "2da Mano",
    r"Ovalada\.h=": "Ovalada. h=",
    r"6'' x 6'": '6" x 6"',
    r"Peque\ue607": "Pequeña",
    r"Pa\u99ee": "Pañete",
}

ORIG_CAT_FIX = {
    "MANO DE OBRA.IMPERMEABILIZANTE": "MANO DE OBRA - IMPERMEABILIZANTE",
    "MANO DE OBRA. ELECTRICA": "MANO DE OBRA - ELÉCTRICA",
    "MANO DE OBRA. HERRERIA": "MANO DE OBRA - HERRERÍA",
}

# Reubicaciones CSI confirmadas (no sobrescribe claves existentes si colisionan)
CSI_REMAP = {
    "MO-22-11-00-08": ("Div. 10", "10-28-00", "Accesorios y mamparas de baño"),
    "MO-22-11-00-09": ("Div. 10", "10-28-00", "Accesorios y mamparas de baño"),
    "MO-22-41-00-08": ("Div. 12", "12-30-00", "Mobiliario y gabinetes"),
}


def limpiar_texto_mo(text: str, res_type: str) -> str:
    if not isinstance(text, str):
        return ""
    t = text.strip()
    # Quitar prefijos redundantes en MO
    if res_type == "MO":
        t = re.sub(r"^(M\.\s*O\.|Obra de mano\.|Mano\s+(de\s+)?Obra(\s+de|\.)?)\s*", "", t, flags=re.IGNORECASE)
    # Corregir typos y tildes
    for pattern, repl in TYPO_MAP.items():
        t = re.sub(pattern, repl, t)
    # Limpiar puntos y espacios dobles
    t = re.sub(r"\s+\.\s+", ". ", t)
    t = re.sub(r"\.\s*\.", ".", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    return t


def normalizar_unidad(u: str) -> str:
    if u is None:
        return ""
    key = str(u).strip().lower()
    return UNIT_MAP.get(key, str(u).strip())


def normalizar_clave_busqueda(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s).lower()).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def extraer_var_resources(html_path: Path) -> dict:
  """Extrae `var RESOURCES = {...};` de index.html usando Node.js (o limpieza JS->JSON de respaldo)."""
  html = html_path.read_text(encoding="utf-8", errors="replace")
  m = re.search(r"var\s+RESOURCES\s*=\s*(\{.*?\});", html, flags=re.DOTALL)
  if not m:
    raise ValueError("No se encontró `var RESOURCES = {...};` en index.html")
  raw = m.group(1)

  # Opción 1: Parseo exacto con Node.js (maneja comillas simples, comentarios y comas finales)
  try:
    proc = subprocess.run(
        [
            "node",
            "-e",
            (
                "const fs = require('fs'); const code = fs.readFileSync(0,"
                " 'utf8'); const obj = eval('(' + code + ')');"
                " console.log(JSON.stringify(obj));"
            ),
        ],
        input=raw,
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout)
  except (FileNotFoundError, subprocess.CalledProcessError):
    pass

  # Opción 2: Respaldo en Python si no hay Node.js instalado
  cleaned = re.sub(r"//.*?$", "", raw, flags=re.MULTILINE)
  cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.DOTALL)
  cleaned = re.sub(r"'([^'\\]*(?:\\.[^'\\]*)*)'", r'"\1"', cleaned)
  cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
  cleaned = re.sub(r"([{,]\s*)([A-Za-z0-9_\-]+)\s*:", r'\1"\2":', cleaned)
  return json.loads(cleaned)



def main():
    # 1. Cargar y limpiar N4
    data = json.loads(N4_INPUT.read_text(encoding="utf-8", errors="replace"))
    clean_n4 = {}
    orig_code_map = defaultdict(list)
    auditoria_rows = []

    for code, item in data.items():
        new_item = dict(item)
        res_type = new_item.get("type", "")
        raw_unit = new_item.get("unit", "")
        norm_unit = normalizar_unidad(raw_unit)

        new_item["name"] = limpiar_texto_mo(new_item.get("name", ""), res_type)
        new_item["unit"] = norm_unit

        orig_cat = new_item.get("orig_cat", "")
        if orig_cat in ORIG_CAT_FIX:
            new_item["orig_cat"] = ORIG_CAT_FIX[orig_cat]

        if code in CSI_REMAP:
            div, sec, lbl = CSI_REMAP[code]
            new_item["csi_div_suggested"] = div
            new_item["csi_section_suggested"] = sec
            new_item["csi_label_suggested"] = lbl

        orig_code = str(new_item.get("orig_code", "")).strip()
        if orig_code:
            orig_code_map[orig_code].append(code)

        if norm_unit == "":
            auditoria_rows.append([code, "UNIDAD_NAN_O_VACIA", raw_unit, new_item["name"]])

        clean_n4[code] = new_item

    for oc, codes in orig_code_map.items():
        if len(codes) > 1:
            auditoria_rows.append([", ".join(codes), "ORIG_CODE_DUPLICADO", oc, ""])

    N4_OUTPUT.write_text(json.dumps(clean_n4, ensure_ascii=False, indent=2), encoding="utf-8")

    with REPORTE_DUPLICADOS.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["codigo_n4", "tipo_alerta", "valor_original", "nombre"])
        w.writerows(auditoria_rows)

    print(f"N4 limpio guardado en: {N4_OUTPUT} ({len(clean_n4)} registros)")
    print(f"Alertas de auditoría: {len(auditoria_rows)} -> {REPORTE_DUPLICADOS}")

    # 2. Cruce con var RESOURCES (V38m2)
    if not INDEX_HTML.exists():
        print(f"Aviso: No se encontró {INDEX_HTML} en esta carpeta; se omitió el cruce.")
        return

    live_res = extraer_var_resources(INDEX_HTML)
    n4_index = [
        (code, info.get("type", ""), info.get("name", ""), info.get("unit", ""),
         normalizar_clave_busqueda(info.get("name", "")))
        for code, info in clean_n4.items()
    ]

    cruce_rows = []
    live_to_csi = {}

    for live_code, linfo in live_res.items():
        ltype = linfo.get("type", "")
        lname = linfo.get("name", "")
        lunit = normalizar_unidad(linfo.get("unit", ""))
        lkey = normalizar_clave_busqueda(lname)

        best_code, best_name, best_unit, best_score = "", "", "", 0.0
        for code, rtype, rname, runit, rkey in n4_index:
            if rtype != ltype:
                continue
            score = SequenceMatcher(None, lkey, rkey).ratio()
            if score > best_score:
                best_code, best_name, best_unit, best_score = code, rname, runit, score

        if best_score >= 0.85:
            estado = "MATCH_EXACTO_O_ALTO"
            live_to_csi[live_code] = best_code
        elif best_score >= 0.60:
            estado = "REVISAR_PARCIAL"
        else:
            estado = "FALTANTE_CREAR_NUEVO_CSI"

        alerta_unidad = "OK" if (not best_unit or lunit == best_unit) else f"DIF_UNIDAD ({lunit} vs {best_unit})"
        cruce_rows.append([
            live_code, ltype, lname, lunit,
            estado, round(best_score, 3), best_code, best_name, best_unit, alerta_unidad
        ])

    with REPORTE_CRUCE.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([
            "live_code", "tipo", "live_name", "live_unit",
            "estado_cruce", "similitud", "n4_code_sugerido", "n4_name", "n4_unit", "alerta_unidad"
        ])
        w.writerows(cruce_rows)

    LIVE_TO_CSI_OUT.write_text(json.dumps(live_to_csi, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Cruce V38m2 completado ({len(live_res)} recursos) -> {REPORTE_CRUCE}")
    print(f"Borrador LIVE_TO_CSI ({len(live_to_csi)} matches altos) -> {LIVE_TO_CSI_OUT}")


if __name__ == "__main__":
    main()

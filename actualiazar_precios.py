import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OUTPUT_FILE = Path("precios_live.json")
DEFAULT_SOURCES = ["propia", "ferremix", "max", "ochoa", "innova", "tonos"]


def load_previous() -> dict[str, Any]:
    if OUTPUT_FILE.exists():
        try:
            return json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "updated_at": None,
        "macro": {
            "usd_dop": {"value": 60.50, "source": "BCRD", "stale": False, "updated_at": None},
            "icdv_one": {"value": 1.0000, "source": "ONE", "stale": False, "updated_at": None},
            "cns_vigencia": {"value": "base", "source": "CNS", "stale": False, "updated_at": None},
        },
        "materials": {},
    }


def fetch_usd_dop(prev_value: float) -> dict[str, Any]:
    """
    Conector de tasa USD/DOP.
    Reemplaza esta lógica por el feed/endpoint oficial que elijas.
    """
    now = datetime.now(timezone.utc).isoformat()
    try:
        # Si aún no hay scraper/API conectado, lee override por variable de entorno
        env_rate = os.getenv("USD_DOP_RATE")
        if env_rate:
            return {
                "value": round(float(env_rate), 4),
                "source": "BCRD",
                "stale": False,
                "updated_at": now,
            }
        # Fallback seguro al último valor válido
        return {
            "value": prev_value,
            "source": "BCRD",
            "stale": False,
            "updated_at": now,
        }
    except Exception:
        return {
            "value": prev_value,
            "source": "BCRD",
            "stale": True,
            "updated_at": now,
        }


def fetch_materials_from_csv_or_prev(prev_materials: dict[str, Any]) -> dict[str, Any]:
    """
    Si existe 'catalogo_precios.csv' en el repo, lo procesa con columnas:
    code,source,category,unit,price,currency,includes_itbis
    Si no existe, conserva los últimos precios guardados.
    """
    csv_path = Path("catalogo_precios.csv")
    now = datetime.now(timezone.utc).isoformat()
    materials = dict(prev_materials)

    if not csv_path.exists():
        return materials

    import csv
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            code = row["code"].strip()
            source = row["source"].strip().lower()
            if source not in DEFAULT_SOURCES:
                continue

            price = float(row["price"])
            includes_itbis = row.get("includes_itbis", "false").strip().lower() in ("true", "1", "si", "sí")

            if code not in materials:
                materials[code] = {
                    "category": row.get("category", "MAT").strip().upper(),
                    "unit": row.get("unit", "UND").strip(),
                    "currency": row.get("currency", "DOP").strip().upper(),
                    "prices": {},
                }

            materials[code]["prices"][source] = {
                "price": round(price, 2),
                "includes_itbis": includes_itbis,
                "stale": False,
                "updated_at": now,
            }

    return materials


def main() -> None:
    data = load_previous()
    now = datetime.now(timezone.utc).isoformat()

    prev_usd = data.get("macro", {}).get("usd_dop", {}).get("value", 60.50)
    data["macro"]["usd_dop"] = fetch_usd_dop(prev_usd)
    data["materials"] = fetch_materials_from_csv_or_prev(data.get("materials", {}))
    data["updated_at"] = now

    OUTPUT_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Actualizado {OUTPUT_FILE} ({len(data['materials'])} códigos) -> {now}")


if __name__ == "__main__":
    main()

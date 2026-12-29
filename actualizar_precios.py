import csv
import json
import os
import re
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OUTPUT_FILE = Path("precios_live.json")
FX_API_URL = "https://open.er-api.com/v6/latest/USD"
RESERVED_MATERIAL_KEYS = {"category", "unit", "currency", "prices"}


def fetch_price_from_url(url: str) -> float | None:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; ConstrucoreBot/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        html = resp.read().decode("utf-8", errors="ignore")

    for block in re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html,
        re.S | re.I,
    ):
        try:
            obj = json.loads(block.strip())
            items = obj if isinstance(obj, list) else [obj]
            for it in items:
                offers = it.get("offers")
                if isinstance(offers, dict) and offers.get("price"):
                    return float(str(offers["price"]).replace(",", ""))
        except Exception:
            pass

    m = re.search(
        r'property=["\']product:price:amount["\']\s+content=["\']([\d.,]+)["\']',
        html,
        re.I,
    )
    if m:
        return float(m.group(1).replace(",", ""))

    return None


def _ensure_material_entry(
    materials: dict[str, Any],
    code: str,
    category: str = "MAT",
    unit: str = "UND",
    currency: str = "DOP",
) -> dict[str, Any]:
    if code not in materials or not isinstance(materials[code], dict):
        materials[code] = {
            "category": category,
            "unit": unit,
            "currency": currency,
            "prices": {},
        }
    else:
        materials[code].setdefault("category", category)
        materials[code].setdefault("unit", unit)
        materials[code].setdefault("currency", currency)
        materials[code].setdefault("prices", {})
    return materials[code]


def normalize_legacy_material_keys(materials: dict[str, Any], fallback_ts: str | None) -> int:
    """Migra cualquier clave de suplidor suelta fuera de `prices` al esquema unificado."""
    migrated = 0
    for code, entry in list(materials.items()):
        if not isinstance(entry, dict):
            continue
        prices = entry.setdefault("prices", {})
        stray_keys = [k for k in list(entry.keys()) if k not in RESERVED_MATERIAL_KEYS]
        for sk in stray_keys:
            val = entry.pop(sk)
            source = sk.strip().lower()
            if not source:
                continue
            if isinstance(val, (int, float)):
                prices[source] = {
                    "price": round(float(val), 2),
                    "origin": "web",
                    "includes_itbis": False,
                    "stale": False,
                    "updated_at": fallback_ts,
                }
                migrated += 1
            elif isinstance(val, dict) and "price" in val:
                prices[source] = {
                    "price": round(float(val["price"]), 2),
                    "origin": val.get("origin", "web"),
                    "includes_itbis": bool(val.get("includes_itbis", False)),
                    "stale": bool(val.get("stale", False)),
                    "updated_at": val.get("updated_at", fallback_ts),
                }
                migrated += 1
    return migrated


def apply_web_prices(data: dict[str, Any], csv_path: str = "urls_suplidores.csv") -> None:
    """Consulta URLs de cualquier suplidor real y guarda precios sin ITBIS en materials[code]["prices"][source]."""
    now = datetime.now(timezone.utc).isoformat()
    materials = data.setdefault("materials", {})

    try:
        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                code = row["code"].strip()
                source = row["source"].strip().lower()
                url = row["url"].strip()
                if not code or not source or not url:
                    continue

                includes_itbis = row.get("includes_itbis", "true").strip().lower() in ("true", "1", "si", "sí")
                factor = float(row.get("factor_conversion", "1") or 1)

                try:
                    raw = fetch_price_from_url(url)
                    if raw is not None:
                        price = (raw / 1.18 if includes_itbis else raw) * factor
                        entry = _ensure_material_entry(
                            materials,
                            code,
                            category=row.get("category", "MAT").strip().upper() or "MAT",
                            unit=row.get("unit", "UND").strip() or "UND",
                            currency=row.get("currency", "DOP").strip().upper() or "DOP",
                        )
                        entry["prices"][source] = {
                            "price": round(price, 2),
                            "origin": "web",
                            "includes_itbis": False,
                            "stale": False,
                            "updated_at": now,
                        }
                        print(f"[WEB OK] {code} ({source}): {round(price, 2)}")
                    else:
                        print(f"[WEB SIN PRECIO] {code} ({source}) -> se mantiene respaldo CSV")
                except Exception as e:
                    print(f"[WEB ERROR] {code} ({source}): {e} -> se mantiene respaldo CSV")
                time.sleep(2)
    except FileNotFoundError:
        print(f"Aviso: no se encontró {csv_path}; se omite actualización web.")


def load_previous() -> dict[str, Any]:
    if OUTPUT_FILE.exists():
        try:
            return json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "updated_at": None,
        "macro": {
            "usd_dop": {"value": 60.50, "source": "BCRD/ER-API", "stale": False, "updated_at": None},
            "icdv_one": {"value": 1.0000, "source": "ONE", "stale": False, "updated_at": None},
            "cns_vigencia": {"value": "base", "source": "CNS", "stale": False, "updated_at": None},
        },
        "materials": {},
    }


def fetch_usd_dop(prev_value: float) -> dict[str, Any]:
    """
    Obtiene la tasa USD/DOP desde una API pública (open.er-api.com).
    Permite override manual mediante la variable de entorno USD_DOP_RATE.
    Si la consulta falla, conserva el último valor válido y marca stale=True.
    """
    now = datetime.now(timezone.utc).isoformat()
    env_rate = os.getenv("USD_DOP_RATE")
    if env_rate:
        try:
            return {
                "value": round(float(env_rate), 4),
                "source": "OVERRIDE",
                "stale": False,
                "updated_at": now,
            }
        except ValueError:
            pass

    try:
        req = urllib.request.Request(
            FX_API_URL,
            headers={"User-Agent": "ConstrucoreRD-Bot/1.0"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        dop_rate = payload.get("rates", {}).get("DOP")
        if dop_rate is not None:
            return {
                "value": round(float(dop_rate), 4),
                "source": "open.er-api.com",
                "stale": False,
                "updated_at": now,
            }
    except Exception as exc:
        print(f"Aviso: no se pudo consultar USD/DOP ({exc}). Se mantiene {prev_value}.")

    return {
        "value": prev_value,
        "source": "open.er-api.com",
        "stale": True,
        "updated_at": now,
    }


def fetch_materials_from_csv_or_prev(prev_materials: dict[str, Any]) -> dict[str, Any]:
    """
    Si existe 'catalogo_precios.csv' en el repo, lo procesa con columnas:
    code,source,category,unit,price,currency,includes_itbis
    Acepta cualquier suplidor real (sin lista fija DEFAULT_SOURCES).
    """
    csv_path = Path("catalogo_precios.csv")
    now = datetime.now(timezone.utc).isoformat()
    materials = dict(prev_materials)

    if not csv_path.exists():
        return materials

    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            code = row["code"].strip()
            source = row["source"].strip().lower()
            if not code or not source:
                continue

            price = float(row["price"])
            includes_itbis = row.get("includes_itbis", "false").strip().lower() in ("true", "1", "si", "sí")

            entry = _ensure_material_entry(
                materials,
                code,
                category=row.get("category", "MAT").strip().upper() or "MAT",
                unit=row.get("unit", "UND").strip() or "UND",
                currency=row.get("currency", "DOP").strip().upper() or "DOP",
            )
            entry["prices"][source] = {
                "price": round(price, 2),
                "origin": "csv",
                "includes_itbis": includes_itbis,
                "stale": False,
                "updated_at": now,
            }

    return materials


def fetch_icdv_one(prev_icdv: dict[str, Any]) -> dict[str, Any]:
    """
    Actualiza el factor ICDV ONE.
    Permite definirlo mediante la variable de entorno ICDV_ONE_VALUE
    (o calculando ICDV_ACTUAL / ICDV_BASE si ambas variables existen).
    Si no hay override, conserva el último valor válido.
    """
    now = datetime.now(timezone.utc).isoformat()

    env_val = os.getenv("ICDV_ONE_VALUE")
    if env_val:
        try:
            return {
                "value": round(float(env_val), 4),
                "source": "ONE-OVERRIDE",
                "stale": False,
                "updated_at": now,
            }
        except ValueError:
            pass

    env_base = os.getenv("ICDV_BASE")
    env_actual = os.getenv("ICDV_ACTUAL")
    if env_base and env_actual:
        try:
            base = float(env_base)
            actual = float(env_actual)
            if base > 0:
                return {
                    "value": round(actual / base, 4),
                    "source": "ONE-CALC",
                    "stale": False,
                    "updated_at": now,
                }
        except ValueError:
            pass

    return {
        "value": prev_icdv.get("value", 1.0000),
        "source": prev_icdv.get("source", "ONE"),
        "stale": False,
        "updated_at": prev_icdv.get("updated_at"),
    }


def main() -> None:
    data = load_previous()
    now = datetime.now(timezone.utc).isoformat()

    prev_usd = data.get("macro", {}).get("usd_dop", {}).get("value", 60.50)
    prev_icdv = data.get("macro", {}).get("icdv_one", {"value": 1.0000, "source": "ONE", "updated_at": None})
    data["macro"]["icdv_one"] = fetch_icdv_one(prev_icdv)
    data["macro"]["usd_dop"] = fetch_usd_dop(prev_usd)
    data["materials"] = fetch_materials_from_csv_or_prev(data.get("materials", {}))
    migrated = normalize_legacy_material_keys(data["materials"], data.get("updated_at"))
    if migrated:
        print(f"Migradas {migrated} claves heredadas de suplidores hacia materials[code]['prices'].")
    data["updated_at"] = now
    apply_web_prices(data)

    OUTPUT_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"Actualizado {OUTPUT_FILE} | USD/DOP={data['macro']['usd_dop']['value']} "
        f"| ICDV={data['macro']['icdv_one']['value']} "
        f"| Materiales={len(data['materials'])} -> {now}"
    )


if __name__ == "__main__":
    main()

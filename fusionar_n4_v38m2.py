import json
from pathlib import Path

BASE_FILE = Path("resources_n4_2025_clean.json")
NEW_FILE = Path("nuevos_codigos_v38m2_para_n4.json")

with BASE_FILE.open("r", encoding="utf-8") as f:
    n4 = json.load(f)

with NEW_FILE.open("r", encoding="utf-8") as f:
    nuevos = json.load(f)

# 1. Verificar 0 colisiones antes de fusionar
colisiones = sorted(set(n4.keys()).intersection(set(nuevos.keys())))
if colisiones:
    raise ValueError(f"Colisiones detectadas, abortando fusión: {colisiones}")

# 2. Corregir unidad 'nan' en MAT-26-05-00-085
if "MAT-26-05-00-085" in n4:
    if str(n4["MAT-26-05-00-085"].get("unit", "")).strip().lower() in ("nan", ""):
        n4["MAT-26-05-00-085"]["unit"] = "Ud"
        print('Corregida unidad de MAT-26-05-00-085 -> "Ud"')

# 3. Fusionar los 46 nuevos registros
total_antes = len(n4)
n4.update(nuevos)
total_despues = len(n4)

# 4. Guardar manteniendo codificación UTF-8 limpia
with BASE_FILE.open("w", encoding="utf-8") as f:
    json.dump(n4, f, ensure_ascii=False, indent=2)

print(f"Fusión completada: {total_antes} -> {total_despues} registros (+{len(nuevos)} nuevos).")

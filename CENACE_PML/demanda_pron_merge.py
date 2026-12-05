#!/usr/bin/env python3
"""Une los CSV de "Demanda Pronosticada del MDA por Balance" (CENACE) en un solo archivo.

Cada CSV es un día de operación; la fecha va en el nombre, no dentro de la tabla:
  Dem Pron Balance SEN MDA Dia de Operacion 2022-01-01 v2021 12 31_23 00 01.csv
                                            ^^^^^^^^^^   ^^^^^^^^^^^^^^^^^^^
                                            día          versión (cuándo se generó)

Si un día tiene varias versiones, se usa la más reciente generada ANTES del día de operación
(es la que existía cuando se hizo el pronóstico). Si no hay ninguna anterior, se usa la más
reciente y se avisa cuántos días fueron.

Uso (desde la raíz del proyecto):
  python demanda_pron_merge.py                 # busca data/MDA Demanda o CENACE_PML/data/MDA Demanda
  python demanda_pron_merge.py "ruta/a/data"   # o indica la carpeta data
Resultado: <data>/demanda_pron_mda.csv  (columnas: timestamp, fecha, hora, sistema, area, dem_pron_mwh)
"""
import io
import re
import sys
import zipfile
from pathlib import Path

import pandas as pd

# ----------------------------- CONFIGURACIÓN ------------------------------
CARPETA_ENTRADA = "MDA Demanda"        # subcarpeta de data/ con el ZIP (o los CSV)
SALIDA_NOMBRE = "demanda_pron_mda.csv"
INICIO, FIN = "2022-01-01", "2026-10-31"
# --------------------------------------------------------------------------

RE_DIA = re.compile(r"Operaci.n\s+(\d{4})-(\d{2})-(\d{2})", re.I)
RE_FECHA = re.compile(r"(\d{4})-(\d{2})-(\d{2})")        # respaldo: primera fecha AAAA-MM-DD del nombre
RE_VERSION = re.compile(r"v(\d{4}) (\d{2}) (\d{2})_(\d{2}) (\d{2}) (\d{2})")


def sin_acentos(s):
    s = str(s).strip().lower()
    for a, b in zip("áéíóúñ", "aeioun"):
        s = s.replace(a, b)
    return s


def localizar_data():
    if len(sys.argv) > 1:
        return Path(sys.argv[1]).expanduser().resolve()
    aqui = Path(__file__).resolve().parent
    for cand in (aqui / "data", aqui / "CENACE_PML" / "data", aqui.parent / "data",
                 aqui.parent / "CENACE_PML" / "data"):
        if (cand / CARPETA_ENTRADA).exists():
            return cand
    sys.exit(f"No encontré la carpeta '{CARPETA_ENTRADA}' dentro de data/ ni de CENACE_PML/data/.\n"
             f"Indica la carpeta data como argumento: python {Path(__file__).name} \"ruta/a/data\"")


def archivos(entrada):
    """Devuelve (nombre, bytes) de cada CSV, ya sea suelto o dentro de un ZIP."""
    for p in sorted(entrada.rglob("*")):
        if p.suffix.lower() == ".zip":
            with zipfile.ZipFile(p) as z:
                n_csv = sum(i.filename.lower().endswith(".csv") for i in z.infolist())
                print(f"ZIP {p.name}: {n_csv:,} CSV dentro")
                for info in z.infolist():
                    nombre = Path(info.filename).name
                    if info.filename.lower().endswith(".csv") and not nombre.startswith("._"):
                        yield nombre, z.read(info)
        elif p.suffix.lower() == ".csv" and not p.name.startswith("._"):
            yield p.name, p.read_bytes()


def leer(datos):
    """Lee un CSV con 7 filas de título arriba y el encabezado: Sistema, Area, Hora, Pronostico (MWh)."""
    if datos[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in datos[:200]:
        codificaciones = ("utf-16", "utf-8-sig", "latin-1")        # algunos reportes vienen en UTF-16
    else:
        codificaciones = ("utf-8-sig", "latin-1")
    for enc in codificaciones:
        try:
            lineas = datos.decode(enc).splitlines()
            break
        except UnicodeError:
            continue
    def es_encabezado(l):
        t = sin_acentos(l).replace('"', "").replace("'", "")
        return ("sistema" in t and "area" in t and "hora" in t
                and max(t.count(","), t.count(";"), t.count("\t")) >= 3)

    ini = next((i for i, l in enumerate(lineas) if es_encabezado(l)), None)
    if ini is None:
        vista = " | ".join(l[:60] for l in lineas[:10])
        raise ValueError(f"no se encontró el encabezado. Primeras líneas: {vista}")
    sep = max((",", ";", "\t"), key=lineas[ini].count)
    d = pd.read_csv(io.StringIO("\n".join(lineas[ini:])), sep=sep, skipinitialspace=True,
                    quotechar='"')
    d.columns = [sin_acentos(c) for c in d.columns]
    col_val = next((c for c in d.columns if c.startswith("pronostico")), None)
    if col_val is None:
        raise ValueError(f"no hay columna 'Pronostico'; columnas: {list(d.columns)}")
    d = d.rename(columns={col_val: "dem_pron_mwh"})
    v = d["dem_pron_mwh"].astype(str).str.strip()
    v = v.str.replace(",", ".", regex=False) if sep == ";" else v.str.replace(",", "", regex=False)
    d["dem_pron_mwh"] = pd.to_numeric(v, errors="coerce")
    d["hora"] = pd.to_numeric(d["hora"], errors="coerce")
    for c in ("sistema", "area"):
        d[c] = d[c].astype(str).str.strip()
    return d.dropna(subset=["hora"])[["sistema", "area", "hora", "dem_pron_mwh"]]


def main():
    data = localizar_data()
    entrada = data / CARPETA_ENTRADA
    salida = data / SALIDA_NOMBRE
    if not entrada.exists():
        sys.exit(f"No existe {entrada}")
    print(f"Leyendo de: {entrada}")

    frames, sin_fecha, con_error, registro = [], [], [], []
    for nombre, datos in archivos(entrada):
        m = RE_DIA.search(nombre) or RE_FECHA.search(nombre)
        if not m:
            sin_fecha.append(nombre)
            registro.append((nombre, None, "sin fecha en el nombre", ""))
            continue
        fecha = pd.Timestamp(int(m[1]), int(m[2]), int(m[3]))
        if not (pd.Timestamp(INICIO) <= fecha <= pd.Timestamp(FIN)):
            registro.append((nombre, fecha, "fuera de rango", ""))
            continue
        v = RE_VERSION.search(nombre)
        version = pd.Timestamp(*(int(x) for x in v.groups())) if v else pd.NaT
        try:
            d = leer(datos)
        except Exception as e:
            con_error.append((nombre, str(e)))
            registro.append((nombre, fecha, "error de lectura", str(e)))
            continue
        if d.empty:
            registro.append((nombre, fecha, "sin filas", ""))
            continue
        d["fecha"], d["version"] = fecha, version
        frames.append(d)
        registro.append((nombre, fecha, "leído", f"{len(d)} filas"))

    # --- diagnóstico de archivos (se guarda un log completo para revisarlo) ---
    log = pd.DataFrame(registro, columns=["archivo", "fecha", "estado", "detalle"])
    log.to_csv(data / "demanda_pron_log.csv", index=False, encoding="utf-8-sig")
    print(f"\nArchivos CSV encontrados: {len(log):,}")
    print(log["estado"].value_counts().to_string())
    for est in ("sin fecha en el nombre", "error de lectura", "sin filas"):
        ej = log[log["estado"] == est].head(3)
        for _, r in ej.iterrows():
            print(f"  [{est}] {r['archivo']}  {r['detalle']}")
    leidos = log[log["estado"] == "leído"]
    if len(leidos):
        por_mes = leidos.groupby(leidos["fecha"].dt.to_period("M")).size()
        esperado = pd.Series(por_mes.index.days_in_month, index=por_mes.index)
        incompletos = por_mes[por_mes < esperado]
        print(f"Meses con archivos leídos: {len(por_mes)}; incompletos: {len(incompletos)}")
        if len(incompletos):
            print(incompletos.head(12).to_string())

    if not frames:
        sys.exit("No encontré CSV válidos en el rango de fechas.")
    print(f"{len(frames):,} archivos leídos.")
    if sin_fecha:
        print(f"AVISO: {len(sin_fecha)} archivos sin fecha reconocible, ignorados. Ej.: {sin_fecha[:2]}")
    if con_error:
        print(f"AVISO: {len(con_error)} archivos no se pudieron leer. Ej.: {con_error[:2]}")

    df = pd.concat(frames, ignore_index=True)

    # ---- una versión por día: la última generada antes del día de operación ----
    v_dia = df.groupby("fecha")["version"].agg(["min", "max", "nunique"])
    multiples = int((v_dia["nunique"] > 1).sum())
    df["_antes"] = (df["version"] <= df["fecha"]).fillna(False)
    df = df.sort_values(["_antes", "version"], na_position="first")
    clave = ["fecha", "sistema", "area", "hora"]
    antes = len(df)
    df = df.drop_duplicates(clave, keep="last")
    usadas_tarde = df.loc[~df["_antes"], "fecha"].nunique()
    print(f"Días con más de una versión: {multiples}. Filas descartadas por versiones: {antes - len(df):,}")
    if usadas_tarde:
        print(f"AVISO: {usadas_tarde} días solo tienen versiones generadas el mismo día o después de la operación.")

    extra = df["hora"] > 24            # hora 25: cambio de horario (30-oct-2022)
    if extra.any():
        print(f"AVISO: {int(extra.sum())} filas con hora 25 descartadas (cambio de horario); "
              "filtra también los precios con hora <= 24.")
        df = df[~extra]

    df["timestamp"] = df["fecha"] + pd.to_timedelta(df["hora"] - 1, unit="h")
    df = (df[["timestamp", "fecha", "hora", "sistema", "area", "dem_pron_mwh"]]
          .sort_values(["sistema", "area", "timestamp"]).reset_index(drop=True))
    df.to_csv(salida, index=False)
    print(f"{len(df):,} filas -> {salida}")

    # ------------------------------ revisión -------------------------------
    print(f"\nRango: {df['fecha'].min():%Y-%m-%d} a {df['fecha'].max():%Y-%m-%d}")
    print("Áreas por sistema:")
    for s, g in df.groupby("sistema"):
        print(f"  {s}: {sorted(g['area'].unique())}")
    dias = pd.date_range(INICIO, FIN, freq="D")
    faltan = dias.difference(df["fecha"].unique())
    print(f"Días sin archivo entre {INICIO} y {FIN}: {len(faltan)}"
          + (f"  (ej.: {[f'{d:%Y-%m-%d}' for d in faltan[:5]]})" if len(faltan) else ""))
    horas = df.groupby(["sistema", "area", "fecha"]).size()
    raros = horas[horas != 24]
    print(f"Días-área con número de horas distinto de 24: {len(raros)}")
    if len(raros):
        print(raros.head(5).to_string())
    print(f"Valores vacíos en dem_pron_mwh: {int(df['dem_pron_mwh'].isna().sum())}")
    print(f"Mínimo / máximo: {df['dem_pron_mwh'].min():,.0f} / {df['dem_pron_mwh'].max():,.0f} MWh")


if __name__ == "__main__":
    main()

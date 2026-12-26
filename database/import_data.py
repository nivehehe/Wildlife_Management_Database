import os
from pathlib import Path

import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv


# =====================================================
# 1. CONFIGURATION
# =====================================================

PROJECT_DIR = Path(__file__).resolve().parents[1]

CSV_PATH = PROJECT_DIR / "data" / "environmental_context_2014_complete.csv"

load_dotenv(PROJECT_DIR / ".env")

DB_CONFIG = {
    "host": os.getenv("DB_HOST"),
    "port": os.getenv("DB_PORT"),
    "database": os.getenv("DB_NAME"),
    "user": os.getenv("DB_USER"),
    "password": os.getenv("DB_PASSWORD")
}


# =====================================================
# 2. SPECIES INFORMATION
# =====================================================

SPECIES_INFO = [
    (
        "White Stork",
        "Ciconia ciconia",
        "909029803"
    ),
    (
        "Lesser Black-backed Gull",
        "Larus fuscus",
        "L909887"
    ),
    (
        "Western Marsh Harrier",
        "Circus aeruginosus",
        "L143451"
    )
]


# =====================================================
# 3. EXPECTED CSV COLUMNS
# =====================================================

EXPECTED_COLUMNS = [
    "species",
    "date",
    "location_lat",
    "location_long",
    "observation_count",
    "precipitation_mm",
    "NDVI",
    "EVI",
    "sampling_method",
    "sampling_radius_m",
    "valid_pixel_count",
    "modis_composite_date",
    "u10_ms",
    "v10_ms",
    "wind_speed_ms",
    "temperature_c",
    "era5_grid_lat",
    "era5_grid_long",
    "era5_grid_distance_km"
]


# =====================================================
# 4. READ AND VALIDATE CSV
# =====================================================

print("\nReading wildlife migration dataset...")

if not CSV_PATH.exists():
    raise FileNotFoundError(
        f"Dataset not found: {CSV_PATH}"
    )

df = pd.read_csv(CSV_PATH)

print("Dataset loaded:", df.shape)

if list(df.columns) != EXPECTED_COLUMNS:
    raise ValueError(
        "CSV columns do not match the expected schema."
    )

if len(df) != 1082:
    raise ValueError(
        f"Expected 1082 records, found {len(df)}."
    )

if df.isna().sum()["NDVI"] != 106:
    raise ValueError("Unexpected NDVI missing-value count.")

if df.isna().sum()["EVI"] != 106:
    raise ValueError("Unexpected EVI missing-value count.")

if df.duplicated(["species", "date"]).any():
    raise ValueError("Duplicate species-date records found.")

if set(df["species"].unique()) != {
    item[0] for item in SPECIES_INFO
}:
    raise ValueError("Unexpected species found in CSV.")

print("CSV validation successful!")


# =====================================================
# 5. PREPARE DATA
# =====================================================

# Match PostgreSQL column names.
df = df.rename(
    columns={
        "NDVI": "ndvi",
        "EVI": "evi"
    }
)

# Convert dates into Python date objects.
df["date"] = pd.to_datetime(
    df["date"]
).dt.date

df["modis_composite_date"] = pd.to_datetime(
    df["modis_composite_date"]
).dt.date

# Preserve missing values as None.
df = df.astype(object).where(
    pd.notna(df),
    None
)

columns = [
    "species",
    "date",
    "location_lat",
    "location_long",
    "observation_count",
    "precipitation_mm",
    "ndvi",
    "evi",
    "sampling_method",
    "sampling_radius_m",
    "valid_pixel_count",
    "modis_composite_date",
    "u10_ms",
    "v10_ms",
    "wind_speed_ms",
    "temperature_c",
    "era5_grid_lat",
    "era5_grid_long",
    "era5_grid_distance_km"
]

records = []

for row in df[columns].itertuples(
    index=False,
    name=None
):
    clean_row = []

    for value in row:
        if value is None:
            clean_row.append(None)
        elif hasattr(value, "item"):
            clean_row.append(value.item())
        else:
            clean_row.append(value)

    records.append(tuple(clean_row))


# =====================================================
# 6. CONNECT TO POSTGRESQL
# =====================================================

print("\nConnecting to PostgreSQL...")

connection = psycopg2.connect(**DB_CONFIG)

try:

    cursor = connection.cursor()

    # Prevent accidental duplicate imports.
    cursor.execute("""
        SELECT
            (SELECT COUNT(*)
             FROM raw_environmental_context_2014),
            (SELECT COUNT(*)
             FROM migration_observations)
    """)

    raw_count, observation_count = cursor.fetchone()

    if raw_count != 0 or observation_count != 0:
        raise RuntimeError(
            "Database already contains imported records. "
            "Stopping to prevent duplicate imports."
        )


    # =================================================
    # 7. IMPORT INTO RAW STAGING TABLE
    # =================================================

    print("\nImporting records into staging table...")

    insert_raw_query = """
        INSERT INTO raw_environmental_context_2014 (
            species,
            date,
            location_lat,
            location_long,
            observation_count,
            precipitation_mm,
            ndvi,
            evi,
            sampling_method,
            sampling_radius_m,
            valid_pixel_count,
            modis_composite_date,
            u10_ms,
            v10_ms,
            wind_speed_ms,
            temperature_c,
            era5_grid_lat,
            era5_grid_long,
            era5_grid_distance_km
        )
        VALUES %s
    """

    execute_values(
        cursor,
        insert_raw_query,
        records,
        page_size=500
    )

    print("Staging import successful!")


    # =================================================
    # 8. INSERT SPECIES INFORMATION
    # =================================================

    print("\nInserting species information...")

    cursor.executemany("""
        INSERT INTO species (
            common_name,
            scientific_name,
            tracking_individual_id
        )
        VALUES (%s, %s, %s)
        ON CONFLICT (common_name)
        DO UPDATE SET
            scientific_name = EXCLUDED.scientific_name,
            tracking_individual_id =
                EXCLUDED.tracking_individual_id
    """, SPECIES_INFO)

    print("Species information inserted!")


    # =================================================
    # 9. POPULATE MAIN MIGRATION TABLE
    # =================================================

    print("\nPopulating migration observations...")

    cursor.execute("""
        INSERT INTO migration_observations (

            species_id,
            observation_date,

            location_lat,
            location_long,

            observation_count,

            precipitation_mm,
            ndvi,
            evi,

            sampling_method,
            sampling_radius_m,
            valid_pixel_count,

            modis_composite_date,

            u10_ms,
            v10_ms,
            wind_speed_ms,

            temperature_c,

            era5_grid_lat,
            era5_grid_long,
            era5_grid_distance_km,

            location
        )

        SELECT

            s.species_id,
            r.date,

            r.location_lat,
            r.location_long,

            r.observation_count,

            r.precipitation_mm,
            r.ndvi,
            r.evi,

            r.sampling_method,
            r.sampling_radius_m,
            r.valid_pixel_count,

            r.modis_composite_date,

            r.u10_ms,
            r.v10_ms,
            r.wind_speed_ms,

            r.temperature_c,

            r.era5_grid_lat,
            r.era5_grid_long,
            r.era5_grid_distance_km,

            ST_SetSRID(
                ST_MakePoint(
                    r.location_long,
                    r.location_lat
                ),
                4326
            )

        FROM raw_environmental_context_2014 r

        JOIN species s
            ON r.species = s.common_name
    """)

    print("Migration observations populated!")


    # =================================================
    # 10. DATABASE VALIDATION
    # =================================================

    print("\nValidating imported database...")

    cursor.execute("""
        SELECT COUNT(*)
        FROM raw_environmental_context_2014
    """)

    raw_total = cursor.fetchone()[0]

    cursor.execute("""
        SELECT COUNT(*)
        FROM migration_observations
    """)

    main_total = cursor.fetchone()[0]

    cursor.execute("""
        SELECT
            COUNT(*) FILTER (WHERE ndvi IS NULL),
            COUNT(*) FILTER (WHERE evi IS NULL)
        FROM migration_observations
    """)

    missing_ndvi, missing_evi = cursor.fetchone()

    cursor.execute("""
        SELECT
            s.common_name,
            COUNT(m.observation_id)
        FROM species s
        LEFT JOIN migration_observations m
            ON s.species_id = m.species_id
        GROUP BY s.common_name
        ORDER BY s.common_name
    """)

    species_counts = cursor.fetchall()

    cursor.execute("""
        SELECT COUNT(*)
        FROM migration_observations
        WHERE location IS NULL
           OR ST_SRID(location) != 4326
           OR GeometryType(location) != 'POINT'
    """)

    invalid_geometry = cursor.fetchone()[0]

    if raw_total != 1082 or main_total != 1082:
        raise RuntimeError("Record count validation failed.")

    if missing_ndvi != 106 or missing_evi != 106:
        raise RuntimeError("Missing-value validation failed.")

    if invalid_geometry != 0:
        raise RuntimeError("Spatial geometry validation failed.")

    connection.commit()

    print("\n======================================")
    print("DATA IMPORT COMPLETED SUCCESSFULLY!")
    print("======================================")

    print("Raw staging records:", raw_total)
    print("Migration records:", main_total)
    print("Missing NDVI:", missing_ndvi)
    print("Missing EVI:", missing_evi)
    print("Invalid geometries:", invalid_geometry)

    print("\nSpecies-wise record counts:")

    for species, count in species_counts:
        print(species, ":", count)

    print("\nAll validation checks passed!")

except Exception as error:

    connection.rollback()

    print("\nIMPORT FAILED!")
    print("Reason:", error)

    raise

finally:

    cursor.close()
    connection.close()

    print("\nDatabase connection closed.")
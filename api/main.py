from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from nlp.query_processor import process_question
from database.db_connection import get_connection
from datetime import date
from psycopg2.extras import RealDictCursor


app = FastAPI(
    title="Wildlife Migration Analysis API",
    description="Natural-language API for querying wildlife migration and environmental data.",
    version="1.1.0"
)


class QueryRequest(BaseModel):
    question: str = Field(
        ...,
        min_length=3,
        description="Natural-language question about wildlife migration"
    )


@app.get("/")
def home():
    return {
        "message": "Wildlife Migration Analysis API is running!",
        "status": "success"
    }


@app.get("/health")
def health_check():
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT 1")
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="Database is unavailable."
        )
    finally:
        try:
            if cursor:
                cursor.close()
        finally:
            if connection:
                connection.close()

    return {
        "status": "healthy",
        "database_query_engine": "available"
    }


@app.post("/query")
def query_wildlife(request: QueryRequest):
    try:
        return process_question(request.question)

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="An internal error occurred while processing the query."
        )

@app.get("/species")
def get_species():
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute("""
            SELECT
                species_id,
                common_name,
                scientific_name,
                tracking_individual_id
            FROM species
            ORDER BY common_name;
        """)

        rows = cursor.fetchall()

        return {
            "status": "success",
            "species_count": len(rows),
            "species": [
                {
                    "species_id": row[0],
                    "common_name": row[1],
                    "scientific_name": row[2],
                    "tracking_individual_id": row[3]
                }
                for row in rows
            ]
        }

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Could not retrieve species information."
        )

    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()

@app.get("/statistics")
def get_statistics():
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute("""
            SELECT
                COUNT(*) AS total_records,
                COUNT(DISTINCT species_id) AS total_species,
                MIN(observation_date) AS first_date,
                MAX(observation_date) AS last_date,
                COUNT(*) FILTER (WHERE ndvi IS NULL) AS missing_ndvi,
                COUNT(*) FILTER (WHERE evi IS NULL) AS missing_evi
            FROM migration_observations;
        """)

        row = cursor.fetchone()

        return {
            "status": "success",
            "statistics": {
                "total_records": row[0],
                "total_species": row[1],
                "first_date": row[2].isoformat() if row[2] else None,
                "last_date": row[3].isoformat() if row[3] else None,
                "missing_ndvi": row[4],
                "missing_evi": row[5]
            }
        }

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Could not retrieve database statistics."
        )

    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()

@app.get("/observations")
def get_observations(
    species: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0)
):
    connection = None
    cursor = None

    try:
        if start_date and end_date and start_date > end_date:
            raise HTTPException(
                status_code=400,
                detail="start_date cannot be later than end_date."
            )

        connection = get_connection()
        cursor = connection.cursor(cursor_factory=RealDictCursor)

        conditions = []
        params = []

        if species:
            conditions.append("s.common_name = %s")
            params.append(species)

        if start_date:
            conditions.append("m.observation_date >= %s")
            params.append(start_date)

        if end_date:
            conditions.append("m.observation_date <= %s")
            params.append(end_date)

        where_clause = (
            "WHERE " + " AND ".join(conditions)
            if conditions else ""
        )

        count_sql = f"""
            SELECT COUNT(*)
            FROM migration_observations m
            JOIN species s ON m.species_id = s.species_id
            {where_clause};
        """

        cursor.execute(count_sql, params)
        total_records = cursor.fetchone()["count"]

        data_sql = f"""
            SELECT
                m.observation_date,
                s.common_name,
                s.scientific_name,
                ST_Y(m.location) AS latitude,
                ST_X(m.location) AS longitude,
                m.observation_count,
                m.temperature_c,
                m.precipitation_mm,
                m.wind_speed_ms,
                m.ndvi,
                m.evi
            FROM migration_observations m
            JOIN species s ON m.species_id = s.species_id
            {where_clause}
            ORDER BY m.observation_date, s.common_name
            LIMIT %s OFFSET %s;
        """

        cursor.execute(
            data_sql,
            params + [limit, offset]
        )

        records = cursor.fetchall()

        for record in records:
            record["observation_date"] = (
                record["observation_date"].isoformat()
            )

        return {
            "status": "success",
            "filters": {
                "species": species,
                "start_date": (
                    start_date.isoformat() if start_date else None
                ),
                "end_date": (
                    end_date.isoformat() if end_date else None
                )
            },
            "total_records": total_records,
            "returned_records": len(records),
            "limit": limit,
            "offset": offset,
            "records": records
        }

    except HTTPException:
        raise

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Could not retrieve observation records."
        )

    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()

@app.get("/nearby")
def get_nearby_observations(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    radius_km: float = Query(100, gt=0, le=5000),
    species: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0)
):
    conn = None
    cursor = None

    try:
        conn = get_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)

        radius_m = radius_km * 1000

        # Build a safe, parameterized spatial filter.
        where_clause = """
            ST_DWithin(
                m.location::geography,
                search.search_point,
                %s
            )
        """

        params = [longitude, latitude, radius_m]

        if species:
            where_clause += " AND s.common_name = %s"
            params.append(species)

        # Count all matching observations before pagination.
        count_sql = f"""
            WITH search AS (
                SELECT ST_SetSRID(
                    ST_MakePoint(%s, %s), 4326
                )::geography AS search_point
            )
            SELECT COUNT(*) AS total_records
            FROM migration_observations m
            JOIN species s ON m.species_id = s.species_id
            CROSS JOIN search
            WHERE {where_clause}
        """

        cursor.execute(count_sql, params)
        total_records = cursor.fetchone()["total_records"]

        # Retrieve matching observations with their distances.
        data_sql = f"""
            WITH search AS (
                SELECT ST_SetSRID(
                    ST_MakePoint(%s, %s), 4326
                )::geography AS search_point
            )
            SELECT
                s.common_name,
                s.scientific_name,
                m.observation_date,
                ST_Y(m.location) AS latitude,
                ST_X(m.location) AS longitude,
                m.observation_count,
                m.temperature_c,
                m.precipitation_mm,
                m.wind_speed_ms,
                m.ndvi,
                m.evi,
                ROUND(
                    (
                        ST_Distance(
                            m.location::geography,
                            search.search_point
                        ) / 1000.0
                    )::numeric,
                    3
                ) AS distance_km
            FROM migration_observations m
            JOIN species s ON m.species_id = s.species_id
            CROSS JOIN search
            WHERE {where_clause}
            ORDER BY distance_km ASC, m.observation_date ASC
            LIMIT %s OFFSET %s
        """

        cursor.execute(
            data_sql,
            params + [limit, offset]
        )

        records = cursor.fetchall()

        return {
            "status": "success",
            "search_location": {
                "latitude": latitude,
                "longitude": longitude
            },
            "radius_km": radius_km,
            "species_filter": species,
            "total_records": total_records,
            "returned_records": len(records),
            "limit": limit,
            "offset": offset,
            "records": records
        }

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Nearby observation query failed."
        )

    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
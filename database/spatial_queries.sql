--retreive migration locations by species and date
SELECT
    s.common_name,
    m.observation_date,
    ST_Y(m.location) AS latitude,
    ST_X(m.location) AS longitude,
    m.observation_count

FROM migration_observations m

JOIN species s
    ON m.species_id = s.species_id

WHERE s.common_name = 'White Stork'
  AND m.observation_date BETWEEN
      '2014-06-01' AND '2014-06-30'

ORDER BY m.observation_date;

--Calculate distance bw consecutive recorded locations
WITH location_sequence AS (

    SELECT
        s.common_name,
        m.observation_date,
        m.location,

        LAG(m.location) OVER (
            PARTITION BY m.species_id
            ORDER BY m.observation_date
        ) AS previous_location,

        LAG(m.observation_date) OVER (
            PARTITION BY m.species_id
            ORDER BY m.observation_date
        ) AS previous_date

    FROM migration_observations m

    JOIN species s
        ON m.species_id = s.species_id

)

SELECT
    common_name,
    previous_date,
    observation_date,

    observation_date - previous_date AS days_between,

    ROUND(
        (
            ST_Distance(
                location::geography,
                previous_location::geography
            ) / 1000
        )::numeric,
        2
    ) AS distance_km

FROM location_sequence

WHERE previous_location IS NOT NULL

ORDER BY common_name, observation_date;

/*Find observations within a geographical radius
Replace the coordinates and radius with your desired values.
Coordinates must be longitude first, latitude second.
Radius is in metres.
*/
SELECT
    s.common_name,
    m.observation_date,

    ST_Distance(
        m.location::geography,
        ST_SetSRID(
            ST_MakePoint(-5.0, 30.0),
            4326
        )::geography
    ) / 1000 AS distance_km

FROM migration_observations m

JOIN species s
    ON m.species_id = s.species_id

WHERE ST_DWithin(
    m.location::geography,

    ST_SetSRID(
        ST_MakePoint(-5.0, 30.0),
        4326
    )::geography,

    100000
)

ORDER BY distance_km;

--Calculate the geographical extent of each species
SELECT
    s.common_name,

    ST_XMin(
        ST_Extent(m.location)::box3d
    ) AS min_longitude,

    ST_XMax(
        ST_Extent(m.location)::box3d
    ) AS max_longitude,

    ST_YMin(
        ST_Extent(m.location)::box3d
    ) AS min_latitude,

    ST_YMax(
        ST_Extent(m.location)::box3d
    ) AS max_latitude

FROM migration_observations m

JOIN species s
    ON m.species_id = s.species_id

GROUP BY s.common_name;

--Compare environmental conditions bw species
SELECT
    s.common_name,

    COUNT(*) AS observation_days,

    ROUND(AVG(m.temperature_c)::numeric, 2)
        AS avg_temperature_c,

    ROUND(AVG(m.precipitation_mm)::numeric, 2)
        AS avg_precipitation_mm,

    ROUND(AVG(m.wind_speed_ms)::numeric, 2)
        AS avg_wind_speed_ms,

    ROUND(AVG(m.ndvi)::numeric, 4)
        AS avg_ndvi,

    ROUND(AVG(m.evi)::numeric, 4)
        AS avg_evi

FROM migration_observations m

JOIN species s
    ON m.species_id = s.species_id

GROUP BY s.common_name

ORDER BY s.common_name;

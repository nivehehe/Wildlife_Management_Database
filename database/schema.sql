CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS species (
    species_id SERIAL PRIMARY KEY,
    common_name VARCHAR(150) UNIQUE NOT NULL,
    scientific_name VARCHAR(150),
    tracking_individual_id VARCHAR(50)
);

CREATE TABLE IF NOT EXISTS raw_environmental_context_2014 (

    species VARCHAR(150) NOT NULL,
    date DATE NOT NULL,

    location_lat DOUBLE PRECISION NOT NULL,
    location_long DOUBLE PRECISION NOT NULL,

    observation_count INTEGER NOT NULL,

    precipitation_mm DOUBLE PRECISION,

    ndvi DOUBLE PRECISION,
    evi DOUBLE PRECISION,

    sampling_method VARCHAR(100),
    sampling_radius_m INTEGER,
    valid_pixel_count INTEGER,

    modis_composite_date DATE,

    u10_ms DOUBLE PRECISION,
    v10_ms DOUBLE PRECISION,
    wind_speed_ms DOUBLE PRECISION,

    temperature_c DOUBLE PRECISION,

    era5_grid_lat DOUBLE PRECISION,
    era5_grid_long DOUBLE PRECISION,
    era5_grid_distance_km DOUBLE PRECISION
);

CREATE TABLE IF NOT EXISTS migration_observations (

    observation_id BIGSERIAL PRIMARY KEY,

    species_id INTEGER NOT NULL
        REFERENCES species(species_id),

    observation_date DATE NOT NULL,

    location_lat DOUBLE PRECISION NOT NULL,
    location_long DOUBLE PRECISION NOT NULL,

    observation_count INTEGER NOT NULL,

    precipitation_mm DOUBLE PRECISION,

    ndvi DOUBLE PRECISION,
    evi DOUBLE PRECISION,

    sampling_method VARCHAR(100),
    sampling_radius_m INTEGER,
    valid_pixel_count INTEGER,

    modis_composite_date DATE,

    u10_ms DOUBLE PRECISION,
    v10_ms DOUBLE PRECISION,
    wind_speed_ms DOUBLE PRECISION,

    temperature_c DOUBLE PRECISION,

    era5_grid_lat DOUBLE PRECISION,
    era5_grid_long DOUBLE PRECISION,
    era5_grid_distance_km DOUBLE PRECISION,

    -- Spatial representation of bird location
    location GEOMETRY(Point, 4326) NOT NULL,

    -- One daily record per species
    CONSTRAINT unique_species_date
        UNIQUE (species_id, observation_date),

    CONSTRAINT valid_latitude
        CHECK (location_lat BETWEEN -90 AND 90),

    CONSTRAINT valid_longitude
        CHECK (location_long BETWEEN -180 AND 180),

    CONSTRAINT valid_observation_count
        CHECK (observation_count >= 0)
);

CREATE INDEX IF NOT EXISTS idx_migration_location
ON migration_observations
USING GIST (location);

CREATE INDEX IF NOT EXISTS idx_migration_date
ON migration_observations(observation_date);

CREATE INDEX IF NOT EXISTS idx_migration_species_date
ON migration_observations(species_id, observation_date);

SELECT 'Wildlife Migration Database Schema Created!'
AS status;

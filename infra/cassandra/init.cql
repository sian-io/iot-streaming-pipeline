CREATE KEYSPACE IF NOT EXISTS iot_data
WITH REPLICATION = {'class': 'SimpleStrategy', 'replication_factor': 1};

USE iot_data;

CREATE TABLE IF NOT EXISTS sensor_readings (
    sensor_id UUID,
    type TEXT,
    location TEXT,
    reading_time TIMESTAMP,
    reading FLOAT,

    -- PRIMARY KEY:
    PRIMARY KEY ((sensor_id), reading_time)
)

WITH CLUSTERING ORDER BY (reading_time DESC);

ALTER TABLE sensor_readings ADD IF NOT EXISTS location TEXT;

CREATE TABLE IF NOT EXISTS sensor_metrics_1s (
    type TEXT,
    hour_bucket TIMESTAMP,
    bucket_ts TIMESTAMP,
    location TEXT,
    consumer_id TEXT,
    reading_sum DOUBLE,
    reading_count BIGINT,
    reading_min FLOAT,
    reading_max FLOAT,
    PRIMARY KEY ((type, hour_bucket), bucket_ts, location, consumer_id)
)
WITH CLUSTERING ORDER BY (bucket_ts DESC, location ASC, consumer_id ASC)
AND default_time_to_live = 86400;
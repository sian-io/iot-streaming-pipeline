import json
import os
import socket
import time
import uuid
from confluent_kafka import Consumer, KafkaError
from cassandra.cluster import Cluster

try:
    from app.metrics_rollup import MetricsRollupBuffer, parse_sensor_payload
except ModuleNotFoundError:
    from metrics_rollup import MetricsRollupBuffer, parse_sensor_payload

KAFKA_BOOTSTRAP = os.getenv('KAFKA_BOOTSTRAP_SERVERS', 'localhost:9092')
CASSANDRA_HOST = os.getenv('CASSANDRA_HOST', 'localhost')
ROLLUP_FLUSH_INTERVAL_SECONDS = float(os.getenv('ROLLUP_FLUSH_INTERVAL_SECONDS', '1.0'))

# Kafka Consumer configuration
CFG = {
    'bootstrap.servers': KAFKA_BOOTSTRAP,
    'group.id': 'iot_data_consumers',
    'auto.offset.reset': 'earliest'
}

CASSANDRA_NODES = [CASSANDRA_HOST] # port 9042 is default

def connect_cassandra():
    print("Connecting to Cassandra...")

    cluster = Cluster(contact_points=CASSANDRA_NODES)
    session = cluster.connect()

    session.set_keyspace('iot_data')

    # Prepared statements
    raw_query = """
    INSERT INTO sensor_readings (sensor_id, reading_time, type, location, reading)
    VALUES (?, ?, ?, ?, ?)
    """
    rollup_query = """
    INSERT INTO sensor_metrics_1s (
        type, hour_bucket, bucket_ts, location, consumer_id,
        reading_sum, reading_count, reading_min, reading_max
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    prepared_raw = session.prepare(raw_query)
    prepared_rollup = session.prepare(rollup_query)

    print("Connected to Cassandra, statements prepared.")
    return cluster, session, prepared_raw, prepared_rollup


def flush_rollups(session, prepared_rollup, consumer_id, buffer, force_all=False):
    records = buffer.drain_dirty(force_all=force_all)
    if not records:
        return

    executor = session.execute if force_all else session.execute_async
    for rec in records:
        try:
            executor(
                prepared_rollup,
                [
                    rec.sensor_type,
                    rec.hour_bucket_ms,
                    rec.bucket_ts_ms,
                    rec.location,
                    consumer_id,
                    rec.reading_sum,
                    rec.reading_count,
                    rec.reading_min,
                    rec.reading_max,
                ],
            )
        except Exception as e:
            print(f'Error flushing rollup metric: {e}')


def main():
    consumer_id = f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
    rollup_buffer = MetricsRollupBuffer()

    # DB connection
    cluster, session, prepared_raw, prepared_rollup = connect_cassandra()

    # Kafka connection
    consumer = Consumer(CFG)
    consumer.subscribe(['iot_sensor_data'])

    print(f'Waiting for messages (consumer_id={consumer_id})...')
    try:
        msg_count = 0
        cycle_start_time = time.time()
        last_flush = time.monotonic()

        while True:
            msg = consumer.poll(timeout=1.0)

            now_mono = time.monotonic()
            if now_mono - last_flush >= ROLLUP_FLUSH_INTERVAL_SECONDS:
                flush_rollups(session, prepared_rollup, consumer_id, rollup_buffer)
                last_flush = now_mono

            if msg is None:
                continue
            if msg.error():
                if msg.error().code() == KafkaError._PARTITION_EOF:
                    continue
                else:
                    print(msg.error())
                    break
            
            # Message processing
            try:
                payload = json.loads(msg.value().decode('utf-8'))
                sensor_id, reading_time, sensor_type, location, reading = parse_sensor_payload(payload)

                # Asynchronous raw insert
                session.execute_async(
                    prepared_raw,
                    [sensor_id, reading_time, sensor_type, location, reading]
                )
                rollup_buffer.add(sensor_type, location, reading_time, reading)

                msg_count += 1
                
                if msg_count % 1000 == 0:
                    elapsed = time.time() - cycle_start_time
                    rate = 1000 / elapsed

                    print(f'Status: {msg_count} messages received. Rate: {rate:.2f} msgs/sec')
                    
                    cycle_start_time = time.time()
            
            except Exception as e:
                print(f'Error processing message: {e}')
    except KeyboardInterrupt:
        print('Shutting down consumer...')
    finally:
        flush_rollups(session, prepared_rollup, consumer_id, rollup_buffer, force_all=True)
        consumer.close()
        cluster.shutdown()
        print('Consumer and Cassandra connection closed.')

if __name__ == '__main__':
    main()
                

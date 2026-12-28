import json
import random
import time
import uuid
import os
from confluent_kafka import Producer

try:
    from app.sensor_simulation import derive_sensor_attributes, generate_sensor_reading
except ModuleNotFoundError:
    from sensor_simulation import derive_sensor_attributes, generate_sensor_reading

KAFKA_BOOTSTRAP = os.getenv('KAFKA_BOOTSTRAP_SERVERS', 'localhost:9092')

# Kafka Producer configuration
CFG = {
    'bootstrap.servers': KAFKA_BOOTSTRAP,
    'acks': '0',
    'linger.ms': 10,
    'compression.type': 'snappy'
}

TOPIC_NAME = 'iot_sensor_data'

def delivery_report(err, msg):
    if err is not None:
        print(f'Failed to deliver message: {err}')

def main():
    producer = Producer(CFG)

    # Gets the environment variable for target msg rate or defaults to 3500 msgs/sec
    target_msg_rate = int(os.getenv('PRODUCER_TARGET_RATE', '3500'))
    sleep_time = 1.0 / target_msg_rate if target_msg_rate > 0 else 0

    # Simulating 1000 different sensors with deterministic (type, location) attributes
    sensors = [
        (sensor_id, *derive_sensor_attributes(sensor_id))
        for sensor_id in (str(uuid.uuid4()) for _ in range(1000))
    ]

    print(f'Initiating data production at {target_msg_rate} messages per second...')
    try:
        msg_count = 0
        cycle_start_time = time.time()

        while True:
            # Randomly select a sensor and generate its reading
            sensor_id, sensor_type, location = random.choice(sensors)
            data = generate_sensor_reading(
                sensor_id,
                sensor_type=sensor_type,
                location=location,
            )

            payload = json.dumps(data).encode('utf-8')
            
            producer.produce(
                TOPIC_NAME,
                key=sensor_id.encode('utf-8'),
                value=payload,
                callback=delivery_report
            )

            producer.poll(0)

            msg_count += 1

            if sleep_time > 0:
                time.sleep(sleep_time)

            # Log status every 10000 messages
            if msg_count % 10000 == 0:
                elapsed = time.time() - cycle_start_time
                rate = 10000 / elapsed
                print(f'Status: {msg_count} messages sent. Rate: {rate:.2f} msgs/sec')                
                cycle_start_time = time.time()
    
    except KeyboardInterrupt:
        print('Data production interrupted by user.')
    finally:
        producer.flush()
        print('Producer flushed and closed.')

if __name__ == '__main__':
    main()

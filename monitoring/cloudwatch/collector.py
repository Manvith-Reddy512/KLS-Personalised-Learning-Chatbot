"""Publish exactly ten standard-resolution metric streams for the KLS demo."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
import os
import time
import urllib.request

import boto3
from prometheus_client.parser import text_string_to_metric_families

SERVICES = ('user-service', 'document-service', 'ingestion-service', 'embedding-service',
            'retrieval-service', 'context-builder-service', 'llm-service', 'chat-orchestrator-service')
EXCLUDED_HANDLERS = {'/health', '/ready', '/metrics'}
NAMESPACE = 'KLS/Demo'
CLUSTER = 'kls-cloud-v3-demo'


def counters(text):
    requests = errors = 0.0
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            if sample.name != 'http_requests_total' or sample.labels.get('handler') in EXCLUDED_HANDLERS:
                continue
            if not math.isfinite(sample.value) or sample.value < 0:
                raise ValueError('Invalid HTTP counter')
            requests += sample.value
            if sample.labels.get('status', '').startswith('5'):
                errors += sample.value
    return requests, errors


def read_service(service):
    try:
        with urllib.request.urlopen(f'http://{service}:8000/ready', timeout=5) as response:
            if response.status != 200:
                raise ValueError('Not ready')
        with urllib.request.urlopen(f'http://{service}:8000/metrics', timeout=5) as response:
            data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError('Metrics response too large')
        total, errors = counters(data.decode('utf-8'))
        return {'service': service, 'up': 1, 'requests': total, 'errors': errors}
    except Exception as error:
        return {'service': service, 'up': 0, 'requests': 0.0, 'errors': 0.0,
                'failure_type': type(error).__name__}


def metric_data(results, timestamp):
    assert len(results) == 8 and {item['service'] for item in results} == set(SERVICES)
    cluster = [{'Name': 'ClusterName', 'Value': CLUSTER}]
    metrics = [{'MetricName': 'ServiceUp', 'Dimensions': cluster + [{'Name': 'Service', 'Value': item['service']}],
                'Timestamp': timestamp, 'Value': item['up'], 'Unit': 'Count', 'StorageResolution': 60}
               for item in results]
    for name, key in (('HttpRequestsTotal', 'requests'), ('Http5xxTotal', 'errors')):
        metrics.append({'MetricName': name, 'Dimensions': cluster, 'Timestamp': timestamp,
                        'Value': sum(item[key] for item in results), 'Unit': 'Count', 'StorageResolution': 60})
    assert len(metrics) == 10
    return metrics


def main():
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(read_service, SERVICES))
    metrics = metric_data(results, datetime.now(timezone.utc))
    boto3.client('cloudwatch', region_name=os.environ.get('AWS_REGION', 'ap-south-2')).put_metric_data(
        Namespace=NAMESPACE, MetricData=metrics)
    print(json.dumps({'cluster': CLUSTER, 'namespace': NAMESPACE, 'metrics_published': len(metrics),
                      'healthy_services': sum(item['up'] for item in results), 'services': results,
                      'collector_seconds': round(time.monotonic() - started, 2)}), flush=True)


if __name__ == '__main__':
    main()

"""Contract checks for metric accuracy and the bounded free-tier cardinality."""
from datetime import datetime, timezone
import unittest
from collector import SERVICES, counters, metric_data


class CollectorTests(unittest.TestCase):
    def test_excludes_probes_and_counts_grouped_status_errors(self):
        text = '''# TYPE http_requests_total counter
http_requests_total{handler="/ready",status="5xx",method="GET"} 100
http_requests_total{handler="/metrics",status="2xx",method="GET"} 10
http_requests_total{handler="/api/v1/documents",status="2xx",method="POST"} 7
http_requests_total{handler="/api/v1/chat/messages",status="5xx",method="POST"} 2
http_requests_total{handler="none",status="4xx",method="GET"} 3
'''
        self.assertEqual(counters(text), (12, 2))

    def test_exactly_ten_stable_streams_without_user_or_request_dimensions(self):
        results = [{'service': service, 'up': int(index != 0), 'requests': 5, 'errors': 1}
                   for index, service in enumerate(SERVICES)]
        metrics = metric_data(results, datetime.now(timezone.utc))
        self.assertEqual(len(metrics), 10)
        identities = {(item['MetricName'], tuple((d['Name'], d['Value']) for d in item['Dimensions'])) for item in metrics}
        self.assertEqual(len(identities), 10)
        self.assertEqual(metrics[-2]['Value'], 40)
        self.assertEqual(metrics[-1]['Value'], 8)
        self.assertTrue(all(d['Name'] in {'ClusterName', 'Service'} for m in metrics for d in m['Dimensions']))

    def test_rejects_unbounded_or_missing_service_sets(self):
        with self.assertRaises(AssertionError):
            metric_data([], datetime.now(timezone.utc))


if __name__ == '__main__':
    unittest.main()

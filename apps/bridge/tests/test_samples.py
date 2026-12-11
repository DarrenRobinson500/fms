"""S3 acceptance: recorded sample messages pass and fail as expected (apps/bridge/samples)."""
import json

from django.test import SimpleTestCase

from apps.bridge.messages import InvalidMessage, decode, encode
from apps.robot.tests.helpers import SAMPLES


def load(group):
    files = sorted((SAMPLES / group).glob('*.json'))
    return [(f.stem, json.loads(f.read_text(encoding='utf-8'))) for f in files]


def payload(data):
    return (data['raw'] if 'raw' in data else json.dumps(data['payload'])).encode()


class RecordedSamplesTest(SimpleTestCase):

    def test_there_are_samples_of_both_kinds(self):
        self.assertGreaterEqual(len(load('valid')), 9)
        self.assertGreaterEqual(len(load('invalid')), 20)

    def test_every_valid_sample_passes(self):
        for name, data in load('valid'):
            with self.subTest(name, why=data['why']):
                topic, message = decode(data['topic'], payload(data))
                self.assertEqual((topic.manufacturer, topic.serial), (message.manufacturer, message.serialNumber))

    def test_every_invalid_sample_is_refused_for_its_reason(self):
        for name, data in load('invalid'):
            with self.subTest(name, why=data['why']):
                with self.assertRaises(InvalidMessage) as caught:
                    decode(data['topic'], payload(data))
                self.assertIn(data['expect'], caught.exception.reason)

    def test_what_a_valid_state_says_is_read_as_sent(self):
        _, state = decode(*[(d['topic'], payload(d)) for n, d in load('valid') if n == 'state_driving'][0])
        self.assertEqual((state.batteryState.batteryCharge, state.agvPosition.x, state.operatingMode.value),
                         (64.0, 3.21, 'AUTOMATIC'))
        self.assertEqual(state.timestamp.isoformat(), '2026-12-04T01:02:03.450000+00:00')

    def test_a_refused_message_still_says_which_robot_sent_it(self):
        data = dict(load('invalid'))['state_missing_battery']
        with self.assertRaises(InvalidMessage) as caught:
            decode(data['topic'], payload(data))
        self.assertEqual((caught.exception.manufacturer, caught.exception.serial), ('acme', 'R1'))

    def test_an_oversized_message_is_refused_before_it_is_parsed(self):
        with self.assertRaisesMessage(InvalidMessage, 'at most'):
            decode('uagv/v2/acme/R1/state', b' ' * (256 * 1024 + 1))


class OutboundTest(SimpleTestCase):

    def test_a_heartbeat_encodes_to_the_robots_instant_actions_topic(self):
        topic, raw = encode('instantActions', 'acme', 'R1', {
            'headerId': 7, 'timestamp': '2026-12-04T01:02:03.000Z',
            'actions': [{'actionType': 'fmsHeartbeat', 'actionId': 'hb-1', 'blockingType': 'NONE'}]})
        self.assertEqual(topic, 'uagv/v2/acme/R1/instantActions')
        body = json.loads(raw)
        self.assertEqual((body['serialNumber'], body['version'], body['actions'][0]['actionType']), ('R1', '2.1.0', 'fmsHeartbeat'))

    def test_outbound_timestamps_have_milliseconds_as_the_icd_says(self):
        for sent, written in (('2026-12-04T01:02:03.434567Z', '2026-12-04T01:02:03.434Z'),
                              ('2026-12-04T12:02:03+11:00', '2026-12-04T01:02:03.000Z')):
            _, raw = encode('instantActions', 'acme', 'R1', {
                'headerId': 7, 'timestamp': sent,
                'actions': [{'actionType': 'fmsHeartbeat', 'actionId': 'hb-1', 'blockingType': 'NONE'}]})
            self.assertEqual(json.loads(raw)['timestamp'], written)

    def test_a_malformed_outbound_message_is_never_encoded(self):
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            encode('instantActions', 'acme', 'R1', {'headerId': 1, 'timestamp': '2026-12-04T01:02:03.000Z', 'actions': []})
        with self.assertRaises(ValidationError):
            encode('order', 'acme', 'R1', {'headerId': 1, 'timestamp': '2026-12-04T01:02:03.000Z', 'orderId': 'o',
                                           'orderUpdateId': 0, 'nodes': [], 'edges': []})

"""The files published beside the ICD (docs/icd/) are what the message models and the map hash give now."""
import hashlib
import json

from django.test import SimpleTestCase

from apps.bridge import icd_files


class IcdFilesTest(SimpleTestCase):
    def test_committed_files_are_current(self):
        stale = [path for path, text in icd_files.files().items()
                 if not (icd_files.ROOT / path).exists()
                 or (icd_files.ROOT / path).read_text(encoding='utf-8') != text]
        self.assertEqual(stale, [], 'docs/icd is out of date: run manage.py icd_files and commit the result')

    def test_vectors_hash_their_text(self):
        doc = icd_files.hash_vectors()
        self.assertEqual(len({v['mapHash'] for v in doc['vectors']}), len(doc['vectors']))
        for v in doc['vectors']:
            self.assertEqual(hashlib.sha256(v['hash_text'].encode()).hexdigest(), v['mapHash'])
            body = json.loads(v['hash_text'])
            self.assertEqual(body['graph'], v['package']['graph'])
            self.assertEqual(body['origin'], v['package']['grid']['origin'])
            self.assertTrue(v['hash_text'].isascii())   # \uXXXX, as json.dumps writes by default

    def test_every_message_has_a_schema(self):
        names = set(icd_files.schemas())
        for topic in ('state', 'visualization', 'connection', 'factsheet', 'mapChanges'):
            self.assertIn(f'schemas/robot-to-fms/{topic}.schema.json', names)
        for topic in ('order', 'instantActions'):
            self.assertIn(f'schemas/fms-to-robot/{topic}.schema.json', names)
        order = icd_files.schemas()['schemas/fms-to-robot/order.schema.json']
        self.assertIn('orderId', order['required'])

    def test_every_schema_id_is_absolute(self):
        # A relative $id breaks #/$defs references in jsonschema before 4.18 (Ubuntu 24.04, ROS colcon test).
        for path, schema in icd_files.schemas().items():
            direction, name = path.split('/')[1:]
            self.assertEqual(schema['$id'], f"urn:fleet:icd:{direction}:{name.removesuffix('.schema.json')}")

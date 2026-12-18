"""The kitchen screen mock-up is served at /orders/."""
from django.test import TestCase


class KitchenMockupTests(TestCase):

    def test_served(self):
        res = self.client.get('/orders/')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Main kitchen')
        self.assertContains(res, 'Mock-up for DOC-0009')

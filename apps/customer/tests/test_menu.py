"""The customer's menu mock-up is served at /customer/, without a sign-in."""
from django.test import TestCase


class MenuMockupTests(TestCase):

    def test_served_without_sign_in(self):
        res = self.client.get('/customer/')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'In-room dining')
        self.assertContains(res, 'Mock-up for DOC-0009')

    def test_dish_photos_are_there(self):
        from django.contrib.staticfiles import finders
        res = self.client.get('/customer/')
        for dish in ('beef-ragu', 'mushroom-risotto', 'chicken-caesar-salad', 'fish-and-chips', 'lemon-tart'):
            self.assertContains(res, f'/static/customer/dishes/{dish}.jpg')
            self.assertIsNotNone(finders.find(f'customer/dishes/{dish}.jpg'), dish)

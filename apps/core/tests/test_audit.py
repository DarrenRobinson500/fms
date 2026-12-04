"""The audit log (S1 acceptance: every change writes core_audit_log). Each write endpoint is called and must
leave exactly one new row naming who changed what; the log itself cannot be changed or removed."""
from django.db import DatabaseError, connection, transaction
from rest_framework.test import APITestCase

from apps.core.models import AuditLog, AuditLogChange, Function
from apps.core.tests.helpers import ApiMixin, make_user
from apps.site.models import Floor, Site, Station


class EveryChangeIsAuditedTest(ApiMixin, APITestCase):

    def setUp(self):
        self.admin, token = make_user(email='root@fleet.test', admin=True, functions=['SITE_ADMIN'])
        self.as_user(token)
        self.site = Site.objects.create(name='Hospital')
        self.floor = Floor.objects.create(site=self.site, name='Ground', level=0)
        self.station = Station.objects.create(floor=self.floor, name='Pharmacy', kind='pickup', x_m=1, y_m=2)
        self.person, _ = make_user(email='p@fleet.test')
        self.fn = Function.objects.get(code='REQUESTER')

    def calls(self):
        """(label, method, url, body, object_type) for every write endpoint."""
        return [
            ('create site', 'post', '/api/site/sites/', {'name': 'Second site'}, 'site.site'),
            ('update site', 'patch', f'/api/site/sites/{self.site.pk}/', {'time_zone': 'Australia/Perth'}, 'site.site'),
            ('create floor', 'post', '/api/site/floors/', {'site': self.site.pk, 'name': 'Level 1', 'level': 1}, 'site.floor'),
            ('update floor', 'patch', f'/api/site/floors/{self.floor.pk}/', {'name': 'Lobby'}, 'site.floor'),
            ('create station', 'post', '/api/site/stations/',
             {'floor': self.floor.pk, 'name': 'Bay 1', 'kind': 'charger', 'x_m': 4, 'y_m': 5}, 'site.station'),
            ('update station', 'patch', f'/api/site/stations/{self.station.pk}/', {'is_active': False}, 'site.station'),
            ('create person', 'post', '/api/core/users/', {'email': 'n@fleet.test', 'password': 'first-pass-123'}, 'core.user'),
            ('update person', 'patch', f'/api/core/users/{self.person.pk}/', {'first_name': 'Pat'}, 'core.user'),
            ('set password', 'post', f'/api/core/users/{self.person.pk}/password/', {'password': 'reset-pass-456'}, 'core.user'),
            ('create function', 'post', '/api/core/functions/', {'code': 'NEW', 'name': 'New'}, 'core.function'),
            ('update function', 'patch', f'/api/core/functions/{self.fn.pk}/', {'capabilities': ['site.sites']}, 'core.function'),
        ]

    def test_every_write_endpoint_leaves_one_row_saying_who_changed_what(self):
        for label, method, url, body, object_type in self.calls():
            with self.subTest(label):
                count = AuditLog.objects.count()
                res = getattr(self, method)(url, body)
                self.assertLess(res.status_code, 300, res.data)
                self.assertEqual(AuditLog.objects.count(), count + 1)
                row = AuditLog.objects.order_by('-id').first()
                self.assertEqual((row.user_id, row.object_type), (self.admin.pk, object_type))

    def test_an_update_records_only_what_changed(self):
        self.patch(f'/api/site/stations/{self.station.pk}/', {'name': 'Pharmacy dock', 'x_m': 1})
        row = AuditLog.objects.order_by('-id').first()
        self.assertEqual((row.action, row.before, row.after), ('update', {'name': 'Pharmacy'}, {'name': 'Pharmacy dock'}))

    def test_an_update_that_changes_nothing_records_nothing(self):
        count = AuditLog.objects.count()
        self.patch(f'/api/site/stations/{self.station.pk}/', {'name': 'Pharmacy'})
        self.assertEqual(AuditLog.objects.count(), count)

    def test_a_refused_change_records_nothing(self):
        count = AuditLog.objects.count()
        res = self.post('/api/site/floors/', {'site': self.site.pk, 'name': 'Ground', 'level': 5})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(AuditLog.objects.count(), count)

    def test_passwords_never_reach_the_log(self):
        self.post('/api/core/users/', {'email': 'n@fleet.test', 'password': 'first-pass-123'})
        self.post(f'/api/core/users/{self.person.pk}/password/', {'password': 'reset-pass-456'})
        for row in AuditLog.objects.all():
            for side in (row.before or {}, row.after or {}):
                self.assertNotIn('password', side)
                self.assertNotIn('pass-', str(side))

    def test_the_audit_page_filters_by_record(self):
        self.patch(f'/api/site/stations/{self.station.pk}/', {'name': 'Dock'})
        res = self.client.get(f'/api/core/audit/?object_type=site.station&object_id={self.station.pk}')
        self.assertEqual(res.status_code, 200)
        self.assertEqual([r['after'] for r in res.data['results']], [{'name': 'Dock'}])


class AppendOnlyTest(APITestCase):

    def setUp(self):
        user, _ = make_user(email='u@fleet.test')
        self.row = AuditLog.objects.create(user=user, action='create', object_type='x.y', object_id='1')

    def test_the_model_refuses_to_change_or_delete_a_row(self):
        self.row.action = 'tampered'
        with self.assertRaises(AuditLogChange):
            self.row.save()
        with self.assertRaises(AuditLogChange):
            self.row.delete()
        with self.assertRaises(AuditLogChange):
            AuditLog.objects.all().update(action='tampered')
        with self.assertRaises(AuditLogChange):
            AuditLog.objects.all().delete()

    def test_the_database_refuses_too(self):
        for sql in ("UPDATE core_audit_log SET action = 'tampered'", 'DELETE FROM core_audit_log'):
            with self.subTest(sql=sql):
                with self.assertRaisesMessage(DatabaseError, "append-only"), transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(sql)
        self.assertEqual(AuditLog.objects.get(pk=self.row.pk).action, 'create')

    def test_a_person_in_the_log_cannot_be_deleted(self):
        from django.db.models import ProtectedError
        with self.assertRaises(ProtectedError):
            self.row.user.delete()

"""Missions API: asking (201 queued, 422 rejected with its reason), reading, cancelling (your own, or anyone's
with mission control), changing priority, and the audit log for each."""
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.mission.models import Mission, StatusLog

from .helpers import world


class MissionApiTest(ApiMixin, APITestCase):

    def setUp(self):
        _, _, _, self.stations = world(robots=2)
        self.requester, self.requester_token = make_user(email='ward@fleet.test', functions=['REQUESTER'])
        self.other, self.other_token = make_user(email='lab@fleet.test', functions=['REQUESTER'])
        self.operator, self.operator_token = make_user(email='ops@fleet.test', functions=['OPERATOR'])
        self.as_user(self.requester_token)

    def ask(self, source='Pharmacy', destination='Ward 1', **fields):
        body = {'kind': 'transport', 'source': self.stations[source].pk,
                'destination': self.stations[destination].pk, **fields}
        return self.post('/api/mission/missions/', body)

    def test_a_valid_request_is_queued_with_its_tasks_and_audited(self):
        res = self.ask(priority='high', payload_type='Medicines', mass_kg=4)
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual((res.data['status'], res.data['priority'], res.data['requested_by_name']),
                         ('queued', 'high', 'ward@fleet.test'))
        self.assertEqual([t['kind'] for t in res.data['tasks']], ['navigate', 'load', 'navigate', 'unload'])
        self.assertEqual([r['to_status'] for r in res.data['log']], ['requested', 'validated', 'queued'])
        row = AuditLog.objects.filter(object_type='mission.mission').get()
        self.assertEqual((row.action, row.user, row.after['status']), ('create', self.requester, 'queued'))

    def test_a_rejected_request_is_kept_and_answered_422_with_its_reason(self):
        res = self.ask(destination='Pharmacy')
        self.assertEqual(res.status_code, 422)
        self.assertEqual((res.data['status'], res.data['rejection_code']), ('rejected', 'same_station'))
        self.assertTrue(Mission.objects.filter(pk=res.data['id'], status='rejected').exists())
        self.assertEqual(AuditLog.objects.filter(object_type='mission.mission', action='create').count(), 1)

    def test_a_malformed_request_is_400_and_not_recorded(self):
        for body in ({'kind': 'teleport', 'destination': 1}, {'kind': 'transport'},
                     {'kind': 'transport', 'destination': 1, 'mass_kg': -1}):
            with self.subTest(body=body):
                self.assertEqual(self.post('/api/mission/missions/', body).status_code, 400)
        self.assertFalse(Mission.objects.exists())

    def test_list_filters_and_detail(self):
        queued = self.ask().data['id']
        rejected = self.ask(destination='Pharmacy').data['id']
        ids = lambda q: {m['id'] for m in self.client.get(f'/api/mission/missions/{q}').data['results']}  # noqa: E731
        self.assertEqual(ids(''), {queued, rejected})
        self.assertEqual(ids('?status=active'), {queued})
        self.assertEqual(ids('?status=ended'), {rejected})
        self.assertEqual(ids('?status=rejected'), {rejected})
        floor = self.stations['Pharmacy'].floor_id
        self.assertEqual(ids(f'?floor={floor}'), {queued, rejected})
        self.assertEqual(ids(f'?floor={floor + 1000}'), set())
        detail = self.client.get(f'/api/mission/missions/{queued}/')
        self.assertEqual((detail.status_code, detail.data['source_name']), (200, 'Pharmacy'))
        self.assertEqual(self.client.get('/api/mission/missions/999999/').status_code, 404)

    def test_stations_for_the_forms(self):
        names = {s['name'] for s in self.client.get('/api/mission/stations/').data}
        self.assertIn('Pharmacy', names)

    def test_a_requester_cancels_their_own_queued_mission(self):
        pk = self.ask().data['id']
        res = self.post(f'/api/mission/missions/{pk}/cancel/', {'reason': 'Not needed'})
        self.assertEqual((res.status_code, res.data['status']), (200, 'cancelled'))
        self.assertIsNotNone(res.data['ended_at'])
        last = StatusLog.objects.filter(mission_id=pk).last()
        self.assertEqual((last.to_status, last.by, last.reason), ('cancelled', self.requester, 'Not needed'))
        row = AuditLog.objects.get(object_type='mission.mission', action='cancel')
        self.assertEqual((row.before['status'], row.after['status'], row.reason), ('queued', 'cancelled', 'Not needed'))
        # Once ended, it cannot be cancelled again.
        self.assertEqual(self.post(f'/api/mission/missions/{pk}/cancel/', {'reason': 'again'}).status_code, 409)

    def test_cancelling_needs_a_reason(self):
        pk = self.ask().data['id']
        self.assertEqual(self.post(f'/api/mission/missions/{pk}/cancel/', {}).status_code, 400)

    def test_a_requester_cannot_cancel_someone_elses_but_an_operator_can(self):
        pk = self.ask().data['id']
        self.as_user(self.other_token)
        self.assertEqual(self.post(f'/api/mission/missions/{pk}/cancel/', {'reason': 'mine now'}).status_code, 403)
        self.as_user(self.operator_token)
        res = self.post(f'/api/mission/missions/{pk}/cancel/', {'reason': 'Ward closed'})
        self.assertEqual((res.status_code, res.data['status']), (200, 'cancelled'))

    def test_cancelling_a_mission_with_a_robot_marks_it_for_the_dispatcher(self):
        pk = self.ask().data['id']
        Mission.objects.filter(pk=pk).update(status='to_source')   # as the dispatcher leaves it
        res = self.post(f'/api/mission/missions/{pk}/cancel/', {'reason': 'Wrong ward'})
        self.assertEqual((res.status_code, res.data['status'], res.data['cancel_requested']),
                         (200, 'to_source', True))
        self.assertEqual(AuditLog.objects.filter(object_type='mission.mission', action='cancel').count(), 1)

    def test_cancelling_all_needs_mission_control_a_reason_and_keeps_to_the_floor(self):
        queued = self.ask().data['id']
        driving = self.ask().data['id']
        Mission.objects.filter(pk=driving).update(status='to_source')   # as the dispatcher leaves it
        ended = self.ask(destination='Pharmacy').data['id']   # rejected: left alone
        floor = self.stations['Pharmacy'].floor_id
        url = '/api/mission/missions/cancel-all/'
        self.assertEqual(self.post(url, {'reason': 'Drill'}).status_code, 403)
        self.as_user(self.operator_token)
        self.assertEqual(self.post(url, {}).status_code, 400)
        res = self.post(url, {'reason': 'Drill', 'floor': floor + 1000})
        self.assertEqual((res.status_code, res.data), (200, {'cancelled': 0, 'stopping': 0}))
        res = self.post(url, {'reason': 'Drill', 'floor': floor})
        self.assertEqual((res.status_code, res.data), (200, {'cancelled': 1, 'stopping': 1}))
        status = dict(Mission.objects.values_list('pk', 'status'))
        self.assertEqual((status[queued], status[driving], status[ended]), ('cancelled', 'to_source', 'rejected'))
        self.assertTrue(Mission.objects.get(pk=driving).cancel_requested)
        self.assertEqual(AuditLog.objects.filter(object_type='mission.mission', action='cancel').count(), 2)
        # Asked again, the one already being stopped is not counted twice.
        self.assertEqual(self.post(url, {'reason': 'Drill'}).data, {'cancelled': 0, 'stopping': 0})

    def test_changing_priority_needs_mission_control_and_is_audited(self):
        pk = self.ask().data['id']
        body = {'priority': 'emergency', 'reason': 'Theatre waiting'}
        self.assertEqual(self.post(f'/api/mission/missions/{pk}/priority/', body).status_code, 403)
        self.as_user(self.operator_token)
        self.assertEqual(self.post(f'/api/mission/missions/{pk}/priority/', {'priority': 'high'}).status_code, 400)
        res = self.post(f'/api/mission/missions/{pk}/priority/', body)
        self.assertEqual((res.status_code, res.data['priority']), (200, 'emergency'))
        row = AuditLog.objects.get(object_type='mission.mission', action='update')
        self.assertEqual((row.before['priority'], row.after['priority'], row.reason),
                         ('normal', 'emergency', 'Theatre waiting'))
        Mission.objects.filter(pk=pk).update(status='closed')
        self.assertEqual(self.post(f'/api/mission/missions/{pk}/priority/', body).status_code, 409)

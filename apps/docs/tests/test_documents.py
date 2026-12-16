"""Documents and their versions (D-1): creating, saving, publishing, downloading and resetting, and who may."""
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.docs.models import Comment, Document, LineAnchor, ReferenceAlias, Save, Version


class DocsTestCase(ApiMixin, APITestCase):

    def setUp(self):
        self.author, self.author_token = make_user(functions=['SITE_ADMIN'])
        self.other, self.other_token = make_user(functions=['OPERATOR'])
        self.as_user(self.author_token)

    def create(self, title='Charging procedure', content=''):
        res = self.post('/api/docs/documents/', {'title': title, 'content': content})
        self.assertEqual(res.status_code, 201, res.data)
        return res.data

    def draft_of(self, doc):
        return next(v for v in self.client.get(f"/api/docs/documents/{doc['id']}/").data['versions']
                    if v['status'] == 'draft')

    def save(self, version_id, content, base=None):
        body = {'content': content}
        if base is not None:
            body['base'] = base
        return self.patch(f'/api/docs/versions/{version_id}/', body)

    def publish(self, version_id):
        return self.post(f'/api/docs/versions/{version_id}/publish/', {})


class DocumentTest(DocsTestCase):

    def test_a_new_document_has_a_reference_its_author_and_an_empty_draft(self):
        doc = self.create()
        self.assertEqual(doc['reference'], f"DOC-{doc['id']:04d}")
        self.assertEqual((doc['author']['id'], doc['is_author']), (self.author.pk, True))
        self.assertEqual([(v['number'], v['status']) for v in doc['versions']], [(1, 'draft')])
        self.assertTrue(AuditLog.objects.filter(action='create', object_type='docs.document').exists())

    def test_a_title_is_needed(self):
        self.assertEqual(self.post('/api/docs/documents/', {'title': '  '}).status_code, 400)

    def test_the_list_is_searched_by_reference_and_title(self):
        a = self.create('Charging procedure')
        self.create('Fleet stop drill')
        self.assertEqual([d['title'] for d in self.client.get('/api/docs/documents/?q=drill').data], ['Fleet stop drill'])
        self.assertEqual([d['id'] for d in self.client.get(f"/api/docs/documents/?q={a['reference']}").data], [a['id']])

    def test_a_document_is_found_by_its_reference(self):
        doc = self.create()
        res = self.client.get(f"/api/docs/documents/by-ref/{doc['reference'].lower()}/")
        self.assertEqual(res.data['id'], doc['id'])
        self.assertEqual(self.client.get('/api/docs/documents/by-ref/DOC-9999/').status_code, 404)

    def test_renaming_is_audited(self):
        doc = self.create()
        self.assertEqual(self.patch(f"/api/docs/documents/{doc['id']}/", {'title': 'Charging'}).data['title'], 'Charging')
        self.assertTrue(AuditLog.objects.filter(action='update', object_type='docs.document').exists())

    def test_a_requester_reads_and_comments_but_does_not_write(self):
        doc = self.create(content='Dock at C1.')
        _, token = make_user(functions=['REQUESTER'])
        self.as_user(token)
        self.assertEqual(self.client.get(f"/api/docs/documents/{doc['id']}/").status_code, 200)
        self.assertEqual(self.post('/api/docs/documents/', {'title': 'Mine'}).status_code, 403)
        self.assertEqual(self.save(self.draft_of(doc)['id'], 'Changed.').status_code, 403)
        res = self.post('/api/docs/comments/', {'version': self.draft_of(doc)['id'], 'body': 'Which C1?'})
        self.assertEqual(res.status_code, 201)

    def test_without_the_app_nothing_is_seen(self):
        _, token = make_user()
        self.as_user(token)
        self.assertEqual(self.client.get('/api/docs/documents/').status_code, 403)


class SaveTest(DocsTestCase):

    def test_a_save_is_kept_with_who_made_it(self):
        draft = self.draft_of(self.create())
        res = self.save(draft['id'], 'Dock at C1.', base='')
        self.assertEqual((res.status_code, res.data['content']), (200, 'Dock at C1.'))
        self.assertEqual(list(Save.objects.values_list('by', 'content')), [(self.author.pk, 'Dock at C1.')])

    def test_someone_elses_save_meanwhile_is_sent_back_not_overwritten(self):
        draft = self.draft_of(self.create(content='Dock at C1.'))
        self.as_user(self.other_token)
        self.assertEqual(self.save(draft['id'], 'Dock at C2.', base='Dock at C1.').status_code, 200)
        self.as_user(self.author_token)
        res = self.save(draft['id'], 'Dock at C1 first.', base='Dock at C1.')
        self.assertEqual((res.status_code, res.data['content']), (409, 'Dock at C2.'))
        self.assertEqual(Version.objects.get(pk=draft['id']).content, 'Dock at C2.')

    def test_emptying_the_text_is_refused(self):
        draft = self.draft_of(self.create(content='Dock at C1.'))
        self.assertEqual(self.save(draft['id'], '  ').status_code, 400)

    def test_saves_are_not_audited(self):
        draft = self.draft_of(self.create())
        before = AuditLog.objects.count()
        self.save(draft['id'], 'Dock at C1.')
        self.assertEqual(AuditLog.objects.count(), before)


class PublishTest(DocsTestCase):

    def test_publishing_makes_a_new_draft_equal_to_it(self):
        doc = self.create(content='Dock at C1.')
        res = self.publish(self.draft_of(doc)['id'])
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual([(v['number'], v['status']) for v in res.data['versions']], [(2, 'draft'), (1, 'published')])
        self.assertEqual(Version.objects.get(document_id=doc['id'], number=2).content, 'Dock at C1.')
        self.assertTrue(AuditLog.objects.filter(action='publish').exists())

    def test_the_published_version_before_is_superseded_and_never_edited(self):
        doc = self.create(content='Dock at C1.')
        first = self.draft_of(doc)['id']
        self.publish(first)
        self.save(self.draft_of(doc)['id'], 'Dock at C2.')
        self.publish(self.draft_of(doc)['id'])
        self.assertEqual(Version.objects.get(pk=first).status, 'superseded')
        self.assertEqual(self.save(first, 'Changed.').status_code, 400)

    def test_only_the_author_publishes(self):
        doc = self.create(content='Dock at C1.')
        self.as_user(self.other_token)
        res = self.publish(self.draft_of(doc)['id'])
        self.assertEqual(res.status_code, 400)
        self.assertIn('author', res.data['detail'])

    def test_an_empty_draft_is_not_published(self):
        self.assertEqual(self.publish(self.draft_of(self.create())['id']).status_code, 400)

    def test_a_version_downloads_as_markdown(self):
        doc = self.create(content='# Charging\n\nDock at C1.')
        res = self.client.get(f"/api/docs/versions/{self.draft_of(doc)['id']}/download/")
        details, text = res.content.decode().split('\n\n', 1)
        self.assertEqual(text, '# Charging\n\nDock at C1.')
        self.assertRegex(details, rf"^{doc['reference']} · v1 · Draft, saved \d{{1,2}} \w+ 20\d\d · \S")
        self.assertIn(f"{doc['reference']} v1.md", res['Content-Disposition'])

    def test_a_published_version_downloads_with_its_publish_date(self):
        doc = self.create(content='Dock at C1.')
        draft = self.draft_of(doc)['id']
        self.publish(draft)
        details = self.client.get(f'/api/docs/versions/{draft}/download/').content.decode().split('\n\n')[0]
        self.assertRegex(details, rf"^{doc['reference']} · v1 · Published \d{{1,2}} \w+ 20\d\d · ")


class ResetTest(DocsTestCase):

    def published_twice(self):
        doc = self.create(content='Dock at C1.')
        self.publish(self.draft_of(doc)['id'])
        self.save(self.draft_of(doc)['id'], 'Dock at C2.')
        self.publish(self.draft_of(doc)['id'])
        self.save(self.draft_of(doc)['id'], 'Dock at C3.')
        self.post('/api/docs/comments/', {'version': self.draft_of(doc)['id'], 'body': 'Why C3?'})
        return doc

    def test_reset_keeps_the_latest_text_as_v1_a_draft_and_loses_the_rest(self):
        doc = self.published_twice()
        res = self.post(f"/api/docs/documents/{doc['id']}/reset/", {'reason': 'Starting over'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual([(v['number'], v['status']) for v in res.data['versions']], [(1, 'draft')])
        self.assertEqual(Version.objects.get(document_id=doc['id']).content, 'Dock at C3.')
        self.assertFalse(Comment.objects.exists())
        self.assertFalse(Save.objects.exists())
        row = AuditLog.objects.get(action='reset')
        self.assertEqual((row.reason, row.before['versions'], row.before['published']), ('Starting over', 2, 2))

    def test_the_lines_others_link_to_stay(self):
        doc = self.published_twice()
        self.post(f"/api/docs/versions/{self.draft_of(doc)['id']}/line-anchors/", {'quote': 'Dock at C3.'})
        self.post(f"/api/docs/documents/{doc['id']}/reset/", {'reason': 'Starting over'})
        self.assertEqual(LineAnchor.objects.get().version.number, 1)

    def test_a_reason_is_needed(self):
        doc = self.create()
        self.assertEqual(self.post(f"/api/docs/documents/{doc['id']}/reset/", {'reason': ''}).status_code, 400)

    def test_only_the_author_or_an_administrator_resets(self):
        doc = self.create()
        self.as_user(self.other_token)
        self.assertEqual(self.post(f"/api/docs/documents/{doc['id']}/reset/", {'reason': 'x'}).status_code, 400)
        _, admin_token = make_user(admin=True)
        self.as_user(admin_token)
        self.assertEqual(self.post(f"/api/docs/documents/{doc['id']}/reset/", {'reason': 'x'}).status_code, 200)

    def test_a_reset_document_is_still_found_by_its_reference(self):
        doc = self.published_twice()
        self.post(f"/api/docs/documents/{doc['id']}/reset/", {'reason': 'Starting over'})
        self.assertEqual(Document.objects.get().reference, doc['reference'])


class DetailsTest(DocsTestCase):
    """Title, reference and author (D2): who changes each, and links made with an old reference."""

    def url(self, doc):
        return f"/api/docs/documents/{doc['id']}/"

    def test_the_author_changes_the_reference_and_the_old_one_still_opens_it(self):
        doc = self.create()
        res = self.patch(self.url(doc), {'reference': 'PROC-CHG-01'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['reference'], 'PROC-CHG-01')
        for ref in ('PROC-CHG-01', doc['reference'], doc['reference'].lower()):
            self.assertEqual(self.client.get(f'/api/docs/documents/by-ref/{ref}/').data['id'], doc['id'])
        self.assertTrue(AuditLog.objects.filter(action='update', object_type='docs.document').exists())

    def test_going_back_to_an_old_reference(self):
        doc = self.create()
        self.patch(self.url(doc), {'reference': 'PROC-CHG-01'})
        self.assertEqual(self.patch(self.url(doc), {'reference': doc['reference']}).status_code, 200)
        self.assertEqual(list(ReferenceAlias.objects.values_list('reference', flat=True)), ['PROC-CHG-01'])

    def test_a_reference_in_use_or_had_by_another_is_refused(self):
        first, second = self.create(), self.create('Parking')
        self.patch(self.url(first), {'reference': 'PROC-01'})
        for ref in ('proc-01', first['reference'], second['reference'] + 'x' * 30, 'has space', 'DOC-0099', ''):
            res = self.patch(self.url(second), {'reference': ref})
            self.assertEqual(res.status_code, 400, ref)
        self.assertEqual(Document.objects.get(pk=second['id']).reference, second['reference'])

    def test_the_author_hands_the_document_over(self):
        doc = self.create()
        res = self.patch(self.url(doc), {'author': self.other.pk})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['author']['id'], self.other.pk)
        self.assertFalse(res.data['is_author'])
        self.assertEqual(self.publish(self.draft_of(doc)['id']).status_code, 400)

    def test_the_author_must_be_someone_who_edits_documents(self):
        doc = self.create()
        requester, _ = make_user(functions=['REQUESTER'])
        for author in (requester.pk, 99999, 'x', True):
            self.assertEqual(self.patch(self.url(doc), {'author': author}).status_code, 400, author)
        authors = [p['id'] for p in self.client.get('/api/docs/documents/authors/').data]
        self.assertIn(self.author.pk, authors)
        self.assertIn(self.other.pk, authors)
        self.assertNotIn(requester.pk, authors)

    def test_others_change_the_title_but_not_the_reference_or_author(self):
        doc = self.create()
        self.as_user(self.other_token)
        self.assertFalse(self.client.get(self.url(doc)).data['can_change_details'])
        self.assertEqual(self.patch(self.url(doc), {'title': 'Charging'}).status_code, 200)
        self.assertEqual(self.patch(self.url(doc), {'reference': 'MINE-01'}).status_code, 400)
        self.assertEqual(self.patch(self.url(doc), {'author': self.other.pk}).status_code, 400)
        self.assertEqual(self.patch(self.url(doc), {'reference': doc['reference'], 'author': self.author.pk,
                                                    'title': 'Charging'}).status_code, 200)

    def test_an_administrator_changes_them(self):
        doc = self.create()
        _, token = make_user(admin=True)
        self.as_user(token)
        self.assertTrue(self.client.get(self.url(doc)).data['can_change_details'])
        res = self.patch(self.url(doc), {'reference': 'ADM-1', 'author': self.other.pk})
        self.assertEqual((res.data['reference'], res.data['author']['id']), ('ADM-1', self.other.pk))

"""Comments, highlights and links to lines (D-2)."""
from apps.core.tests.helpers import make_user
from apps.docs.models import Comment, LineAnchor

from .test_documents import DocsTestCase

TEXT = 'The robot docks at C1. It charges to 90 percent.'


class CommentsTest(DocsTestCase):

    def setUp(self):
        super().setUp()
        self.doc = self.create(content=TEXT)
        self.draft = self.draft_of(self.doc)['id']

    def comment(self, **over):
        return self.post('/api/docs/comments/', {'version': self.draft, 'body': 'Which charger?', **over})

    def on_words(self, quote, **over):
        s = TEXT.index(quote)
        return self.comment(anchor_type='text', quote=quote, quote_prefix=TEXT[:s], quote_suffix=TEXT[s + len(quote):],
                            **over)

    def listed(self):
        return self.client.get(f'/api/docs/comments/?version={self.draft}').data

    def test_a_comment_on_words_keeps_them_and_its_authors_colour(self):
        res = self.on_words('at C1')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual((res.data['anchor_type'], res.data['quote'], res.data['quote_prefix']),
                         ('text', 'at C1', 'The robot docks '))
        self.assertTrue(res.data['author']['colour'].startswith('#'))

    def test_a_comment_needs_words(self):
        self.assertEqual(self.comment(body=' ').status_code, 400)

    def test_private_comments_and_highlights_are_their_authors_alone(self):
        self.comment(private=True, body='Mine')
        self.on_words('C1', kind='highlight')
        self.comment(body='Everyone')
        self.assertEqual(len(self.listed()), 3)
        highlight = Comment.objects.get(kind='highlight')
        self.assertEqual((highlight.private, highlight.body), (True, ''))
        self.as_user(self.other_token)
        self.assertEqual([c['body'] for c in self.listed()], ['Everyone'])
        self.assertEqual(self.client.delete(f'/api/docs/comments/{highlight.pk}/').status_code, 404)

    def test_replies_come_inside_their_comment(self):
        parent = self.comment().data
        self.as_user(self.other_token)
        self.assertEqual(self.post('/api/docs/comments/', {'parent': parent['id'], 'body': 'C1'}).status_code, 201)
        self.assertEqual([r['body'] for r in self.listed()[0]['replies']], ['C1'])

    def test_resolving(self):
        parent = self.comment().data
        self.as_user(self.other_token)
        res = self.post(f"/api/docs/comments/{parent['id']}/resolve/", {})
        self.assertEqual((res.data['status'], res.data['resolved_by']['id']), ('resolved', self.other.pk))
        self.assertEqual(self.post('/api/docs/comments/', {'parent': parent['id'], 'body': 'x'}).status_code, 400)

    def test_only_its_author_changes_or_deletes_a_comment(self):
        parent = self.comment().data
        self.as_user(self.other_token)
        self.assertEqual(self.patch(f"/api/docs/comments/{parent['id']}/", {'body': 'Hijacked'}).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/docs/comments/{parent['id']}/").status_code, 403)
        self.as_user(self.author_token)
        self.assertEqual(self.patch(f"/api/docs/comments/{parent['id']}/", {'body': 'Which dock?'}).data['body'],
                         'Which dock?')
        self.assertEqual(self.client.delete(f"/api/docs/comments/{parent['id']}/").status_code, 204)

    def test_a_published_versions_shared_comments_are_the_record(self):
        kept = self.comment().data
        self.publish(self.draft)
        self.assertEqual(self.comment().status_code, 400)
        self.assertEqual(self.client.delete(f"/api/docs/comments/{kept['id']}/").status_code, 400)
        self.assertEqual(self.post(f"/api/docs/comments/{kept['id']}/resolve/", {}).status_code, 400)
        self.assertEqual(self.comment(private=True).status_code, 201)
        self.assertEqual(self.on_words('C1', kind='highlight').status_code, 201)

    def test_the_new_draft_starts_without_comments(self):
        self.comment()
        self.publish(self.draft)
        self.assertEqual(self.client.get(f"/api/docs/comments/?version={self.draft_of(self.doc)['id']}").data, [])

    def test_a_comment_follows_its_words_as_they_are_reworded(self):
        comment = self.on_words('to 90 percent').data
        self.save(self.draft, 'The robot docks at C1. It charges to 80 percent.')
        got = Comment.objects.get(pk=comment['id'])
        self.assertEqual((got.quote, got.first_quote), ('to 80 percent', 'to 90 percent'))

    def test_a_comment_on_deleted_words_stays_on_them(self):
        comment = self.on_words('It charges to 90 percent.').data
        self.save(self.draft, 'The robot docks at C1.')
        self.assertEqual(Comment.objects.get(pk=comment['id']).quote, 'It charges to 90 percent.')


class LineLinksTest(DocsTestCase):

    def setUp(self):
        super().setUp()
        self.doc = self.create(content=TEXT)
        self.draft = self.draft_of(self.doc)['id']

    def link(self, version, quote='It charges to 90 percent.'):
        return self.post(f'/api/docs/versions/{version}/line-anchors/', {'quote': quote, 'prefix': 'docks at C1. '})

    def test_a_link_to_words_names_the_document_by_reference(self):
        res = self.link(self.draft)
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['path'], f"/docs/ref/{self.doc['reference']}#a={res.data['key']}")
        self.assertEqual(self.link(self.draft).data['key'], res.data['key'])

    def test_the_line_follows_its_words_and_onto_the_next_draft(self):
        key = self.link(self.draft).data['key']
        self.save(self.draft, 'The robot docks at C1. It charges to 80 percent.')
        self.publish(self.draft)
        new = self.draft_of(self.doc)['id']
        res = self.client.get(f'/api/docs/line-anchors/{key}/?version={new}')
        self.assertEqual((res.data['version'], res.data['quote'], res.data['first_quote']),
                         (new, 'It charges to 80 percent.', 'It charges to 90 percent.'))

    def test_a_link_from_a_published_version_is_kept_on_the_draft(self):
        self.publish(self.draft)
        key = self.link(self.draft).data['key']
        self.assertEqual(LineAnchor.objects.filter(key=key).count(), 2)

    def test_an_unknown_line_is_not_found(self):
        self.assertEqual(self.client.get('/api/docs/line-anchors/nothere/').status_code, 404)

    def test_anyone_with_the_app_may_link(self):
        _, token = make_user(functions=['REQUESTER'])
        self.as_user(token)
        self.assertEqual(self.link(self.draft).status_code, 201)

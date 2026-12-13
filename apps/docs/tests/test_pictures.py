"""Pictures in a document's text (apps.docs.pictures): stored once with the document, only pictures a browser
shows, added by those who edit documents, seen by those who read them."""
import io

from PIL import Image

from apps.core.tests.helpers import make_user
from apps.docs.models import Picture
from apps.docs.tests.test_documents import DocsTestCase


def picture_bytes(fmt='PNG', size=(4, 3), colour='red'):
    out = io.BytesIO()
    Image.new('RGB', size, colour).save(out, fmt)
    return out.getvalue()


def upload(data, name):
    f = io.BytesIO(data)
    f.name = name
    return f


class PictureTest(DocsTestCase):

    def setUp(self):
        super().setUp()
        self.doc = self.create()

    def add(self, data, name='chart.png', alt=''):
        return self.client.post(f"/api/docs/documents/{self.doc['id']}/pictures/",
                                {'file': upload(data, name), 'alt': alt}, format='multipart')

    def test_a_picture_is_stored_once_and_its_markdown_returned(self):
        res = self.add(picture_bytes(), alt='The [grid] hall')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual((res.data['width'], res.data['height']), (4, 3))
        self.assertEqual(res.data['url'], f"/api/docs/pictures/{res.data['key']}/")
        self.assertEqual(res.data['markdown'], f"![The \\[grid\\] hall]({res.data['url']})")
        again = self.add(picture_bytes(), name='copy.png')
        self.assertEqual(again.data['key'], res.data['key'])
        self.assertEqual(Picture.objects.count(), 1)

    def test_only_pictures_a_browser_shows(self):
        self.assertEqual(self.add(b'not a picture', 'notes.txt').status_code, 400)
        self.assertEqual(self.add(b'\x01\x00\x00\x00', 'chart.emf').status_code, 400)
        self.assertEqual(self.client.post(f"/api/docs/documents/{self.doc['id']}/pictures/", {},
                                          format='multipart').status_code, 400)
        res = self.add(picture_bytes('BMP'), 'scan.bmp')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(Picture.objects.get().content_type, 'image/png')

    def test_only_those_who_edit_documents_add_one(self):
        _, token = make_user(functions=['REQUESTER'])
        self.as_user(token)
        self.assertEqual(self.add(picture_bytes()).status_code, 403)

    def test_those_who_read_documents_see_it(self):
        url = self.add(picture_bytes('JPEG')).data['url']
        _, token = make_user(functions=['REQUESTER'])
        self.as_user(token)
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res['Content-Type'], 'image/jpeg')
        self.assertIn('immutable', res['Cache-Control'])
        self.assertEqual(Image.open(io.BytesIO(res.content)).size, (4, 3))
        self.client.credentials()
        self.assertEqual(self.client.get(url).status_code, 401)

    def test_a_picture_not_stored_is_not_found(self):
        self.assertEqual(self.client.get('/api/docs/pictures/0f8fad5b-d9cb-469f-a165-70867728950e/').status_code, 404)
